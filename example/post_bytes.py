import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import requests_core as requests  # noqa: E402

# A binary body goes through the length-delimited ABI call, so no per-request
# headers can travel with it; any Content-Type must be set on the Session.
with requests.Session(profile="chrome150", headers={"Content-Type": "application/octet-stream"}) as session:
    resp = session.post("https://httpbin.org/post", body=b"\x00\x01\x02\xff\xfe binary")
    print("status:", resp.status_code, "echoed:", resp.json()["data"][:40])
