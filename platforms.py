"""
Deploy Manager
Handles ordered deployment: DB → Backend → Frontend
With ENV injection, CORS update, and health checks.
"""

import asyncio
import time
import requests
import re
from config import config


# ─────────────────────────────────────────────────────
#  Supabase — Database
# ─────────────────────────────────────────────────────

SUPABASE_API = "https://api.supabase.com/v1"


def _format_error_response(resp: requests.Response) -> str:
    """Return a compact error string from an HTTP response."""
    try:
        payload = resp.json()
    except Exception:
        payload = resp.text
    text = str(payload)
    if len(text) > 800:
        text = text[:800] + "..."
    return f"{resp.status_code}: {text}"


def _get_github_repo_id(owner: str, repo: str) -> str:
    """Fetch numeric GitHub repo id (needed for Vercel gitSource)."""
    if not config.GITHUB_TOKEN:
        return ""
    headers = {
        "Authorization": f"Bearer {config.GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
    }
    r = requests.get(f"https://api.github.com/repos/{owner}/{repo}", headers=headers, timeout=15)
    if r.status_code >= 400:
        return ""
    return str(r.json().get("id", ""))


def _update_vercel_project(project_id: str, framework: str | None) -> None:
    """Update Vercel project settings (framework/rootDirectory)."""
    if not project_id or not config.VERCEL_TOKEN:
        return
    headers = {
        "Authorization": f"Bearer {config.VERCEL_TOKEN}",
        "Content-Type": "application/json",
    }
    team_qs = f"?teamId={config.VERCEL_TEAM_ID}" if config.VERCEL_TEAM_ID else ""
    body = {
        "framework": framework,  # null means no framework
        "rootDirectory": None,
        "buildCommand": None,
        "outputDirectory": None,
    }
    try:
        requests.patch(
            f"{VERCEL_API}/v9/projects/{project_id}{team_qs}",
            headers=headers,
            json=body,
            timeout=15,
        )
    except Exception:
        pass


async def create_supabase_project(
    name: str,
    db_password: str,
    region: str = "ap-south-1",  # India region
) -> dict:
    """Create a Supabase project and return connection details."""
    headers = {
        "Authorization": f"Bearer {config.SUPABASE_ACCESS_TOKEN}",
        "Content-Type": "application/json",
    }
    body = {
        "name": name,
        "organization_id": config.SUPABASE_ORG_ID,
        "plan": "free",
        "region": region,
        "db_pass": db_password,
    }
    r = requests.post(f"{SUPABASE_API}/projects", headers=headers, json=body, timeout=30)
    r.raise_for_status()
    data = r.json()

    # Wait for project to be ready
    project_id = data["id"]
    print(f"[Supabase] Project {project_id} creating...")
    for _ in range(30):
        await asyncio.sleep(10)
        status_r = requests.get(f"{SUPABASE_API}/projects/{project_id}", headers=headers)
        if status_r.json().get("status") == "ACTIVE_HEALTHY":
            break

    db_url = (
        f"postgresql://postgres:{db_password}@"
        f"db.{project_id}.supabase.co:5432/postgres"
    )
    return {
        "project_id": project_id,
        "db_url": db_url,
        "anon_key": data.get("anon_key", ""),
        "service_role_key": data.get("service_role_key", ""),
        "project_url": f"https://{project_id}.supabase.co",
    }


async def run_supabase_migration(project_id: str, sql: str) -> dict:
    """Run a SQL migration on Supabase."""
    headers = {
        "Authorization": f"Bearer {config.SUPABASE_ACCESS_TOKEN}",
        "Content-Type": "application/json",
    }
    body = {"query": sql}
    r = requests.post(
        f"{SUPABASE_API}/projects/{project_id}/database/query",
        headers=headers,
        json=body,
        timeout=30,
    )
    return {"success": r.status_code == 200, "response": r.json()}


# ─────────────────────────────────────────────────────
#  Render — Backend
# ─────────────────────────────────────────────────────

RENDER_API = "https://api.render.com/v1"


