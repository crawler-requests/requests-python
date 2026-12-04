"""`requests_core.impersonate`: profile names and metadata (curl_cffi's name)."""
from __future__ import annotations

from typing import Any

from . import (DEFAULT_CHROME, DEFAULT_CHROME_ANDROID, DEFAULT_EDGE, DEFAULT_FIREFOX,
               DEFAULT_SAFARI, DEFAULT_SAFARI_BETA, DEFAULT_SAFARI_IOS,
               DEFAULT_SAFARI_IOS_BETA, DEFAULT_TOR, profile_info, profiles, targets)
from ._fingerprints import ExtraFingerprints
from ._typing import (BrowserType, BrowserTypeLiteral, ExtraFpDict, TLS_CIPHER_NAME_MAP,
                      TLS_EC_CURVES_MAP, TLS_EXTENSION_NAME_MAP, TLS_VERSION_MAP)
from .utils import normalize_browser_type, toggle_extension

# The alias table curl_cffi keeps in this module (short name -> preset).
REAL_TARGET_MAP = {
    "chrome": DEFAULT_CHROME, "edge": DEFAULT_EDGE, "firefox": DEFAULT_FIREFOX,
    "safari": DEFAULT_SAFARI, "safari_ios": DEFAULT_SAFARI_IOS,
    "safari_beta": DEFAULT_SAFARI_BETA, "safari_ios_beta": DEFAULT_SAFARI_IOS_BETA,
    "chrome_android": DEFAULT_CHROME_ANDROID, "tor": DEFAULT_TOR,
}

__all__ = [
    "BrowserType", "BrowserTypeLiteral", "ExtraFingerprints", "ExtraFpDict",
    "REAL_TARGET_MAP", "TLS_CIPHER_NAME_MAP", "TLS_EC_CURVES_MAP",
    "TLS_EXTENSION_NAME_MAP", "TLS_VERSION_MAP",
    "DEFAULT_CHROME", "DEFAULT_CHROME_ANDROID", "DEFAULT_EDGE", "DEFAULT_FIREFOX",
    "DEFAULT_SAFARI", "DEFAULT_SAFARI_BETA", "DEFAULT_SAFARI_IOS",
    "DEFAULT_SAFARI_IOS_BETA", "DEFAULT_TOR",
    "normalize_browser_type", "profile_info", "profiles", "targets", "toggle_extension",
]
