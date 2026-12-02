import requests_core as requests

print("abi version:", requests.version())
resp = requests.get("https://httpbin.org/get", profile="chrome150")
print("status:", resp.status_code)
print("http version:", resp.http_version)
print("body:", resp.json()["headers"]["User-Agent"])
