"""
Project Brain
Stores and injects full project context into every AI call.
Saved to GitHub so it persists across bot restarts.
"""

import json
import os
from dataclasses import dataclass, field, asdict
from typing import Optional
from pathlib import Path
from config import config


@dataclass
class FileRecord:
    path: str
    purpose: str
    pushed: bool = False
    tested: bool = False
    passed: bool = False
    fix_attempts: int = 0


@dataclass
class ProjectBrain:
    # Identity
    session_id: str = ""
    project_name: str = ""
    description: str = ""
    project_type: str = ""   # landing/blog/saas/ecommerce/fullstack

    # Stack decisions
    frontend_stack: str = ""
    backend_stack: str = ""
    db_type: str = ""
    auth_provider: str = "supabase"   # always supabase auth
    payment_provider: str = "stripe"  # always stripe

    # Interview answers
    expected_users: str = ""
    needs_auth: bool = False
    needs_payments: bool = False
    is_realtime: bool = False
    design_style: str = "startup"
    reference_site: str = ""

    # Contract (agreed API + DB schema)
    api_contract: dict = field(default_factory=dict)
    db_schema: dict    = field(default_factory=dict)
    env_vars: list     = field(default_factory=list)

    # Files
    all_files: list[FileRecord] = field(default_factory=list)
    total_files: int = 0
    pushed_count: int = 0

    # Deploy state
    repo_name: str          = ""
    repo_url: str           = ""
    branch: str             = "main"
    feature_branch: str     = ""
    db_url: str             = ""
    backend_url: str        = ""
    frontend_url: str       = ""
    vercel_project_id: str  = ""
    render_service_id: str  = ""
    supabase_project_id: str = ""

    # Migration tracking
    migrations: list = field(default_factory=list)

    # Working version tags
    working_tags: list = field(default_factory=list)

    # Errors + fixes log
    error_log: list = field(default_factory=list)

    def save(self, path: str = None):
        path = path or os.path.join(config.DATA_DIR, f"{self.session_id}_brain.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump(asdict(self), f, indent=2)

    @classmethod
    def load(cls, session_id: str) -> Optional["ProjectBrain"]:
        path = os.path.join(config.DATA_DIR, f"{session_id}_brain.json")
        if not os.path.exists(path):
            return None
        with open(path) as f:
            data = json.load(f)
        brain = cls(**{k: v for k, v in data.items() if k != "all_files"})
        brain.all_files = [FileRecord(**fr) for fr in data.get("all_files", [])]
        return brain

    def to_context_string(self) -> str:
        """Compact context string injected into every AI call."""
        files_summary = "\n".join(
            f"  - {f.path} ({f.purpose})" for f in self.all_files
        )
        api_summary = json.dumps(self.api_contract, indent=2) if self.api_contract else "Not defined yet"
        db_summary  = json.dumps(self.db_schema, indent=2)   if self.db_schema  else "Not defined yet"
        envs = ", ".join(self.env_vars) if self.env_vars else "None yet"

        return f"""
=== PROJECT BRAIN ===
Project: {self.project_name}
Type: {self.project_type}
Description: {self.description}
Frontend: {self.frontend_stack}
Backend: {self.backend_stack}
Database: {self.db_type}
Auth: {self.auth_provider}
Payments: {self.payment_provider if self.needs_payments else 'None'}
Realtime: {self.is_realtime}

API CONTRACT:
{api_summary}

DATABASE SCHEMA:
{db_summary}

ENV VARIABLES:
{envs}

ALL FILES ({self.total_files} total):
{files_summary}

DEPLOY URLS:
- Frontend: {self.frontend_url or 'Not deployed yet'}
- Backend:  {self.backend_url  or 'Not deployed yet'}
- Database: {self.db_url       or 'Not deployed yet'}
=== END BRAIN ===
"""

    def get_pending_files(self) -> list[FileRecord]:
        return [f for f in self.all_files if not f.pushed]

    def mark_pushed(self, path: str):
        for f in self.all_files:
            if f.path == path:
                f.pushed = True
                self.pushed_count += 1
                break
        self.save()

    def mark_tested(self, path: str, passed: bool):
        for f in self.all_files:
            if f.path == path:
                f.tested = True
                f.passed = passed
                break
        self.save()

    def all_pushed(self) -> bool:
        return all(f.pushed for f in self.all_files)

    def all_passed(self) -> bool:
        return all(f.passed for f in self.all_files if f.tested)

    def progress_bar(self) -> str:
        if not self.total_files:
            return "No files yet"
        pct = int((self.pushed_count / self.total_files) * 20)
        bar = "█" * pct + "░" * (20 - pct)
        return f"[{bar}] {self.pushed_count}/{self.total_files}"

    def log_error(self, file_path: str, error: str, fix_attempt: int):
        self.error_log.append({
            "file": file_path,
            "error": error[:500],
            "attempt": fix_attempt,
        })
        self.save()


# In-memory store: session_id → ProjectBrain
_brains: dict[str, ProjectBrain] = {}


def get_brain(session_id: str) -> Optional[ProjectBrain]:
    if session_id in _brains:
        return _brains[session_id]
    brain = ProjectBrain.load(session_id)
    if brain:
        _brains[session_id] = brain
    return brain


def save_brain(brain: ProjectBrain):
    _brains[brain.session_id] = brain
    brain.save()
