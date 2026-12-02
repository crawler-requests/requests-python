# requests-python

Python wrapper for [rust-curl-impersonate](https://github.com/crawler-requests/rust-curl-impersonate).

The browser-fingerprint engine lives once, in Rust. This repository ships its
C ABI library (`.so` / `.dylib` / `.dll`, ABI v3, `rci.h`) inside the Python
package under `requests_core/native/<target-triple>/`, and a `requests`-shaped
API talks to it through `ctypes`. There is no subprocess and no system
`libcurl-impersonate` lookup: every request sends the chosen preset's TLS
ClientHello, HTTP/2 SETTINGS and pseudo-header order.

```python
import requests_core as requests

r = requests.get("https://tls.peet.ws/api/all", profile="chrome150")
echo = r.json()
print(r.status_code, r.http_version)      # 200 HTTP/2.0
print(echo["tls"]["ja4"])                 # t13d1516h2_8daaf6152771_d8a2da3f94cd
```

## Install

```bash
pip install .          # builds a wheel with this platform's native library
python3 scripts/embed_native.py   # only needed if requests_core/native is absent
```

A wheel carries one platform's shared library (roughly 10-12 MB); the
repository vendors every desktop target so a clone works everywhere.

## API

- `requests_core.get/post/put/patch/delete/head/options(url, **kw)` and
  `requests_core.request(method, url, **kw)` open a short-lived session per call.
- `requests_core.Session(profile=..., timeout=..., verify=..., proxy=...,
  proxy_auth=..., headers=..., http1=..., follow_safe=..., base_url=...,
  retry=..., raise_for_status=...)` reuses connections and cookies across requests.
  Use one session per thread: every engine call blocks the calling thread and
  a handle is not thread-safe.
- Per request: `headers`, `body`, `data` (dict/pairs → form-encoded), `json`,
  `files` (multipart, binary-safe), `params`, `cookies`, `auth` (Basic),
  `allow_redirects`, `retry`, `raise_for_status`, `timeout`, `stream`.
- `Session(verify=False)` is curl's `-k`: the certificate chain and hostname are
  not checked, everything else (including the TLS ClientHello) is unchanged.
- `session.websocket(url)` returns a `WebSocket`: `send_text`/`send_bytes`,
  `recv()` (a `{"kind","body","body_is_text"}` frame) and `close()`. The upgrade
  carries the profile's ClientHello and the preset's WebSocket headers.
  Redirects are followed by default; `allow_redirects=False` stops at the first
  response, `follow_safe=True` also refuses redirects to private addresses.
  Form encoding, multipart, Basic auth and cookies are assembled in Python
  (`_encode.py`), the way curl_cffi does it, so they work without a wider ABI.
- `profile` is any name from `requests_core.profiles()`: the 48 curl-impersonate
  presets (`chrome150`, `firefox155`, `safari260`, `okhttp5`, `tor145`, ...) plus
  fingerprint-library records (`chrome160`, `go1.23`, ...). Default `chrome150`.
  `requests_core.profile_info(name)` reports family, platform, fidelity and
  `has_http3`.
- `requests_core.load_fingerprints(document)` registers records for this process.
- `Response` exposes `status_code`, `http_version`, `url`, `headers`
  (case-insensitive), `text`, `content`, `json()`, `raise_for_status()`, `ok`,
  `cookies`. A non-UTF-8 body comes back as bytes through `content`; `text`
  raises for it.

## How the native library is loaded

The wrapper uses each OS's own dynamic linker through the standard library, not
a subprocess and not an external CLI binary:

| OS | File | Loader |
|---|---|---|
| Linux | `librust_curl_impersonate_ffi.so` | glibc `dlopen` |
| macOS | `librust_curl_impersonate_ffi.dylib` | `dyld` |
| Windows | `rust_curl_impersonate_ffi.dll` | `LoadLibrary` |

`ctypes.CDLL(path)` goes through CPython's own `_ctypes` extension, which calls
that loader; the library is mapped into the interpreter's address space (on
Linux you can see it in `/proc/self/maps` after load). The file name is chosen
from `sys.platform` / `os.name`, and `tests/test_requests_core.py` asserts both
that the loader is an in-process `ctypes.CDLL` and that the package contains no
`subprocess`/exec call.

## Limits of the C ABI

These are properties of the native engine, surfaced so the wrapper does not
pretend otherwise:

- **One handle per thread.** Every call blocks. Build one `Session` per thread
  or use the module-level functions.
- **A binary body cannot carry per-request headers.** The ABI has two request
  calls: one takes a length-delimited byte body without headers, the other takes
  a string body with headers. The wrapper raises `ValueError` rather than
  dropping one side. Set a `Content-Type` on the `Session` instead.
