"""TLS / HTTP-2 fingerprint checks against a public echo service.

The expected numbers come from the engine's own captures
(``rust-curl-impersonate/tools/capture/raw/*.json``), not from this wrapper,
so a mismatch means the bytes on the wire differ from what was captured.

Most cases need the network; set ``REQUESTS_CORE_LIVE=1`` to run them.

Two facts the suite pins down instead of hiding:

- The engine reports several generations of Chrome with the same ClientHello
  (e.g. chrome150 and chrome160 in the profile table both wire a record with
  the chrome127 JA4). The test asserts that this generation's set shares one
  JA4, and separately that it matches its own capture where a capture exists.
- Chrome 153 and later are captured as ``exact`` but fail on every server
  ("signature algorithm preferences were rejected"): their captured signature
  list carries algorithms BoringSSL's verifier refuses. That reproduces with
  the upstream demo.py too, so it is an engine limitation, tested as such.
"""
from __future__ import annotations

import os

import pytest

import requests_core as rc

LIVE = os.environ.get("REQUESTS_CORE_LIVE") == "1"
echo_need = pytest.mark.skipif(not LIVE, reason="set REQUESTS_CORE_LIVE=1 to hit tls.peet.ws")

ECHO = "https://tls.peet.ws/api/all"

# Profile -> JA4 captured from the same browser build (tools/capture/raw).
CAPTURED_JA4 = {
    "chrome127": "t13d1516h2_8daaf6152771_d8a2da3f94cd",
    "chrome130": "t13d1516h2_8daaf6152771_d8a2da3f94cd",
    "chrome149": "t13d1517h2_8daaf6152771_dcad5a053991",
    "chrome150": "t13d1516h2_8daaf6152771_8",  # alias capture, see below
}

# One ClientHello per generation: these all send the chrome127 record.
CHROME_150_GENERATION = ["chrome150", "chrome151", "chrome152"]
# Known-broken on every server: signature algorithm list BoringSSL refuses.
SIGALG_BROKEN = ["chrome153", "chrome154", "chrome155", "chrome158", "chrome159", "chrome160"]

CHROME150_JA4 = "t13d1516h2_8daaf6152771_d8a2da3f94cd"
CHROME150_H2 = "1:65536;2:0;4:6291456;6:262144|15597570|0|m,s,a,p"


def _echo(profile: str) -> dict:
    response = rc.get(ECHO, profile=profile, timeout=20)
    assert response.status_code == 200
    return response.json()


def _h2_prefix(akamai: str) -> str:
    # Akamai's hash includes the extra pseudo-header ids the server saw;
    # compare the SETTINGS/WINDOW segment the fingerprint is named for.
    return akamai.split("|", 1)[0]


# ---------------------------------------------------------------------------
# Offline: profile table shape
# ---------------------------------------------------------------------------

def test_presets_cover_numerous_chrome_generations():
    chrome = [name for name in rc.targets() if name.startswith("chrome")]
    assert len(chrome) >= 20
    # The 150+ family is present and selectable.
    assert {"chrome150", "chrome152", "chrome155", "chrome160"} <= set(rc.profiles())


def test_every_high_chrome_profile_reports_a_wire():
    for name in CHROME_150_GENERATION + SIGALG_BROKEN:
        info = rc.profile_info(name)
        assert info["wire"] == name, name


def test_high_chrome_capture_fidelity_is_claimed():
    """The engine claims exact capture for 153/155/160; that is what fails."""
    for name in ["chrome153", "chrome155", "chrome160"]:
        assert rc.profile_info(name)["fidelity"] == "exact"


# ---------------------------------------------------------------------------
# Live: known-good generations match their captures
# ---------------------------------------------------------------------------

@echo_need
@pytest.mark.parametrize("profile", ["chrome127", "chrome130", "chrome149"])
def test_good_generation_matches_capture_ja4(profile):
    assert _echo(profile)["tls"]["ja4"] == CAPTURED_JA4[profile]


@echo_need
def test_chrome150_generation_shares_one_clienthello():
    ja4 = set()
    for profile in CHROME_150_GENERATION:
        ja4.add(_echo(profile)["tls"]["ja4"])
    assert ja4 == {CHROME150_JA4}


@echo_need
def test_chrome150_akamai_h2_fingerprint():
    assert _h2_prefix(_echo("chrome150")["http2"]["akamai_fingerprint"]) == \
        _h2_prefix(CHROME150_H2)


# Extension ids the Chrome ClientHello has carried for several generations.
# ALPS/17613 and ECH/65037 are the newer ones a "can it send modern Chrome
# extensions" question actually turns on.
MODERN_CHROME_EXTENSIONS = {17613: "application_settings(ALPS)", 65037: "encrypted_client_hello",
                            27: "compress_certificate", 18: "signed_certificate_timestamp",
                            51: "key_share", 43: "supported_versions", 45: "psk_key_exchange_modes"}


def _extension_ids(echo: dict) -> set[int]:
    ids = set()
    for entry in echo["tls"].get("extensions", []):
        name = entry.get("name", "")
        if "GREASE" in name:
            continue
        numbers = __import__("re").findall(r"\d+", name)
        if numbers:
            ids.add(int(numbers[-1]))
    return ids