async def deploy_render_service(
    name: str,
    repo_url: str,
    branch: str,
    build_command: str,
    start_command: str,
    env_vars: dict,
    runtime: str = "node",
) -> dict:
    """Create and deploy a web service on Render."""
    if not config.RENDER_OWNER_ID:
        raise RuntimeError("RENDER_OWNER_ID is required to create a Render service")

    headers = {
        "Authorization": f"Bearer {config.RENDER_TOKEN}",
        "Content-Type": "application/json",
    }

    env_list = [{"key": k, "value": v} for k, v in env_vars.items()]

    service_details = {
        "runtime": runtime,
        "region": "oregon",
        "envSpecificDetails": {
            "buildCommand": build_command,
            "startCommand": start_command,
        },
    }

    body = {
        "type": "web_service",
        "name": name,
        "ownerId": config.RENDER_OWNER_ID,
        "repo": repo_url,
        "branch": branch,
        "envVars": env_list,
        "serviceDetails": service_details,
    }

    r = requests.post(f"{RENDER_API}/services", headers=headers, json=body, timeout=30)
    if r.status_code >= 400:
        raise RuntimeError(f"Render API error {_format_error_response(r)}")
    data = r.json()
    service_id = data["service"]["id"]
    service_url = f"https://{name}.onrender.com"

    # Wait for deploy
    print(f"[Render] Deploying {service_id}...")
    for _ in range(40):
        await asyncio.sleep(15)
        deploys_r = requests.get(
            f"{RENDER_API}/services/{service_id}/deploys?limit=1",
            headers=headers,
        )
        deploys = deploys_r.json()
        if deploys and deploys[0].get("status") == "live":
            break
        if deploys and deploys[0].get("status") == "build_failed":
            return {"success": False, "error": "Build failed on Render"}

    return {"success": True, "service_id": service_id, "url": service_url}


async def update_render_env_vars(service_id: str, env_vars: dict) -> bool:
    """Update environment variables on an existing Render service."""
    headers = {
        "Authorization": f"Bearer {config.RENDER_TOKEN}",
        "Content-Type": "application/json",
    }
    env_list = [{"key": k, "value": v} for k, v in env_vars.items()]
    r = requests.put(
        f"{RENDER_API}/services/{service_id}/env-vars",
        headers=headers,
        json=env_list,
        timeout=30,
    )
    return r.status_code == 200


async def trigger_render_redeploy(service_id: str) -> bool:
    """Trigger a redeploy of a Render service."""
    headers = {"Authorization": f"Bearer {config.RENDER_TOKEN}"}
    r = requests.post(
        f"{RENDER_API}/services/{service_id}/deploys",
        headers=headers,
        timeout=30,
    )
    return r.status_code in (200, 201)


# ─────────────────────────────────────────────────────
#  Vercel — Frontend
# ─────────────────────────────────────────────────────

VERCEL_API = "https://api.vercel.com"


async def deploy_vercel_project(
    name: str,
    repo_url: str,
    branch: str,
    env_vars: dict,
    framework: str = None,
) -> dict:
    """Create and deploy a Vercel project from GitHub repo."""
    headers = {
        "Authorization": f"Bearer {config.VERCEL_TOKEN}",
        "Content-Type": "application/json",
    }
    safe_name = re.sub(r'[^a-z0-9-]+', '-', name.lower()).strip("-") or "project"

    team_qs = f"?teamId={config.VERCEL_TEAM_ID}" if config.VERCEL_TEAM_ID else ""

    # Extract github org/repo from URL
    parts = repo_url.replace("https://github.com/", "").strip("/").split("/")
    github_org, github_repo = parts[0], parts[1]

    env_list = [
        {"key": k, "value": v, "type": "encrypted", "target": ["production", "preview"]}
        for k, v in env_vars.items()
    ]

    body = {
        "name": safe_name,
        "gitRepository": {
            "type": "github",
            "repo": f"{github_org}/{github_repo}",
            "productionBranch": branch,
        },
    }
    if env_list:
        body["environmentVariables"] = env_list
    if framework:
        body["framework"] = framework

    r = requests.post(f"{VERCEL_API}/v9/projects{team_qs}", headers=headers, json=body, timeout=30)
    project_existed = False
    if r.status_code == 409:
        # Project already exists, fetch it by name
        project_existed = True
        get_r = requests.get(f"{VERCEL_API}/v9/projects/{safe_name}{team_qs}", headers=headers, timeout=30)
        if get_r.status_code >= 400:
            raise RuntimeError(f"Vercel project fetch error {_format_error_response(get_r)}")
        data = get_r.json()
    else:
        if r.status_code >= 400:
            raise RuntimeError(f"Vercel project error {_format_error_response(r)}")
        data = r.json()
    project_id = data["id"]

    # If project existed and we don't want a specific framework, reset to "no framework"
    if project_existed and not framework:
        _update_vercel_project(project_id, None)

    # Trigger deployment
    repo_id = data.get("link", {}).get("repoId", "") or _get_github_repo_id(github_org, github_repo)
    project_ref = project_id or safe_name

    deploy_body = {
        "name": safe_name,
        "project": project_ref,
        "gitSource": {
            "type": "github",
            "ref": branch,
            "repoId": repo_id,
        },
    }
    deploy_r = requests.post(
        f"{VERCEL_API}/v13/deployments{team_qs}",
        headers=headers,
        json=deploy_body,
        timeout=30,
    )
    if deploy_r.status_code >= 400:
        raise RuntimeError(f"Vercel deploy error {_format_error_response(deploy_r)}")

    # Wait for deployment
    deploy_id = deploy_r.json().get("id", "")
    frontend_url = f"https://{safe_name}.vercel.app"

    for _ in range(20):
        await asyncio.sleep(10)
        status_r = requests.get(
            f"{VERCEL_API}/v13/deployments/{deploy_id}",
            headers=headers,
        )
        state = status_r.json().get("readyState", "")
        if state == "READY":
            break
        if state == "ERROR":
            return {"success": False, "error": "Vercel deployment failed"}

    return {"success": True, "project_id": project_id, "url": frontend_url}