- **`verify=False` works.** ABI 3's `insecure` key skips the certificate chain
  and hostname checks on the connector; the ClientHello is unchanged.
- **Streaming is incremental, not lazy.** `stream=True` reads the body through
  ABI 3's chunk callback; the bytes are decoded as they arrive but collected into
  the `Response` before it is returned, so `iter_content` on a live socket is not
  what this does.

## Built case by case from the engine's own contract

The engine publishes two machine-readable files, and this package vendors
them next to the library:

- `abi-lock.json` — all 22 `rci_*` functions with their exact C signatures and
  the ABI version each arrived in;
- `abi-shapes.json` — the frozen key set of every structured JSON return.

At load time `requests_core/_contract.py` checks the ctypes layer against both:
every locked function must be bound, every bound signature must match the
lock's spelling (`char *` vs `const char *` is the ownership rule, so it
counts), and every JSON return must carry exactly the frozen keys. A function
the engine adds but this binding has not bound fails at load, with the name in
the message. `tests/test_contract.py` also asserts every public entry point
maps onto a locked function, so the Python surface cannot drift from the ABI
that the Java/Go/Node/PHP/C#/Ruby/Dart bindings read too.

This is what keeps the languages consistent: none of them invents surface —
they all speak the same 22 functions and the same JSON keys. `abi-lock.json`
and `abi-shapes.json` are part of `MANIFEST.json`, so an edit to either fails
`native_versions.py check`.

## Upgrading the vendored library

The engine publishes new releases often. This package pins one release and
records it in `requests_core/native/MANIFEST.json` (tag, ABI version, sha256
of every vendored file).

| Task | Command | Network |
|---|---|---|
| Upgrade to the newest release | `python3 scripts/embed_native.py` | GitHub release download (no API token) |
| Upgrade to a specific tag | `python3 scripts/embed_native.py --tag v0.4.0` | same |
| Vendor from a local Rust build | `python3 scripts/embed_native.py --from-dir ~/.../rust-curl-impersonate` | none |
| Vendor from downloaded archives | `python3 scripts/embed_native.py --from-archives <dir> --tag v0.3.0` | none |
| Show pinned tag / ABI | `python3 scripts/native_versions.py status` | none |
| CI gate: files unchanged, host ABI >= manifest | `python3 scripts/native_versions.py check` | none |

Two facts make upgrades cheap:

- The download goes through the release URL, not the GitHub API (the API is
  rate limited to 403 for unauthenticated callers), and every archive is
  verified against the release's `SHA256SUMS` before it is unpacked.
- Redirection is read from the `/releases/latest` redirect, so the newest tag
  is known without an API call.

Compatibility is governed by the upstream contract (`docs/embedding.md §9`):
`rci_version()` is the runtime ABI, ABI 3 keeps ABI 2's signatures and only
adds functions, so the binding accepts any library **>= 2**. A library below
the manifest's ABI, or a library older than the binding needs, raises on load
with the exact version in the message; a newer one loads with a warning.

**Every language does not reimplement this.** The C ABI is the shared
contract: each wrapper keeps only its own loader, its own thin types, and a
small manifest-check like this one. Upstream ships ready-made bindings
(ctypes, JNA, cgo, koffi, PHP FFI, C#) that read `rci.h` at load time, so a new
ANSI function reaches every language once the header changes — no per-language
version protocol to write.

## Layout

```
requests_core/
  __init__.py     public requests-shaped API, Session, Response
  _ffi.py         ctypes binding; parses signatures from the shipped rci.h
  _response.py    Response object
  _structures.py  case-insensitive headers
  native/<triple>/librust_curl_impersonate_ffi.{so,dylib,dll} + rci.h
  native/MANIFEST.json      pinned tag, ABI, sha256 of every vendored file
scripts/embed_native.py   refresh native/ from a release, local build, or archives
scripts/native_versions.py  manifest refresh / check / status
tests/                    offline pytest suite against a local server
example/                  runnable examples
```

## Develop

```bash
python3 scripts/embed_native.py --target x86_64-unknown-linux-gnu   # vendor host
python3 -m pytest tests -q                                          # offline
REQUESTS_CORE_LIVE=1 python3 -m pytest tests -q                     # + public JA4 check
```

`scripts/embed_native.py` writes `native/VERSION` with the upstream tag; pass
`--tag`, `--from-dir <checkout>` (local cargo build) or
`--from-archives <dir> --tag <tag>` (already-downloaded release archives,
checksums verified against `SHA256SUMS`).

## History

This repository began as a fork of
[wangluozhe/requests-go](https://github.com/wangluozhe/requests-go), a Go-engine
wrapper. That Go code is gone; the current tree is a full rewrite on top of
`requests_core` and its vendored rust-curl-impersonate library.

License: MIT.
