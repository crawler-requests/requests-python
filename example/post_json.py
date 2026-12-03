import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import requests_core as requests  # noqa: E402

resp = requests.post("https://httpbin.org/post", profile="chrome150", json={"name": "requests-core", "n": 42})
print("status:", resp.status_code)
print("server saw:", resp.json()["json"])
