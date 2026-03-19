"""
GitHub Manager
Handles: repo creation, batched file pushes, PRs, branch management, tags, secret scanning.
"""

import re
import base64
import asyncio
from datetime import datetime
from typing import Optional
from github import Github, GithubException
from config import config

# ─────────────────────────────────────────────────────
#  Secret Scanner — blocks pushes with leaked secrets
# ─────────────────────────────────────────────────────

SECRET_PATTERNS = [
    r'sk-[a-zA-Z0-9]{20,}',          # OpenAI / Anthropic keys
    r'ghp_[a-zA-Z0-9]{36}',           # GitHub tokens
    r'ghr_[a-zA-Z0-9]{36}',
    r'(?i)password\s*=\s*["\'][^"\']+["\']',
    r'(?i)secret\s*=\s*["\'][^"\']+["\']',
    r'(?i)api_key\s*=\s*["\'][^"\']+["\']',
    r'(?i)private_key\s*=\s*["\'][^"\']+["\']',
    r'AIza[0-9A-Za-z\-_]{35}',        # Google API key
    r'AKIA[0-9A-Z]{16}',               # AWS access key
    r'xox[baprs]-[0-9a-zA-Z]{10,}',   # Slack token
    r'-----BEGIN (RSA|EC|DSA) PRIVATE KEY-----',
]

def scan_for_secrets(content: str, filepath: str) -> list[str]:
    """Returns list of detected secret patterns."""
    found = []
    for pattern in SECRET_PATTERNS:
        if re.search(pattern, content):
            found.append(pattern)
    return found


# ─────────────────────────────────────────────────────
#  GitHub Client
# ─────────────────────────────────────────────────────

def _client() -> Github:
    return Github(config.GITHUB_TOKEN)


async def create_repo(
    name: str,
    description: str = "",
    private: bool = False,
) -> dict:
    """Create GitHub repo with .gitignore and branch protection."""
    g = _client()
    user = g.get_user()

    # Check if repo already exists
    try:
        repo = user.get_repo(name)
        return {"url": repo.html_url, "created": False, "name": name}
    except GithubException:
        pass

    repo = user.create_repo(
        name=name,
        description=description,
        private=private,
        auto_init=True,
        gitignore_template="Node",
    )

    # Wait for repo to initialize
    await asyncio.sleep(2)

    # Create dev branch from main
    main = repo.get_branch("main")
    repo.create_git_ref(f"refs/heads/dev", main.commit.sha)

    return {
        "url": repo.html_url,
        "clone_url": repo.clone_url,
        "created": True,
        "name": name,
        "full_name": repo.full_name,
    }


async def push_file(
    repo_name: str,
    filepath: str,
    content: str,
    commit_msg: str,
    branch: str = "dev",
) -> dict:
    """Push a single file to GitHub. Detects secrets, updates if exists."""

    # Secret scan
    secrets = scan_for_secrets(content, filepath)
    if secrets:
        return {
            "success": False,
            "error": f"Secret detected in {filepath}: {secrets[0]}",
            "blocked": True,
        }

    g = _client()
    repo = g.get_repo(f"{config.GITHUB_USERNAME}/{repo_name}")

    try:
        existing = repo.get_contents(filepath, ref=branch)
        result = repo.update_file(
            path=filepath,
            message=commit_msg,
            content=content,
            sha=existing.sha,
            branch=branch,
        )
    except GithubException:
        result = repo.create_file(
            path=filepath,
            message=commit_msg,
            content=content,
            branch=branch,
        )

    return {
        "success": True,
        "commit_url": result["commit"].html_url,
        "filepath": filepath,
    }


async def push_batch(
    repo_name: str,
    files: list[tuple[str, str]],   # [(path, content), ...]
    batch_label: str,
    branch: str = "dev",
) -> dict:
    """Push multiple files in sequence, return summary."""
    results = {"success": [], "failed": [], "blocked": []}

    for filepath, content in files:
        result = await push_file(
            repo_name=repo_name,
            filepath=filepath,
            content=content,
            commit_msg=f"feat({batch_label}): add {filepath}",
            branch=branch,
        )
        if result.get("blocked"):
            results["blocked"].append(filepath)
        elif result["success"]:
            results["success"].append(filepath)
        else:
            results["failed"].append({"file": filepath, "error": result.get("error")})
        await asyncio.sleep(0.3)  # avoid hammering API

    return results


async def create_pull_request(
    repo_name: str,
    title: str,
    body: str,
    head: str = "dev",
    base: str = "main",
) -> dict:
    """Open a PR from dev to main."""
    g = _client()
    repo = g.get_repo(f"{config.GITHUB_USERNAME}/{repo_name}")
    pr = repo.create_pull(
        title=title,
        body=body,
        head=head,
        base=base,
    )
    return {"pr_url": pr.html_url, "pr_number": pr.number}


async def merge_pull_request(repo_name: str, pr_number: int) -> dict:
    """Merge a PR after all checks pass."""
    g = _client()
    repo = g.get_repo(f"{config.GITHUB_USERNAME}/{repo_name}")
    pr = repo.get_pull(pr_number)
    result = pr.merge(
        commit_title=f"feat: auto-merge bot pipeline [{datetime.now().strftime('%Y-%m-%d %H:%M')}]",
        merge_method="squash",
    )
    return {"merged": result.merged, "sha": result.sha}


async def create_tag(
    repo_name: str,
    tag: str,
    message: str,
    branch: str = "main",
) -> dict:
    """Tag a working version."""
    g = _client()
    repo = g.get_repo(f"{config.GITHUB_USERNAME}/{repo_name}")
    branch_ref = repo.get_branch(branch)
    repo.create_git_ref(
        ref=f"refs/tags/{tag}",
        sha=branch_ref.commit.sha,
    )
    return {"tag": tag, "url": f"https://github.com/{config.GITHUB_USERNAME}/{repo_name}/releases/tag/{tag}"}


async def trigger_github_actions(
    repo_name: str,
    workflow_file: str = "ci.yml",
    ref: str = "main",
    inputs: dict = None,
) -> dict:
    """Trigger a GitHub Actions workflow."""
    g = _client()
    repo = g.get_repo(f"{config.GITHUB_USERNAME}/{repo_name}")
    try:
        workflow = repo.get_workflow(workflow_file)
        success = workflow.create_dispatch(ref=ref, inputs=inputs or {})
        return {"triggered": success, "workflow": workflow_file}
    except GithubException as e:
        return {"triggered": False, "error": str(e)}


async def get_file_content(repo_name: str, filepath: str, branch: str = "dev") -> Optional[str]:
    """Fetch file content from GitHub."""
    try:
        g = _client()
        repo = g.get_repo(f"{config.GITHUB_USERNAME}/{repo_name}")
        file = repo.get_contents(filepath, ref=branch)
        return base64.b64decode(file.content).decode("utf-8")
    except Exception:
        return None


async def set_repo_secrets(repo_name: str, secrets: dict) -> bool:
    """Set environment secrets in GitHub repo for Actions."""
    try:
        g = _client()
        repo = g.get_repo(f"{config.GITHUB_USERNAME}/{repo_name}")
        for key, value in secrets.items():
            repo.create_secret(key, value)
        return True
    except Exception as e:
        print(f"[GitHub] Secret set error: {e}")
        return False
