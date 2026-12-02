#!/usr/bin/env python3
"""Version bookkeeping for the vendored rust-curl-impersonate library.

The engine publishes releases faster than this package; `embed_native.py`
fetches a release, this script records what was vendored and checks it has not
drifted.

    python3 scripts/native_versions.py refresh     # rewrite MANIFEST.json from disk
    python3 scripts/native_versions.py check       # exit 1 on drift or bad manifest
    python3 scripts/native_versions.py status      # print vendored tag/ABI/versions

`refresh` recomputes the sha256 of every file under requests_core/native/ and
the ABI version reported by the host's library, and writes them into
requests_core/native/MANIFEST.json (the `tag` is read from native/VERSION).
`check` is the CI gate: a changed vendored file, a missing header, or a
runtime ABI below the manifest's `abi_version` fails the build. It does not
need the network.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
NATIVE = HERE / "requests_core" / "native"
MANIFEST = NATIVE / "MANIFEST.json"
NATIVE_PATTERNS = ("*.so", "*.dylib", "*.dll", "rci.h")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _files() -> list[Path]:
    files = []
    for platform in sorted(NATIVE.iterdir()):
        if not platform.is_dir():
            continue
        for pattern in NATIVE_PATTERNS:
            files.extend(sorted(path for path in platform.glob(pattern)
                                if path.is_file() and not path.is_symlink()))
    # The contract files are shared by every platform and drive the runtime
    # gate, so they are tracked too: an edit there must fail `check`.
    for shared in ("abi-lock.json", "abi-shapes.json"):
        path = NATIVE / shared
        if path.is_file():
            files.append(path)
    return files


def _vendored_tag() -> str:
    version = NATIVE / "VERSION"
    return version.read_text().strip() if version.exists() else "unknown"


def _host_platform() -> str:
    sys.path.insert(0, str(HERE))
    from requests_core._ffi import platform_triple
    return platform_triple()


def _host_abi_version() -> int | None:
    sys.path.insert(0, str(HERE))
    from requests_core._ffi import Library
    try:
        return Library().version
    except Exception:
        return None


def refresh() -> int:
    payload = {
        "upstream": "https://github.com/crawler-requests/rust-curl-impersonate",
        "tag": _vendored_tag(),
        "abi_version": _host_abi_version(),
        "artifact_prefix": "rust-curl-impersonate-ffi",
        "files": [
            {"path": str(path.relative_to(NATIVE)), "sha256": _sha256(path), "bytes": path.stat().st_size}
            for path in _files()
        ],
        "notes": "regenerate with scripts/native_versions.py refresh; do not edit by hand",
    }
    MANIFEST.write_text(json.dumps(payload, indent=2, sort_keys=False) + "\n")
    print(f"wrote {MANIFEST.relative_to(HERE)}: tag={payload['tag']} abi={payload['abi_version']} files={len(payload['files'])}")
    return 0


def _load_manifest() -> dict:
    if not MANIFEST.exists():
        raise SystemExit(f"{MANIFEST} is missing; run `native_versions.py refresh`")
    payload = json.loads(MANIFEST.read_text())
    for key in ("tag", "abi_version", "files"):
        if key not in payload:
            raise SystemExit(f"{MANIFEST} has no {key!r}; run `native_versions.py refresh`")
    return payload


def check() -> int:
    manifest = _load_manifest()
    problems = []

    # 1. Every recorded file exists and has the recorded hash.
    for entry in manifest["files"]:
        path = NATIVE / entry["path"]
        if not path.exists():
            problems.append(f"missing: {entry['path']}")
        elif _sha256(path) != entry["sha256"]:
            problems.append(f"changed: {entry['path']}")

    # 2. Every file on disk is recorded (so a new platform cannot sneak in
    #    without a refresh).
    recorded = {entry["path"] for entry in manifest["files"]}
    for path in _files():
        if str(path.relative_to(NATIVE)) not in recorded:
            problems.append(f"unrecorded: {path.relative_to(NATIVE)}")

    # 3. The runtime ABI must satisfy the manifest (version 3 supersedes 2, a
    #    lower one does not).
    host_platform = _host_platform()
    recorded_abi = manifest["abi_version"]
    if host_platform and not any(entry["path"].startswith(host_platform + "/") for entry in manifest["files"]):
        problems.append(f"no vendored library for host platform {host_platform}")
    runtime_abi = _host_abi_version()
    if runtime_abi is not None and runtime_abi < recorded_abi:
        problems.append(f"runtime ABI {runtime_abi} < manifest ABI {recorded_abi}")

    if problems:
        print("native manifest check FAILED:")
        for problem in problems:
            print(" -", problem)
        return 1
    print(f"native manifest OK (tag={manifest['tag']}, abi={recorded_abi}, files={len(manifest['files'])})")
    return 0


def status() -> int:
    manifest = _load_manifest()
    print(f"vendored tag:  {manifest['tag']}")
    print(f"manifest abi:  {manifest['abi_version']}")
    print(f"runtime abi:   {_host_abi_version()}")
    print(f"host platform: {_host_platform()}")
    platforms = sorted({entry["path"].split("/")[0] for entry in manifest["files"]})
    print(f"platforms ({len(platforms)}): {', '.join(platforms)}")
    return 0


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in {"refresh", "check", "status"}:
        print(__doc__)
        return 2
    return {"refresh": refresh, "check": check, "status": status}[argv[0]]()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
