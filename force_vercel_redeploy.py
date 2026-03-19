import asyncio
from dotenv import load_dotenv

load_dotenv()

from config import config
from project_brain import get_brain, save_brain
from repo_manager import push_file
from platforms import deploy_vercel_project, get_vercel_latest_url


VERCEL_JSON = """{
  "version": 2,
  "builds": [
    { "src": "index.html", "use": "@vercel/static" }
  ],
  "routes": [
    { "handle": "filesystem" },
    { "src": "/(.*)", "dest": "/index.html" }
  ]
}
"""


async def main():
    session_id = "7921443132_03190954"
    brain = get_brain(session_id)
    if not brain:
        print("Session not found")
        return

    repo_name = brain.repo_name or "SnakeCaseName"
    repo_url = brain.repo_url or f"https://github.com/{config.GITHUB_USERNAME}/{repo_name}"

    # Ensure vercel.json exists on main
    await push_file(
        repo_name=repo_name,
        filepath="vercel.json",
        content=VERCEL_JSON,
        commit_msg="chore: add vercel static config",
        branch="main",
    )

    # Trigger Vercel deployment (framework None = static/other)
    info = await deploy_vercel_project(
        name=brain.project_name or repo_name,
        repo_url=repo_url,
        branch="main",
        env_vars={},
        framework=None,
    )

    brain.vercel_project_id = info.get("project_id", brain.vercel_project_id)
    brain.frontend_url = info.get("url", "") or await get_vercel_latest_url(brain.project_name, brain.vercel_project_id)
    save_brain(brain)

    print("Frontend URL:", brain.frontend_url)


if __name__ == "__main__":
    asyncio.run(main())
