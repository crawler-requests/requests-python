#!/usr/bin/env python
"""Packaging for requests-core.

A wheel carries only this host's rust-curl-impersonate shared library under
requests_core/native/<target-triple>/, so the artifact stays tens of megabytes
instead of the sum of every platform. Run scripts/embed_native.py first.
"""
from __future__ import annotations

import sys
from pathlib import Path

from setuptools import setup, find_packages

HERE = Path(__file__).resolve().parent
NATIVE = HERE / "requests_core" / "native"
NATIVE_PATTERNS = ("*.so", "*.dylib", "*.dll", "rci.h")


def host_native_files() -> list[str]:
    """The vendored files the runtime would load on this interpreter, repo-relative."""
    sys.path.insert(0, str(HERE))
    from requests_core._ffi import candidate_dirs

    files = []
    for directory in candidate_dirs():
        path = Path(directory)
        # Only vendored directories are packaged; an explicit env override may
        # point elsewhere and must not leak a user's local build into a wheel.
        if not path.is_dir() or (path != NATIVE and NATIVE not in path.parents):
            continue
        for pattern in NATIVE_PATTERNS:
            for file in sorted(path.glob(pattern)):
                if file.is_file() and not file.is_symlink():
                    files.append(str(file.relative_to(HERE / "requests_core")))
        if files:
            # These drive the runtime ABI gate and contract check and are one
            # file each, shared by every platform; package them once.
            for shared in ("native/MANIFEST.json", "native/abi-lock.json", "native/abi-shapes.json"):
                if (HERE / "requests_core" / shared).is_file():
                    files.append(shared)
            return files
    return []


if sys.argv[1] == "sdist":
    # An sdist ships no binaries; a consumer runs scripts/embed_native.py.
    package_data: dict[str, list[str]] = {}
else:
    files = host_native_files()
    if not files:
        raise SystemExit(
            "no native library for this platform under requests_core/native/; "
            "run `python3 scripts/embed_native.py` first"
        )
    package_data = {"requests_core": files}

setup(
    name="requests-core",
    version="0.2.0",
    description="requests-shaped Python client over the rust-curl-impersonate browser-fingerprint engine",
    long_description=(HERE / "README.md").read_text(encoding="utf-8") if (HERE / "README.md").exists() else "",
    long_description_content_type="text/markdown",
    license="MIT",
    packages=find_packages(exclude=("tests", "example", "build", "dist", "scripts")),
    package_data={**package_data, "requests_core": [*package_data.get("requests_core", []), "py.typed"]},
    include_package_data=True,
    python_requires=">=3.8",
    entry_points={"console_scripts": [
        "requests-core=requests_core.cli:main",
        # curl_cffi's command name, so a script calling `curl-cffi get ...`
        # works after `pip install` without edits.
        "curl-cffi=requests_core.cli:main",
    ]},
    project_urls={
        "Source": "https://github.com/crawler-requests/requests-python",
        "Engine": "https://github.com/crawler-requests/rust-curl-impersonate",
        "Changelog": "https://github.com/crawler-requests/requests-python/commits/main",
    },
    keywords=["http", "tls", "ja3", "ja4", "fingerprint", "curl-impersonate", "impersonate", "http2", "http3"],
    classifiers=[
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.8",
        "Programming Language :: Python :: 3.9",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Programming Language :: Python :: 3.13",
        "Topic :: Internet :: WWW/HTTP",
        "Topic :: Security",
        "Operating System :: POSIX :: Linux",
        "Operating System :: MacOS",
        "Operating System :: Microsoft :: Windows",
        "Typing :: Typed",
    ],
)
