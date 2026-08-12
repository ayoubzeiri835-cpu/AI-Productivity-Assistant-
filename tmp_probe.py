import json
import urllib.request
import urllib.error

payload = json.dumps({"email": "dbg@example.com", "password": "secret123", "full_name": "Dbg User"}).encode()
req = urllib.request.Request(
    "http://127.0.0.1:8000/api/v1/auth/register",
    data=payload,
    headers={"Content-Type": "application/json"},
    method="POST",
)

try:
    with urllib.request.urlopen(req, timeout=10) as response:
        print(response.status)
        print(response.read().decode())
except urllib.error.HTTPError as exc:
    print("HTTP", exc.code)
    print(exc.read().decode())
