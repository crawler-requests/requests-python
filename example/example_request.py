import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import requests_core as requests  # noqa: E402

url = "https://tls.peet.ws/api/all"
resp = requests.get(url, profile="chrome150")
echo = resp.json()

print("http status:", resp.status_code, resp.version_text)
print("user agent:", echo["user_agent"])
print("ja4:", echo["tls"]["ja4"])
print("akamai h2:", echo["http2"]["akamai_fingerprint"])
