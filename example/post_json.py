import requests_core as requests

resp = requests.post("https://httpbin.org/post", profile="chrome150", json={"name": "requests-core", "n": 42})
print("status:", resp.status_code)
print("server saw:", resp.json()["json"])
