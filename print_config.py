from dotenv import load_dotenv
load_dotenv()

from config import config

print("GITHUB_USERNAME", config.GITHUB_USERNAME)
print("GITHUB_TOKEN_LEN", len(config.GITHUB_TOKEN or ""))
