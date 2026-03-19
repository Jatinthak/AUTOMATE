from dotenv import load_dotenv
load_dotenv()

import asyncio
from repo_manager import get_file_content


async def main():
    content = await get_file_content("SnakeCaseName", ".github/workflows/ci.yml", branch="main")
    print("found", bool(content), "len", len(content or ""))


if __name__ == "__main__":
    asyncio.run(main())
