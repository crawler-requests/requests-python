import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import requests_core as requests  # noqa: E402

print("abi version:", requests.version())
resp = requests.get("https://httpbin.org/get", profile="chrome150")
print("status:", resp.status_code)
print("http version:", resp.version_text)
print("body:", resp.json()["headers"]["User-Agent"])
