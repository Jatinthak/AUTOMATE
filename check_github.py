import os
import requests
from dotenv import load_dotenv

load_dotenv()

token = os.getenv("GITHUB_TOKEN", "")
owner = os.getenv("GITHUB_USERNAME", "")
repo = "SnakeCaseName"

headers = {"Authorization": f"Bearer {token}"} if token else {}

url = f"https://api.github.com/repos/{owner}/{repo}/contents"
resp = requests.get(url, headers=headers, timeout=15)
print("status", resp.status_code)
try:
    data = resp.json()
    if isinstance(data, list):
        print("files:", [item.get("name") for item in data])
    else:
        print(data)
except Exception as e:
    print("error", e)