async def update_vercel_env_vars(project_id: str, env_vars: dict) -> bool:
    """Update env vars in Vercel project."""
    headers = {
        "Authorization": f"Bearer {config.VERCEL_TOKEN}",
        "Content-Type": "application/json",
    }
    for key, value in env_vars.items():
        body = {
            "key": key,
            "value": value,
            "type": "encrypted",
            "target": ["production", "preview"],
        }
        requests.post(
            f"{VERCEL_API}/v9/projects/{project_id}/env",
            headers=headers,
            json=body,
            timeout=15,
        )
    return True


async def rollback_vercel(project_id: str) -> bool:
    """Rollback Vercel to previous deployment."""
    headers = {"Authorization": f"Bearer {config.VERCEL_TOKEN}"}
    r = requests.get(
        f"{VERCEL_API}/v6/deployments?projectId={project_id}&limit=2",
        headers=headers,
    )
    deployments = r.json().get("deployments", [])
    if len(deployments) < 2:
        return False
    prev_id = deployments[1]["uid"]
    rollback_r = requests.post(
        f"{VERCEL_API}/v13/deployments/{prev_id}/promote",
        headers=headers,
    )
    return rollback_r.status_code == 200


async def get_vercel_latest_url(name: str, project_id: str = "") -> str:
    """Fetch latest Vercel deployment URL, fallback to default domain."""
    safe_name = re.sub(r"[^a-z0-9-]+", "-", name.lower()).strip("-") or "project"
    if not config.VERCEL_TOKEN:
        return f"https://{safe_name}.vercel.app"
    headers = {"Authorization": f"Bearer {config.VERCEL_TOKEN}"}
    team_qs = f"?teamId={config.VERCEL_TEAM_ID}" if config.VERCEL_TEAM_ID else ""
    team_join = f"&teamId={config.VERCEL_TEAM_ID}" if config.VERCEL_TEAM_ID else ""

    pid = project_id
    if not pid:
        try:
            pr = requests.get(f"{VERCEL_API}/v9/projects/{safe_name}{team_qs}", headers=headers, timeout=15)
            if pr.status_code < 400:
                pid = pr.json().get("id", "")
        except Exception:
            pid = ""

    if pid:
        try:
            dr = requests.get(
                f"{VERCEL_API}/v6/deployments?projectId={pid}&limit=1{team_join}",
                headers=headers,
                timeout=15,
            )
            if dr.status_code < 400:
                deployments = dr.json().get("deployments", [])
                if deployments:
                    url = deployments[0].get("url", "")
                    if url:
                        return url if url.startswith("http") else f"https://{url}"
        except Exception:
            pass

    return f"https://{safe_name}.vercel.app"


# ─────────────────────────────────────────────────────
#  Health Check
# ─────────────────────────────────────────────────────

async def health_check(url: str, retries: int = 5, delay: int = 15) -> dict:
    """Ping a URL and confirm it returns 200."""
    for attempt in range(retries):
        try:
            r = requests.get(url, timeout=15)
            if r.status_code == 200:
                return {"healthy": True, "url": url, "attempt": attempt + 1}
        except Exception as e:
            print(f"[Health] {url} attempt {attempt+1} failed: {e}")
        await asyncio.sleep(delay)
    return {"healthy": False, "url": url}


async def setup_uptime_monitor(url: str, friendly_name: str) -> dict:
    """Register URL with UptimeRobot for free monitoring."""
    # UptimeRobot free API
    r = requests.post(
        "https://api.uptimerobot.com/v2/newMonitor",
        data={
            "api_key": "",   # User provides UptimeRobot key in setup
            "format": "json",
            "type": 1,       # HTTP monitor
            "url": url,
            "friendly_name": friendly_name,
            "interval": 300,  # 5 minutes
        },
        timeout=15,
    )
    return r.json()
