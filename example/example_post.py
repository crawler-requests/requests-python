import requests_core as requests

resp = requests.post(
    "https://httpbin.org/post",
    profile="chrome150",
    headers={"content-type": "text/plain"},
    body="hello python wrapper",
)
print("status:", resp.status_code)
print("echoed body:", resp.json()["data"])
