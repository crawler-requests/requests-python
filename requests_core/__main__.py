"""``python -m requests_core``: a small command line over the same client.

    python -m requests_core https://example.com/
    python -m requests_core -X POST -d '{"a":1}' -H 'Content-Type: application/json' https://httpbin.org/post
    python -m requests_core --profiles
    python -m requests_core --profile-info firefox155
    python -m requests_core --impersonate chrome150 https://tls.peet.ws/api/all
"""
from __future__ import annotations

import argparse
import json
import sys

import requests_core as rc


def _build(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="requests_core", description="a requests-shaped client over rust-curl-impersonate")
    parser.add_argument("url", nargs="?", help="the URL to fetch")
    parser.add_argument("-X", "--method", default="GET", help="HTTP method (default GET)")
    parser.add_argument("-d", "--data", help="request body (a string, or a JSON object with -H application/json)")
    parser.add_argument("-H", "--header", action="append", default=[], metavar="NAME: VALUE", help="request header; repeatable")
    parser.add_argument("-b", "--cookie", help="cookies as 'a=1; b=2'")
    parser.add_argument("-u", "--auth", metavar="USER:PASSWORD", help="Basic auth")
    parser.add_argument("-L", "--location", action="store_true", help="follow redirects (the default)")
    parser.add_argument("--no-location", action="store_true", help="do not follow redirects")
    parser.add_argument("-k", "--insecure", action="store_true", help="skip TLS verification (verify=False)")
    parser.add_argument("--proxy", help="proxy URL")
    parser.add_argument("--timeout", type=float, default=None, help="timeout in seconds")
    parser.add_argument("--profile", default="chrome150", help="impersonation profile (default chrome150)")
    parser.add_argument("--impersonate", help="alias of --profile, curl_cffi's spelling")
    parser.add_argument("--json", action="store_true", help="pretty-print the body when it is JSON")
    parser.add_argument("-o", "--output", help="write the body to this file")
    parser.add_argument("-i", "--include", action="store_true", help="print the response headers, then the body")
    parser.add_argument("-v", "--verbose", action="store_true", help="print timing and connection information to stderr")
    parser.add_argument("--profiles", action="store_true", help="list every selectable profile and exit")
    parser.add_argument("--targets", action="store_true", help="list the 48 presets and exit")
    parser.add_argument("--profile-info", metavar="NAME", help="print a profile's metadata and exit")
    parser.add_argument("--version", action="store_true", help="print the ABI version and exit")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _build(sys.argv[1:] if argv is None else argv)
    if args.version:
        print(rc.version())
        return 0
    if args.targets:
        print("\n".join(rc.targets()))
        return 0
    if args.profiles:
        print("\n".join(rc.profiles()))
        return 0
    if args.profile_info:
        try:
            print(json.dumps(rc.profile_info(args.profile_info), indent=2))
        except rc.ImpersonateError as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        return 0
    if not args.url:
        print("error: a URL is required (or --profiles/--targets/--profile-info/--version)", file=sys.stderr)
        return 2

    headers = {}
    for item in args.header:
        name, _, value = item.partition(":")
        headers[name.strip()] = value.strip()
    data = args.data
    if args.method.upper() == "GET" and not data:
        data = None
    kwargs = {
        "profile": args.impersonate or args.profile,
        "headers": headers or None,
        "allow_redirects": not args.no_location,
        "verify": not args.insecure,
    }
    if data is not None:
        kwargs["body"] = data
    if args.cookie:
        kwargs["cookies"] = dict(item.split("=", 1) for item in args.cookie.split(";") if "=" in item)
    if args.auth:
        kwargs["auth"] = tuple(args.auth.split(":", 1))
    if args.proxy:
        kwargs["proxy"] = args.proxy
    if args.timeout:
        kwargs["timeout"] = args.timeout

    try:
        response = rc.request(args.method, args.url, **kwargs)
    except rc.RequestException as error:
        print(f"error: {error}", file=sys.stderr)
        hint = rc.exceptions.advice(error)
        if hint:
            print(f"hint: {hint}", file=sys.stderr)
        return 1

    if args.verbose:
        print(f"* {response.version_text} {response.status_code} {response.reason} "
              f"in {response.elapsed_ms} ms", file=sys.stderr)
        print(f"* {response.primary_ip or '-'}:{response.primary_port or '-'}  "
              f"body {response.download_size} B, headers {response.header_size} B", file=sys.stderr)

    body = response.content
    if args.output:
        with open(args.output, "wb") as handle:
            handle.write(body)
    elif args.json:
        try:
            print(json.dumps(response.json(), indent=2, ensure_ascii=False))
        except Exception:
            print(response.text if response.ok else body)
    elif args.include:
        for name, value in response.headers.items():
            print(f"{name}: {value}")
        print()
        print(response.text if response.ok else body)
    else:
        print(response.text if response.ok else body)
    return 0 if response.ok else 1


if __name__ == "__main__":
    # `python -m requests_core get URL ITEM...` uses the curl_cffi-shaped CLI;
    # a bare URL keeps the simple one-shot mode.
    from .cli import main as _cli_main
    from .cli import VERBS

    _argv = sys.argv[1:]
    if _argv and (_argv[0].lower() in VERBS or _argv[0] in ("run", "doctor")):
        _cli_main()
    else:
        sys.exit(main())
