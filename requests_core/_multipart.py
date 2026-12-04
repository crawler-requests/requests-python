"""``CurlMime``: curl_cffi's multipart form builder, in pure Python.

curl_cffi wraps libcurl's ``curl_mime_`` API. The engine takes the finished
parts instead (name, value, optional file name and content type), so this
collects them and ``Session.request`` encodes the body.
"""
from __future__ import annotations

import base64
from pathlib import Path
from typing import Any


class CurlMime:
    """A multipart form: ``addpart`` parts, usable as ``multipart=``."""

    def __init__(self, curl: Any = None) -> None:
        self._curl = curl
        self._parts: list[dict[str, Any]] = []

    def addpart(self, name: str, *, content_type: str | None = None,
                filename: str | None = None,
                local_path: str | bytes | Path | None = None,
                data: bytes | None = None) -> None:
        """Add one part; ``local_path`` and ``data`` are exclusive."""
        if local_path is not None and data is not None:
            raise ValueError("Can not use local_path and data at the same time.")
        if local_path is not None:
            path = Path(local_path.decode() if isinstance(local_path, bytes) else local_path)
            if not path.exists():
                raise FileNotFoundError(f"File not found at {path}")
            payload = path.read_bytes()
            filename = filename or path.name
            if content_type is None:
                # libcurl guesses the part's type from the file name, so a
                # `.txt` upload says `text/plain`; we do the same instead of
                # defaulting every file to application/octet-stream.
                import mimetypes

                content_type = mimetypes.guess_type(filename)[0]
        else:
            payload = data if data is not None else b""
            if not isinstance(payload, bytes):
                payload = str(payload).encode()
        self._parts.append({
            "name": name,
            "value": payload,
            "filename": filename,
            "content_type": content_type,
        })

    @classmethod
    def from_list(cls, files: list[dict[str, Any]]) -> "CurlMime":
        """Build from curl_cffi's list-of-dicts form."""
        form = cls()
        for part in files:
            form.addpart(part["name"], content_type=part.get("content_type"),
                         filename=part.get("filename"), local_path=part.get("local_path"),
                         data=part.get("data"))
        return form

    def attach(self, *args: Any, **kwargs: Any) -> Any:
        """curl_cffi's ``attach`` (a no-op kept for name parity)."""
        return self

    def parts(self) -> list[dict[str, Any]]:
        return list(self._parts)

    def close(self) -> None:
        self._parts.clear()

    def as_files(self) -> list[tuple[str, Any]]:
        """The parts as ``files=`` entries: ``(name, (filename, bytes, content_type))``."""
        entries = []
        for part in self._parts:
            if part["filename"]:
                entries.append((part["name"], (part["filename"], part["value"], part["content_type"])))
            else:
                entries.append((part["name"], part["value"]))
        return entries

    def engine_files(self) -> list[list[Any]]:
        """The ``files`` array ``rci_request_with_options`` takes.

        ``[name, value, null]`` is a text field; ``[name, base64, [file_name,
        content_type]]`` a file part.
        """
        out = []
        for part in self._parts:
            if part["filename"]:
                out.append([part["name"], base64.b64encode(part["value"]).decode("ascii"),
                            [part["filename"], part["content_type"] or ""]])
            else:
                out.append([part["name"], part["value"].decode("utf-8", "replace"), None])
        return out
