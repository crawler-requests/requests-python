"""``requests_core.cli``: curl_cffi's command-line module name.

curl_cffi ships ``python -m curl_cffi.cli ...`` with sub-commands (``get``,
``post``, …), a ``doctor`` self-check and HTTP-file/HAR runners. This package's
command line is ``python -m requests_core``; this module exposes the same
entry-point names, wired to that parser, so a caller (or a script) that
targets ``curl_cffi.cli`` finds them.
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from typing import Any

SUPPORTED_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS",
                     "TRACE", "QUERY"}


@dataclass
class ParsedItems:
    """curl_cffi's ``ParsedItems``: request parts collected from the CLI."""

    headers: dict[str, str] = field(default_factory=dict)
    headers_to_remove: list[str] = field(default_factory=list)
    query_params: list[tuple[str, str]] = field(default_factory=list)
    data_fields: list[tuple[str, str]] = field(default_factory=list)
    json_fields: list[tuple[str, Any]] = field(default_factory=list)
    files: list[tuple[str, str]] = field(default_factory=list)
    cookies: dict[str, str] = field(default_factory=dict)


def process_url(url: str) -> str:
    """Normalise a CLI URL: localhost shorthand and a default scheme."""
    if url.startswith(":"):
        return f"http://localhost{url}"
    if "://" not in url:
        host_part = url.split("/", 1)[0]
        if ":" in host_part:
            port = host_part.rsplit(":", 1)[1]
            scheme = "https" if port == "443" else "http"
        else:
            scheme = "https"
        return f"{scheme}://{url}"
    return url


def parse_request_items(items: list[str]) -> ParsedItems:
    """Collect ``-H``/``-d``/``-F``/``--json`` style items (``key=value``)."""
    parsed = ParsedItems()
    for item in items:
        if item.startswith("Header:"):
            name, _, value = item[7:].partition("=")
            parsed.headers[name] = value
        elif item.startswith("Json:"):
            key, _, value = item[5:].partition("=")
            parsed.json_fields.append((key, value))
        elif item.startswith("Form:"):
            key, _, value = item[5:].partition("=")
            parsed.data_fields.append((key, value))
        elif item.startswith("Query:"):
            key, _, value = item[6:].partition("=")
            parsed.query_params.append((key, value))
        elif item.startswith("Cookie:"):
            key, _, value = item[7:].partition("=")
            parsed.cookies[key] = value
        elif item.startswith("File:"):
            key, _, value = item[5:].partition("=")
            parsed.files.append((key, value))
    return parsed


VERBS = ("get", "post", "put", "patch", "delete", "head", "options", "trace", "query")


def build_parser() -> argparse.ArgumentParser:
    """The ``curl-cffi``-style parser: ``<verb> URL ITEM...`` plus tools."""
    parser = argparse.ArgumentParser(prog="requests-core", add_help=False)
    parser.add_argument("command", nargs="?", help="an HTTP verb, run FILE, or doctor")
    parser.add_argument("rest", nargs=argparse.REMAINDER)
    return parser


def _verb_parser(verb: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"requests-core {verb}")
    parser.add_argument("url")
    parser.add_argument("items", nargs="*",
                        help="Header:Value, param==value, field=value, field:=json, @file, +cookie=value")
    body = parser.add_mutually_exclusive_group()
    body.add_argument("--json", "-j", action="store_true", default=False)
    body.add_argument("--form", "-f", action="store_true")
    body.add_argument("--multipart", action="store_true")
    parser.add_argument("--headers", action="store_true", help="print response headers only")
    parser.add_argument("--body", action="store_true", help="print response body only")
    parser.add_argument("--verbose", "-v", action="store_true")
    parser.add_argument("--download", "-d", action="store_true")
    parser.add_argument("--output", "-o")
    parser.add_argument("--auth")
    verify = parser.add_mutually_exclusive_group()
    verify.add_argument("--verify", dest="verify", action="store_true", default=True)
    verify.add_argument("--no-verify", dest="verify", action="store_false")
    parser.add_argument("--proxy")
    parser.add_argument("--timeout", type=float)
    follow = parser.add_mutually_exclusive_group()
    follow.add_argument("--follow", dest="follow", action="store_true", default=True)
    follow.add_argument("--no-follow", dest="follow", action="store_false")
    parser.add_argument("--max-redirects", type=int)
    parser.add_argument("--impersonate")
    version = parser.add_mutually_exclusive_group()
    for flags in (("--http1.1", "v1"), ("--http2", "v2"), ("--http3", "v3"),
                  ("--http3-only", "v3only")):
        version.add_argument(flags[0], dest="http_version", action="store_const", const=flags[1])
    return parser