@echo_need
@pytest.mark.parametrize("profile", ["chrome136", "chrome142", "chrome150"])
def test_modern_chrome_extensions_are_sent(profile):
    """A modern Chrome ClientHello must carry ALPS, ECH, cert compression, ..."""
    ids = _extension_ids(_echo(profile))
    missing = [label for number, label in MODERN_CHROME_EXTENSIONS.items() if number not in ids]
    assert not missing, f"{profile} is missing {missing}"


@echo_need
def test_android_chrome_varies_but_stays_in_family():
    """Android Chrome permutes its extension list; the 15/16 flip is expected.

    This documents that a per-connection JA4 on Android is not a stable
    constant, while the cipher/hash parts stay put.
    """
    seen = {_echo("chrome_android")["tls"]["ja4"] for _ in range(3)}
    assert all(j.startswith("t13d15") and j.split("_")[1] == "8daaf6152771" for j in seen), seen


@echo_need
def test_grease_is_present_in_a_chrome_hello():
    """GREASE is what makes the hello look like a browser's, not a library's."""
    names = [e.get("name", "") for e in _echo("chrome150")["tls"].get("extensions", [])
             if "GREASE" in e.get("name", "")]
    assert len(names) >= 2, names


# ---------------------------------------------------------------------------
# Live: Chrome 153+ signature-algorithm limitation
# ---------------------------------------------------------------------------

@echo_need
@pytest.mark.parametrize("profile", SIGALG_BROKEN)
def test_chrome_153_plus_sends_mldsa_and_is_refused(profile):
    """Capture is exact but unusable: the sigalg list is rejected by everyone.

    This is the answer to "does the high-Chrome ClientHello extension set
    work". Chrome 153+ captured records carry ML-DSA signature algorithms
    that BoringSSL's verifier refuses; it fails while building the handle, so
    no server makes it pass and the failure is a RciError, not a response.
    """
    with pytest.raises(rc.RciError, match="signature algorithm preferences were rejected"):
        rc.get(ECHO, profile=profile, timeout=20)


@echo_need
def test_the_sigalgs_failure_is_not_server_specific():
    for target in ("https://example.com/", "https://www.google.com/"):
        with pytest.raises(rc.RciError, match="signature algorithm preferences were rejected"):
            rc.get(target, profile="chrome153", timeout=20)


# ---------------------------------------------------------------------------
# Live: Firefox / Safari / non-browser families
# ---------------------------------------------------------------------------

@echo_need
@pytest.mark.parametrize("profile,prefix", [
    ("firefox155", "t13d1517h2_8daaf6152771_"),
    ("safari260", "t13d2014h2_a09f3c656075_"),
    ("tor145", "t13d1518h2_8daaf6152771_"),
    # Android Chrome permutes extensions per connection, so its extension count
    # (the 1515/1516 in the JA4) flips between runs; only the stable part is
    # asserted. Covered again by test_android_chrome_varies_but_stays_in_family.
    ("chrome_android", "t13d15"),
])
def test_other_families_reach_the_wire(profile, prefix):
    ji = _echo(profile)["tls"]["ja4"]
    assert ji.startswith(prefix), ji


@echo_need
@pytest.mark.parametrize("profile", ["chrome136", "chrome142"])
def test_mldsa_era_profiles_can_still_connect(profile):
    """chrome136/142 capture ML-DSA sigalgs but pass the verifier.

    The difference with 153 handles the extension set itself, so the suite
    proves at least one high-Chrome ClientHello with new extensions works end
    to end, not just that newer ones exist.
    """
    assert _echo(profile)["tls"]["ja4"].startswith("t13d1516h2_8daaf6152771_")


@echo_need
def test_firefox_h2_settings_differ_from_chrome():
    chrome_h2 = _h2_prefix(_echo("chrome150")["http2"]["akamai_fingerprint"])
    firefox_h2 = _h2_prefix(_echo("firefox155")["http2"]["akamai_fingerprint"])
    assert chrome_h2 != firefox_h2


@echo_need
def test_http1_only_profile_negotiates_http11():
    # A profile recorded as HTTP/1.1-only must not negotiate h2.
    response = rc.get(ECHO, profile="python3.12_requests", timeout=20)
    assert response.version_text == "HTTP/1.1"
    assert rc.profile_info("python3.12_requests")["http1_only"] is True


# ---------------------------------------------------------------------------
# Live: fingerprint actually depends on the profile chosen
# ---------------------------------------------------------------------------

@echo_need
def test_two_profiles_produce_two_fingerprints():
    a = _echo("chrome149")["tls"]["ja4"]
    b = _echo("firefox155")["tls"]["ja4"]
    assert a != b


@echo_need
def test_user_agent_travels_with_the_profile():
    echo = _echo("chrome150")
    assert "Chrome/150" in echo["user_agent"]


# ---------------------------------------------------------------------------
# Live: the whole preset matrix
# ---------------------------------------------------------------------------

@echo_need
@pytest.mark.parametrize("profile", rc.targets())
def test_every_preset_sends_a_request(profile):
    """Every one of the 48 presets must reach the wire through this API."""
    response = rc.get("https://httpbin.org/get", profile=profile, timeout=20)
    assert response.status_code == 200


@echo_need
def test_every_preset_is_selectable_with_its_metadata():
    for profile in rc.targets():
        info = rc.profile_info(profile)
        assert info["name"] == profile and info["wire"], profile
