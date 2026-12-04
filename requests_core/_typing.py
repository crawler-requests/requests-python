"""The typing aliases curl_cffi's module exports, so `from ... import X` works."""
from __future__ import annotations

from enum import Enum
from typing import Any, Callable, Iterable, Literal, Mapping, Optional, Sequence, TypedDict, Union, Unpack

from ._cookies import Cookies
from ._structures import CaseInsensitiveDict

HeaderTypes = Union[Mapping[str, Any], Iterable[Sequence[str]], CaseInsensitiveDict, None]
CookieTypes = Union[Cookies, Mapping[str, str], Iterable[Sequence[str], None]] if False else Any  # noqa: E501
ProxySpec = Union[str, Mapping[str, str], None]
from ._response import Request  # noqa: E402  (curl_cffi's `Request` model)
RequestParams = dict
SessionRequestParams = dict
ThreadType = Any
BrowserTypeLiteral = Literal[
    # Edge
    "edge99", "edge101",
    # Chrome
    "chrome99", "chrome100", "chrome101", "chrome104", "chrome107", "chrome110",
    "chrome116", "chrome119", "chrome120", "chrome123", "chrome124", "chrome131",
    "chrome133a", "chrome136", "chrome142", "chrome145", "chrome146",
    "chrome99_android", "chrome131_android",
    # Safari
    "safari153", "safari155", "safari170", "safari172_ios", "safari180",
    "safari180_ios", "safari184", "safari184_ios", "safari260", "safari2601",
    "safari260_ios",
    # Firefox
    "firefox133", "firefox135", "firefox144", "firefox147", "tor145",
    # aliases
    "chrome", "edge", "safari", "safari_ios", "safari_beta", "safari_ios_beta",
    "chrome_android", "firefox", "tor",
    # deprecated aliases curl_cffi still accepts
    "safari15_3", "safari15_5", "safari17_0", "safari17_2_ios", "safari18_0",
    "safari18_0_ios", "safari18_4", "safari18_4_ios",
]
"""The preset names curl_cffi's type checker accepts; ``profiles()`` is the
live list, which is a superset (fingerprint-library records included)."""
HttpMethod = Literal["GET", "POST", "PUT", "DELETE", "OPTIONS", "HEAD", "TRACE", "PATCH", "QUERY"]

HttpVersionLiteral = Literal["v1", "v2", "v2tls", "v2_prior_knowledge", "v3", "v3only"]
"""curl_cffi's ``http_version`` literals (plus the enum's integer members)."""

RetryBackoff = Literal["linear", "exponential"]
"""curl_cffi's ``RetryStrategy.backoff``."""

NotSetType = Any
"""The type of the ``NOT_SET`` sentinel."""
ExtraFpDict = dict
"""The dict shape ``extra_fp=`` also accepts."""

StreamRequestParams = dict
"""The request-level parameters ``stream()`` takes (a TypedDict in curl_cffi)."""

# curl_cffi's default preset per family (the newest it ships).
DEFAULT_CHROME = "chrome146"
DEFAULT_EDGE = "edge101"
DEFAULT_FIREFOX = "firefox147"
DEFAULT_SAFARI = "safari2601"
DEFAULT_SAFARI_IOS = "safari260_ios"
DEFAULT_SAFARI_BETA = "safari2601"
DEFAULT_SAFARI_IOS_BETA = "safari260_ios"
DEFAULT_CHROME_ANDROID = "chrome131_android"
DEFAULT_TOR = "tor145"

TLS_VERSION_MAP = {0x0301: "TLSv1.0", 0x0302: "TLSv1.1", 0x0303: "TLSv1.2", 0x0304: "TLSv1.3"}
TLS_CIPHER_NAME_MAP: dict[int, str] = {}
TLS_EC_CURVES_MAP = {23: "P-256", 24: "P-384", 25: "P-521", 29: "X25519",
                     4588: "X25519MLKEM768"}
TLS_EXTENSION_NAME_MAP: dict[int, str] = {
    0: "server_name", 5: "status_request", 10: "supported_groups",
    11: "ec_point_formats", 13: "signature_algorithms", 16: "application_layer_protocol_negotiation",
    23: "extended_master_secret", 27: "compress_certificate", 35: "session_ticket",
    43: "supported_versions", 45: "psk_key_exchange_modes", 51: "key_share",
    65037: "application_settings", 65281: "renegotiation_info"}


class BrowserType(str, Enum):
    """curl_cffi's deprecated ``BrowserType`` enum: ``BrowserType.chrome`` etc."""

    chrome = "chrome"
    edge = "edge"
    safari = "safari"
    safari_ios = "safari_ios"
    safari_beta = "safari_beta"
    safari_ios_beta = "safari_ios_beta"
    chrome_android = "chrome_android"
    firefox = "firefox"
    tor = "tor"
    chrome99 = "chrome99"
    chrome100 = "chrome100"
    chrome101 = "chrome101"
    chrome104 = "chrome104"
    chrome107 = "chrome107"
    chrome110 = "chrome110"
    chrome116 = "chrome116"
    chrome119 = "chrome119"
    chrome120 = "chrome120"
    chrome123 = "chrome123"
    chrome124 = "chrome124"
    chrome131 = "chrome131"
    chrome99_android = "chrome99_android"
    chrome131_android = "chrome131_android"
    chrome133a = "chrome133a"
    chrome136 = "chrome136"
    chrome142 = "chrome142"
    chrome145 = "chrome145"
    chrome146 = "chrome146"
    edge99 = "edge99"
    edge101 = "edge101"
    safari153 = "safari153"
    safari155 = "safari155"
    safari15_3 = "safari15_3"
    safari15_5 = "safari15_5"
    safari17_0 = "safari17_0"
    safari170 = "safari170"
    safari17_2_ios = "safari17_2_ios"
    safari172_ios = "safari172_ios"
    safari180 = "safari180"
    safari180_ios = "safari180_ios"
    safari18_0 = "safari18_0"
    safari18_0_ios = "safari18_0_ios"
    safari18_4 = "safari18_4"
    safari18_4_ios = "safari18_4_ios"
    safari184 = "safari184"
    safari184_ios = "safari184_ios"
    safari260 = "safari260"
    safari2601 = "safari2601"
    safari260_ios = "safari260_ios"
    firefox133 = "firefox133"
    firefox135 = "firefox135"
    firefox144 = "firefox144"
    firefox147 = "firefox147"
    tor145 = "tor145"


def _not_set():
    """The sentinel's definition lives in the package; re-exported for `utils`."""
    from . import NOT_SET as sentinel
    return sentinel


TYPE_CHECKING = False