def _items_to_request(items: list[str], as_form: bool, as_multipart: bool) -> dict[str, Any]:
    """Split ``Header:V``, ``param==v``, ``field=v``, ``field:=json``, ``+cookie=v``
    and ``@file`` items into the request kwargs curl_cffi's CLI builds."""
    headers: dict[str, str] = {}
    params: list[tuple[str, str]] = []
    fields: dict[str, Any] = {}
    cookies: dict[str, str] = {}
    files: dict[str, Any] = {}
    for item in items:
        if item.startswith("+"):
            name, _, value = item[1:].partition("=")
            cookies[name] = value
        elif item.startswith("@"):
            files[item[1:] or "file"] = open(item[1:], "rb") if item[1:] else item
        elif ":=" in item:
            name, _, raw = item.partition(":=")
            import json

            fields[name] = json.loads(raw)
        elif ":" in item.split("=", 1)[0]:
            name, _, value = item.partition(":")
            headers[name] = value.lstrip("=")
        elif "==" in item:
            name, _, value = item.partition("==")
            params.append((name, value))
        elif "=" in item:
            name, _, value = item.partition("=")
            fields[name] = value
        else:
            params.append((item, ""))
    kwargs: dict[str, Any] = {}
    if headers:
        kwargs["headers"] = headers
    if params:
        kwargs["params"] = params
    if cookies:
        kwargs["cookies"] = cookies
    if as_multipart or files:
        kwargs["files"] = files or fields
    elif fields:
        if as_form:
            kwargs["data"] = fields
        else:
            kwargs["json"] = fields
    return kwargs


def handle_request(args: argparse.Namespace, method: str, exit_on_error: bool = True) -> int:
    """Send the request the verb parser parsed and print the response."""
    import sys

    from . import request as _request

    as_form = getattr(args, "form", False)
    kwargs = _items_to_request(args.items or [], as_form, getattr(args, "multipart", False))
    kwargs.update({
        "verify": getattr(args, "verify", True),
        "allow_redirects": getattr(args, "follow", True),
    })
    if getattr(args, "auth", None):
        kwargs["auth"] = tuple(args.auth.split(":", 1))
    if getattr(args, "proxy", None):
        kwargs["proxy"] = args.proxy
    if getattr(args, "timeout", None):
        kwargs["timeout"] = args.timeout
    if getattr(args, "max_redirects", None) is not None:
        kwargs["max_redirects"] = args.max_redirects
    if getattr(args, "http_version", None):
        kwargs["http_version"] = args.http_version
    session_kwargs = {}
    if getattr(args, "impersonate", None):
        session_kwargs["impersonate"] = args.impersonate
    try:
        from . import Session

        with Session(**session_kwargs) as session:
            response = session.request(method.upper(), args.url, **kwargs)
    except Exception as error:  # noqa: BLE001 - the CLI reports, not raises
        if not exit_on_error:
            raise
        print(f"error: {error}", file=sys.stderr)
        return 1

    if getattr(args, "output", None) or getattr(args, "download", False):
        import os

        target = args.output or os.path.basename(args.url.rstrip("/").split("?")[0]) or "download"
        response.save(target)
    elif getattr(args, "headers", False):
        for name, value in response.headers.items():
            print(f"{name}: {value}")
    elif getattr(args, "body", False) or getattr(args, "verbose", False):
        print(response.text if response.ok else response.content)
    else:
        try:
            import json

            print(json.dumps(response.json(), indent=2, ensure_ascii=False))
        except Exception:
            print(response.text if response.ok else response.content)
    return 0 if response.ok else 1


