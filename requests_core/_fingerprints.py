"""curl_cffi's ``ExtraFingerprints``: the per-request fingerprint knobs."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class ExtraFingerprints:
    """The ClientHello / HTTP-2 fields curl_cffi lets a caller tune.

    Field for field with ``curl_cffi.requests.utils.ExtraFingerprints``; the
    defaults are curl_cffi's, and :mod:`requests_core` maps each one onto an
    engine handle option.
    """

    tls_min_version: int = 6  # CurlSslVersion.TLSv1_2
    tls_grease: bool = False
    tls_permute_extensions: bool = False
    tls_cert_compression: str = "brotli"
    tls_signature_algorithms: Optional[list[str]] = None
    tls_delegated_credential: str = ""
    tls_record_size_limit: int = 0
    http2_stream_weight: int = 256
    http2_stream_exclusive: int = 1
    http2_no_priority: bool = False
    split_cookies: Optional[bool] = None
    form_boundary: Optional[bool] = None
    http3_sig_hash_algs: Optional[str] = None
    http3_tls_extension_order: Optional[str] = None


@dataclass
class RetryStrategy:
    """curl_cffi's retry policy: ``count`` attempts, then ``delay`` seconds
    with ``jitter`` and a ``backoff`` of ``"linear"``/``"exponential"``."""

    count: int = 0
    delay: float = 0.0
    jitter: float = 0.0
    backoff: str = "linear"

    def __post_init__(self) -> None:
        if self.count < 0:
            raise ValueError("retry.count must be >= 0")
        if self.delay < 0:
            raise ValueError("retry.delay must be >= 0")
        if self.jitter < 0:
            raise ValueError("retry.jitter must be >= 0")
        if self.backoff not in ("linear", "exponential"):
            raise ValueError("retry.backoff must be 'linear' or 'exponential'")
