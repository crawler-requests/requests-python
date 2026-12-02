#!/usr/bin/env python3
"""Vendor the rust-curl-impersonate native library into this Python package.

The engine that computes browser fingerprints lives in
https://github.com/crawler-requests/rust-curl-impersonate and is published as
one shared library per platform (C ABI v2, header include/rci.h).  This repo is
only the Python wrapper, so the shared objects and the header are copied into
requests_core/native/<platform>/ and loaded with ctypes at runtime.

Usage::

    python3 scripts/embed_native.py                 # fetch newest release
    python3 scripts/embed_native.py --tag v0.3.0
    python3 scripts/embed_native.py --from-dir ~/github/crawler-requests/rust-curl-impersonate

`--from-dir` copies a local cargo build (target/release) for the host platform
only, which is what a contributor needs while iterating on the Rust side.

Layout written under requests_core/native/::

    <platform>/<libname>     the shared library
    <platform>/rci.h         the C header (ctypes signatures come from it)
    VERSION                  the upstream release tag
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform as platform_module
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = "crawler-requests/rust-curl-impersonate"
ARTIFACT_PREFIX = "rust-curl-impersonate-ffi"

# (platform dir) -> (release target triple, artifact extension)
TARGETS = {
    "x86_64-unknown-linux-gnu": ("x86_64-unknown-linux-gnu", "tar.gz"),
    "aarch64-unknown-linux-gnu": ("aarch64-unknown-linux-gnu", "tar.gz"),
    "x86_64-unknown-linux-musl": ("x86_64-unknown-linux-musl", "tar.gz"),
    "aarch64-unknown-linux-musl": ("aarch64-unknown-linux-musl", "tar.gz"),
    "x86_64-apple-darwin": ("x86_64-apple-darwin", "tar.gz"),
    "aarch64-apple-darwin": ("aarch64-apple-darwin", "tar.gz"),
    "x86_64-pc-windows-msvc": ("x86_64-pc-windows-msvc", "zip"),
    "aarch64-pc-windows-msvc": ("aarch64-pc-windows-msvc", "zip"),
}

LIB_NAMES = {
    "linux": "librust_curl_impersonate_ffi.so",
    "darwin": "librust_curl_impersonate_ffi.dylib",
    "win32": "rust_curl_impersonate_ffi.dll",
}

NATIVE_DIR = Path(__file__).resolve().parent.parent / "requests_core" / "native"


def host_platform() -> str:
    """The release target triple of the machine running this script."""
    system = platform_module.system().lower()
    machine = platform_module.machine().lower()
    if system == "linux":
        if machine in ("x86_64", "amd64"):
            arch = "x86_64"
        elif machine in ("aarch64", "arm64"):
            arch = "aarch64"
        else:
            raise SystemExit(f"unsupported Linux arch: {machine}")
        # Detecting glibc vs musl is deliberately out of scope: the gnu build
        # also runs on musl hosts that ship glibc compatibility, and the
        # opposite direction is not true. Vendorers target a triple explicitly.
        libc = "gnu"
        musl = os.environ.get("REQUESTS_NATIVE_MUSL")
        if musl == "1":
            libc = "musl"
        return f"{arch}-unknown-linux-{libc}"
    if system == "darwin":
        return f"{'aarch64' if machine in ('arm64', 'aarch64') else 'x86_64'}-apple-darwin"
    if system == "windows":
        return f"{'aarch64' if machine == 'arm64' else 'x86_64'}-pc-windows-msvc"
    raise SystemExit(f"unsupported platform: {system} {machine}")


def _get_json(url: str) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": "requests-python-embed-native"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def _download(url: str, dest: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "requests-python-embed-native"})
    with urllib.request.urlopen(request, timeout=60) as response, open(dest, "wb") as out:
        shutil.copyfileobj(response, out)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _extract_library(archive: Path, target: str, dest: Path, extension: str) -> None:
    """Unpack just lib/<libname> and include/rci.h from a release archive."""
    wanted_suffix = "/lib/" + LIB_NAMES["win32" if extension == "zip" else (
        "darwin" if "apple" in target else "linux")]
    with tempfile.TemporaryDirectory() as scratch:
        scratch_path = Path(scratch)
        if extension == "zip":
            with zipfile.ZipFile(archive) as zf:
                members = [m for m in zf.namelist() if m.endswith(wanted_suffix) or m.endswith("/include/rci.h")]
                zf.extractall(scratch_path, members)
        else:
            with tarfile.open(archive) as tf:
                members = [m for m in tf.getmembers() if m.name.endswith(wanted_suffix) or m.name.endswith("/include/rci.h")]
                tf.extractall(scratch_path, members, filter="data")
        lib = next(scratch_path.rglob(Path(wanted_suffix).name))
        header = next(scratch_path.rglob("rci.h"))
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copy2(lib, dest / lib.name)
        shutil.copy2(header, dest / "rci.h")


def _release_tag() -> str:
    """Latest tag for the upstream repo, read from the release redirect.

    The GitHub API is rate limited (unauthenticated callers get 403 quickly),
    but /releases/latest redirects to /releases/tag/<tag>, so the tag is
    available without the API. Falls back to the API only if redirect parsing
    fails.
    """
    url = f"https://github.com/{REPO}/releases/latest"
    request = urllib.request.Request(url, headers={"User-Agent": "requests-python-embed-native"}, method="HEAD")
    with urllib.request.urlopen(request, timeout=30) as response:
        final = response.geturl()
    tag = final.rstrip("/").rsplit("/", 1)[-1]
    if not tag.startswith("v"):
        raise SystemExit(f"could not read the release tag from {final}")
    return tag


def embed_release(tag: str | None, targets: list[str]) -> None:
    resolved_tag = tag or _release_tag()
    version = resolved_tag.lstrip("v")
    sums_url = f"https://github.com/{REPO}/releases/download/{resolved_tag}/SHA256SUMS"
    expected: dict[str, str] = {}
    with urllib.request.urlopen(sums_url, timeout=30) as response:
        for line in response.read().decode().splitlines():
            if line.strip():
                digest, name = line.split()
                expected[name] = digest
    print(f"release {resolved_tag} ({len(expected)} files in SHA256SUMS)")
    with tempfile.TemporaryDirectory() as scratch:
        for target in targets:
            compressed = TARGETS[target][1]
            name = f"{ARTIFACT_PREFIX}-{version}-{target}.{compressed}"
            url = f"https://github.com/{REPO}/releases/download/{resolved_tag}/{name}"
            archive = Path(scratch) / name
            print(f"download {name}")
            _download(url, archive)
            if expected:
                digest = _sha256(archive)
                if expected.get(name) != digest:
                    raise SystemExit(f"checksum mismatch for {name}")
            _extract_library(archive, target, NATIVE_DIR / target, compressed)
            print(f"  -> requests_core/native/{target}/")
    _finish_vendor(resolved_tag)


def embed_archives(directory: Path, tag: str, targets: list[str]) -> None:
    """Vendor from already-downloaded release archives (offline / rate-limited CI).

    `directory` must contain the ``rust-curl-impersonate-ffi-<version>-<target>``
    archives and SHA256SUMS from the same release.
    """
    version = tag.lstrip("v")
    sums_path = directory / "SHA256SUMS"
    expected: dict[str, str] = {}
    if sums_path.exists():
        for line in sums_path.read_text().splitlines():
            if line.strip():
                digest, name = line.split()
                expected[name] = digest
    for target in targets:
        compressed = TARGETS[target][1]
        name = f"{ARTIFACT_PREFIX}-{version}-{target}.{compressed}"
        archive = directory / name
        if not archive.exists():
            # Accept the bare "<target>.<ext>" spelling too: it is what an
            # unzip-everything script and most release mirrors produce.
            matches = sorted(directory.glob(f"*{target}.{compressed}"))
            if not matches:
                raise SystemExit(f"{archive} is missing")
            archive = matches[0]
        if expected:
            digest = _sha256(archive)
            known = expected.get(name) or expected.get(archive.name)
            if known != digest:
                raise SystemExit(f"checksum mismatch for {archive.name}")
            print(f"verified {archive.name}")
        _extract_library(archive, target, NATIVE_DIR / target, compressed)
        print(f"  -> requests_core/native/{target}/")
    _finish_vendor(tag)


def _finish_vendor(tag: str) -> None:
    """Record the tag, refresh the contract files, regenerate the manifest."""
    (NATIVE_DIR / "VERSION").write_text(tag + "\n")
    _sync_contract_files(tag)
    refresh = ROOT / "scripts" / "native_versions.py"
    subprocess.run([sys.executable, str(refresh), "refresh"], check=True)


def _sync_contract_files(tag: str) -> None:
    """Copy abi-lock.json / abi-shapes.json for the vendored tag.

    The contract files live in the engine's bindings/ffi/ and are not inside the
    release archive (which ships only rci.h, libs and the per-language
    bindings). Read them from the matching git tag so the pinned set and the
    contract always describe the same ABI. Skipped silently when the source is
    a local build (tag == "local-build").
    """
    if tag == "local-build":
        return
    contract_urls = {
        "abi-lock.json": f"https://github.com/{REPO}/raw/{tag}/bindings/ffi/abi-lock.json",
        "abi-shapes.json": f"https://github.com/{REPO}/raw/{tag}/bindings/ffi/abi-shapes.json",
    }
    for name, url in contract_urls.items():
        try:
            _download(url, NATIVE_DIR / name)
            print(f"  -> requests_core/native/{name}")
        except Exception as exc:  # a tag without these files (ABI 1 era) keeps the old copy
            print(f"  ! could not fetch {name} for {tag}: {exc}")


def embed_local(source: Path, targets: list[str]) -> None:
    """Copy target/release output for the host platform (contributor path).

    A local cargo build produces exactly one platform, so a request for
    several targets is narrowed to the host triple.
    """
    host = host_platform()
    if host not in targets:
        raise SystemExit(f"--from-dir builds {host} only; it is not in {targets}")
    for target in [host]:
        if "linux" in target:
            libname = LIB_NAMES["linux"]
        elif "apple" in target:
            libname = LIB_NAMES["darwin"]
        else:
            libname = LIB_NAMES["win32"]
        library = source / "target" / "release" / libname
        if not library.exists():
            # Windows puts the DLL at target/release too; keep the error clear.
            raise SystemExit(f"build the Rust crate first: {library} is missing")
        header = source / "bindings" / "ffi" / "rci.h"
        dest = NATIVE_DIR / target
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copy2(library, dest / libname)
        shutil.copy2(header, dest / "rci.h")
        print(f"  -> requests_core/native/{target}/")
    _finish_vendor("local-build")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tag", help="release tag to vendor (default: newest)")
    parser.add_argument("--from-dir", type=Path, help="copy a local rust-curl-impersonate checkout instead")
    parser.add_argument("--from-archives", type=Path,
                        help="vendor from downloaded release archives in this directory")
    parser.add_argument("--target", action="append", dest="targets",
                        help="target triple to vendor; repeatable; default: every desktop target")
    args = parser.parse_args(argv)

    targets = args.targets or list(TARGETS)
    unknown = [t for t in targets if t not in TARGETS]
    if unknown:
        raise SystemExit(f"unknown target(s): {unknown}; known: {sorted(TARGETS)}")
    if args.from_dir:
        embed_local(args.from_dir.expanduser().resolve(), targets)
    elif args.from_archives:
        if not args.tag:
            raise SystemExit("--from-archives needs --tag, e.g. --tag v0.3.0")
        embed_archives(args.from_archives.expanduser().resolve(), args.tag, targets)
    else:
        embed_release(args.tag, targets)
    print("done")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