def handle_run(path: str, exit_on_error: bool = True) -> int:
    """Run every request in a ``.http`` file (curl_cffi's ``run FILE``)."""
    import sys

    from . import request as _request

    try:
        text = open(path, encoding="utf-8").read()
    except OSError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    requests = parse_http_file(text)
    if not requests:
        print(f"error: no requests in {path}", file=sys.stderr)
        return 1
    failed = 0
    for entry in requests:
        try:
            response = _request(entry["method"], entry["url"], headers=entry.get("headers") or None)
        except Exception as error:  # noqa: BLE001 - the runner reports, not raises
            print(f"error: {entry['url']}: {error}", file=sys.stderr)
            failed += 1
            continue
        print(f"# {entry['method']} {entry['url']} -> {response.status_code}")
        print(response.text)
    return 1 if failed else 0


def parse_http_file(text: str) -> list[dict[str, Any]]:
    """Parse a ``.http``-style document into request descriptions."""
    requests: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith(("GET ", "POST ", "PUT ", "PATCH ", "DELETE ",
                                "HEAD ", "OPTIONS ", "TRACE ", "QUERY ")):
            method, _, url = stripped.partition(" ")
            current = {"method": method, "url": url, "headers": {}}
            requests.append(current)
        elif current is not None and ":" in stripped and not stripped.startswith("{"):
            name, _, value = stripped.partition(":")
            current["headers"][name.strip()] = value.strip()
    return requests


def print_doctor() -> None:
    """Print an environment self-check (curl_cffi's ``doctor``)."""
    import os

    import requests_core as rc

    print(f"requests_core {getattr(rc, '__version__', 'unknown')}")
    print(f"ABI {rc.ABI_VERSION}")
    library = rc.library()
    print(f"native: {library.path}")
    print(f"profiles: {len(rc.profiles())} (presets {len(rc.targets())})")


def main() -> None:
    """``requests-core <verb> URL ITEM...`` — curl_cffi's CLI shape."""
    import sys

    argv = sys.argv[1:]
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__ or "", file=sys.stderr) if False else None
        print(_help_text())
        raise SystemExit(0 if argv else 2)
    command, rest = argv[0], argv[1:]
    if command.lower() in VERBS:
        parser = _verb_parser(command.lower())
        # Items may follow an option (`post URL --form a=1`), which argparse's
        # plain parse_args rejects after a `nargs="*"` positional.
        args = parser.parse_intermixed_args(rest)
        raise SystemExit(handle_request(args, command))
    if command == "run":
        if not rest:
            print("error: run needs a FILE", file=sys.stderr)
            raise SystemExit(2)
        raise SystemExit(handle_run(rest[0]))
    if command == "doctor":
        print_doctor()
        raise SystemExit(0)
    # A bare URL falls back to the simple one-shot mode.
    from .__main__ import main as _main

    raise SystemExit(_main(argv))


def _help_text() -> str:
    return """Usage: requests-core <command> [options]

HTTP request CLI with browser impersonation.

HTTP verbs:
  get, post, put, delete, patch    Make an HTTP request
  head, options, trace, query      (case-insensitive)

Request items (for HTTP verb commands):
  Header:Value   HTTP header
  param==value   Query parameter
  field=value    Data field
  field:=json    Raw JSON field
  @file          File upload
  +key=value     Cookie

Tools:
  run FILE                         Run requests from a .http file
  doctor                           Dump diagnostic information
"""
