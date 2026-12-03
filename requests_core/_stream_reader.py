"""The live body source a ``stream=True`` response reads from.

ABI 3's stream call is still blocking: ``rci_request_stream`` returns only after
the whole body arrived, feeding its chunk callback as it goes. A caller that
wants the first bytes before the last arrive therefore needs the transfer on
its own thread, which is what this does:

* ``start()`` launches the transfer thread and waits only for the response
  head, so the ``Response`` (status, headers, cookies) is ready immediately;
* ``chunks()`` yields the body as it arrives, cut to the requested size;
* ``drain_into()`` collects whatever is left when ``content`` is read;
* ``close()`` stops early: the transfer thread is told to abort and is joined,
  so a partial read does not leak a thread or a socket.

Ownership: this class never touches the handle concurrently. The transfer
thread is the only one that calls the engine while it runs; ``close()`` joins
it before returning, and every later call on the session waits for that.
"""
from __future__ import annotations

import queue
import threading
from typing import Any, Iterable, Iterator

# The transfer thread's end-of-body marker. A distinct object, so a legitimate
# zero-length chunk could never be mistaken for it.
_END = object()


class _StreamDropped(Exception):
    """The body was stopped early, so the rest was never read."""


class _BodyTooLarge(Exception):
    """The body passed ``max_filesize`` while it was still arriving."""


class ResponseStream:
    """One in-flight ``stream=True`` transfer."""

    def __init__(self, session: Any, method: str, url: str, headers: list[list[str]],
                 body: bytes | None, default_encoding: Any,
                 verify_limit: int | None = None) -> None:
        self._session = session
        self._method = method
        self._url = url
        self._headers = headers
        self._body = body
        self.default_encoding = default_encoding
        self._chunks: "queue.Queue[Any]" = queue.Queue()
        self._head_ready = threading.Event()
        self.head: dict[str, Any] | None = None
        self._error: BaseException | None = None
        self._aborted = False
        self._dropped: BaseException | None = None
        # True once `chunks()` consumed the end-of-body marker: a later read
        # has nothing pending and must not block on the queue again.
        self._exhausted = False
        # Every byte `chunks()` handed out, so a later `content` still shows
        # the body the caller already consumed (curl_cffi keeps it too).
        self._yielded = bytearray()
        self._thread: threading.Thread | None = None
        self._closed = False
        # Bytes carried across a `chunk_size` cut.
        self._pending = b""
        # A response-size cap (`max_filesize`), enforced as the body arrives.
        self.verify_limit: int | None = verify_limit
        self._received = 0

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> dict[str, Any]:
        """Run the transfer on its own thread and return once the head arrived."""
        self._thread = threading.Thread(target=self._run, name="requests-core-stream", daemon=True)
        self._thread.start()
        self._head_ready.wait()
        if self.head is None:
            # The exchange failed before a head came back; surface the reason.
            self._thread.join()
            if self._error is not None:
                raise self._error
            raise RuntimeError("the stream ended before a response head arrived")
        return self.head

    def _run(self) -> None:
        def on_head(status: int, version: str, final_url: str, head_headers: list[list[str]]) -> None:
            self.head = {"status": status, "version": version, "url": final_url,
                         "headers": head_headers, "body_is_text": True}
            self._head_ready.set()

        def on_chunk(chunk: bytes) -> bool:
            self._received += len(chunk)
            if self.verify_limit is not None and self._received > self.verify_limit:
                # Stop the transfer at the cap instead of holding a huge body.
                self._error = _BodyTooLarge(self.verify_limit)
                return True
            self._chunks.put(chunk)
            return False

        try:
            self._session._lib.stream(self._session._handle, self._method, self._url,
                                      self._headers, self._body, on_head, on_chunk)
        except BaseException as error:  # noqa: BLE001 - re-raised on the reader
            self._error = error
        finally:
            self._head_ready.set()
            self._chunks.put(_END)

    # -- body ---------------------------------------------------------------
    def chunks(self, chunk_size: int, decode_unicode: bool, encoding: str | None) -> Iterator[Any]:
        """Yield body pieces of at most ``chunk_size`` as the engine reads them."""
        buffer = self._pending
        try:
            while True:
                item = self._chunks.get()
                if item is _END:
                    self._exhausted = True
                    if isinstance(self._error, _BodyTooLarge):
                        raise self._error
                    if self._error is not None:
                        raise self._error
                    if buffer:
                        self._yielded += buffer
                        yield buffer.decode(encoding or "utf-8", "replace") if decode_unicode else buffer
                    return
                buffer += item
                while len(buffer) >= chunk_size:
                    piece, buffer = buffer[:chunk_size], buffer[chunk_size:]
                    self._yielded += piece
                    yield piece.decode(encoding or "utf-8", "replace") if decode_unicode else piece
        finally:
            self._pending = buffer
            self.close(abort=True)

    def drain_into(self, response: Any) -> None:
        """Collect the rest of the body and hand it to ``response``."""
        if self._dropped is not None:
            # Closed mid-transfer: the unread body is gone by design.
            raise self._dropped
        if self._exhausted:
            # `iter_content` already read the body to its end; there is nothing
            # left in the queue to wait for (an empty `content` here would mean
            # "never read", which this is not).
            joined = bytes(self._yielded)
            response.content = joined
            response._body_bytes = joined
            response._body_text = joined.decode("utf-8", "replace")
            response._body_is_text = True
            response.pop_text()
            return
        pending, self._pending = self._pending, b""
        parts: list[bytes] = [pending] if pending else []
        try:
            while True:
                item = self._chunks.get()
                if item is _END:
                    break
                parts.append(item)
            if self._error is not None:
                raise self._error
        finally:
            self.close()
        joined = b"".join(parts)
        response.content = joined
        response._body_bytes = joined
        response._body_text = joined.decode("utf-8", "replace")
        response._body_is_text = True
        if self.default_encoding not in (None, "utf-8") and not callable(self.default_encoding):
            response._body_text = joined.decode(self.default_encoding, "replace")
        response.pop_text()

    def close(self, abort: bool = False) -> None:
        """Stop the transfer; with ``abort`` tell the engine to abort the read.

        A partial body is *dropped*, not left in `content`: a caller that stops
        iterating half-way has not asked for the rest, and handing back a
        truncated body would make ``content`` silently disagree with the real
        response (curl_cffi's queue simply ends too).

        The engine's terminate flag is always cleared before returning, even
        when the transfer had already finished: a flag left set makes the
        *next* request on the same session fail with "terminated".
        """
        if self._closed:
            return
        self._closed = True
        thread = self._thread
        running = thread is not None and thread.is_alive()
        if abort and running:
            try:
                self._session._handle.terminate()
            except Exception:  # noqa: BLE001 - best effort on the way out
                pass
        if thread is not None:
            thread.join(timeout=5)
        if abort:
            # Whatever the race, a terminate meant for this transfer must not
            # outlive it. Only set it when it may have travelled.
            try:
                self._session._handle.reset_terminate()
            except Exception:  # noqa: BLE001
                pass
        if abort and running:
            # Only a transfer that was actually cut short lost its body; one
            # that had already finished stays readable.
            self._dropped = _StreamDropped()
        live = getattr(self._session, "_live_streams", None)
        if live is not None:
            live.discard(self)
