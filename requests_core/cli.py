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


def build_parser() -> argparse.ArgumentParser:
    """The full parser (``python -m requests_core``'s)."""
    from .__main__ import _build

    return _build([])


def handle_request(args: argparse.Namespace, method: str, exit_on_error: bool = True) -> int:
    """Send the request ``args`` describes and print the response."""
    from . import request as _request

    try:
        response = _request(method, args.url, timeout=getattr(args, "timeout", None))
    except Exception as error:  # noqa: BLE001 - the CLI reports, not raises
        if exit_on_error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        raise
    print(response.text)
    return 0


def handle_run(args: argparse.Namespace) -> None:
    """Run an HTTP file (``.http``/``.har``). Not implemented here."""
    raise NotImplementedError(
        "requests_core has no HTTP-file/HAR runner; use `python -m requests_core <url>`")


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
    """The CLI entry point, curl_cffi's signature (``python -m requests_core``)."""
    from .__main__ import main as _main

    _main(None)


__all__ = ["ParsedItems", "SUPPORTED_METHODS", "build_parser", "handle_request",
           "handle_run", "main", "parse_http_file", "parse_request_items",
           "print_doctor", "process_url"]
