"""
Staging Manager
Deploy to staging (Vercel preview) before promoting to production.
User confirms on Telegram before production deploy.
"""

import asyncio
import requests
from typing import Callable
from config import config

VERCEL_API = "https://api.vercel.com"
Notifier = Callable[[str], None]


async def deploy_staging(
    project_id: str,
    repo_name: str,
    branch: str = "dev",
) -> dict:
    """
    Deploy from dev branch to Vercel preview URL.
    Returns staging URL without touching production.
    """
    headers = {
        "Authorization": f"Bearer {config.VERCEL_TOKEN}",
        "Content-Type": "application/json",
    }

    body = {
        "name": repo_name,
        "projectId": project_id,
        "gitSource": {
            "type": "github",
            "ref": branch,
            "repoId": "",   # Filled by Vercel from project settings
        },
        "target": "preview",   # NOT production
    }

    r = requests.post(
        f"{VERCEL_API}/v13/deployments",
        headers=headers,
        json=body,
        timeout=30,
    )

    if r.status_code not in (200, 201):
        return {"success": False, "error": r.text[:200]}

    data = r.json()
    deploy_id = data.get("id", "")
    staging_url = data.get("url", "")
    if staging_url and not staging_url.startswith("http"):
        staging_url = f"https://{staging_url}"

    # Wait for staging deploy
    for _ in range(20):
        await asyncio.sleep(8)
        status_r = requests.get(
            f"{VERCEL_API}/v13/deployments/{deploy_id}",
            headers=headers,
        )
        state = status_r.json().get("readyState", "")
        if state == "READY":
            return {"success": True, "staging_url": staging_url, "deploy_id": deploy_id}
        if state == "ERROR":
            return {"success": False, "error": "Staging deploy failed"}

    return {"success": True, "staging_url": staging_url, "deploy_id": deploy_id}


async def promote_to_production(deploy_id: str) -> dict:
    """Promote a staging deployment to production."""
    headers = {
        "Authorization": f"Bearer {config.VERCEL_TOKEN}",
        "Content-Type": "application/json",
    }
    r = requests.post(
        f"{VERCEL_API}/v13/deployments/{deploy_id}/promote",
        headers=headers,
        timeout=15,
    )
    return {"success": r.status_code == 200, "deploy_id": deploy_id}


async def get_staging_screenshots(staging_url: str) -> list[str]:
    """
    Get screenshots at mobile/tablet/desktop via free screenshotting API.
    Returns list of image URLs.
    """
    # Use free screenshot API (no key needed for basic use)
    base = "https://api.screenshotmachine.com"
    sizes = [
        ("mobile",  "375x667"),
        ("tablet",  "768x1024"),
        ("desktop", "1440x900"),
    ]
    screenshots = []
    for label, size in sizes:
        url = (
            f"{base}?url={staging_url}"
            f"&dimension={size}&device=desktop&format=jpg&delay=2000"
        )
        screenshots.append({"label": label, "url": url})
    return screenshots


class StagingApprovalPending:
    """
    Holds staging state waiting for user Telegram confirmation.
    session_id → {staging_url, deploy_id, brain, approve_callback}
    """

    def __init__(self):
        self._pending: dict[str, dict] = {}

    def add(self, session_id: str, staging_url: str, deploy_id: str):
        self._pending[session_id] = {
            "staging_url": staging_url,
            "deploy_id":   deploy_id,
        }

    def get(self, session_id: str) -> dict:
        return self._pending.get(session_id, {})

    def remove(self, session_id: str):
        self._pending.pop(session_id, None)

    def has(self, session_id: str) -> bool:
        return session_id in self._pending


staging_approvals = StagingApprovalPending()
