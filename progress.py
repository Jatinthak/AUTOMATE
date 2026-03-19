"""
Progress Tracker & Formatter
Beautiful Telegram progress messages with live updates.
"""

from datetime import datetime
from typing import Optional


class PipelineProgress:
    """Tracks pipeline progress and formats Telegram messages."""

    PHASES = [
        ("🧠", "Analyzing project"),
        ("📐", "Building contract & file plan"),
        ("📦", "Creating GitHub repo"),
        ("⚙️",  "Generating & pushing files"),
        ("🧪", "Testing & auto-fixing"),
        ("🔀", "Merging to main"),
        ("🚀", "Deploying to platforms"),
        ("🩺", "Health checks & monitoring"),
    ]

    def __init__(self, session_id: str, total_files: int = 0):
        self.session_id = session_id
        self.total_files = total_files
        self.pushed_files = 0
        self.current_phase = 0
        self.started_at = datetime.now()
        self.phase_times: list[float] = []
        self.errors: list[str] = []
        self.ai_provider = "Unknown"

    def next_phase(self):
        if self.current_phase < len(self.PHASES):
            self.phase_times.append(
                (datetime.now() - self.started_at).total_seconds()
            )
            self.current_phase += 1

    def file_pushed(self):
        self.pushed_files += 1

    def add_error(self, msg: str):
        self.errors.append(msg)

    def elapsed(self) -> str:
        secs = int((datetime.now() - self.started_at).total_seconds())
        if secs < 60:
            return f"{secs}s"
        return f"{secs//60}m {secs%60}s"

    def file_bar(self) -> str:
        if not self.total_files:
            return ""
        pct = int((self.pushed_files / self.total_files) * 20)
        bar = "█" * pct + "░" * (20 - pct)
        return f"`[{bar}]` {self.pushed_files}/{self.total_files} files"

    def phase_list(self) -> str:
        lines = []
        for i, (emoji, name) in enumerate(self.PHASES):
            if i < self.current_phase:
                lines.append(f"✅ {name}")
            elif i == self.current_phase:
                lines.append(f"{emoji} *{name}...* _(in progress)_")
            else:
                lines.append(f"⬜ {name}")
        return "\n".join(lines)

    def summary_message(
        self,
        frontend_url: str = "",
        backend_url: str = "",
        repo_url: str = "",
    ) -> str:
        error_section = ""
        if self.errors:
            error_section = f"\n⚠️ *{len(self.errors)} auto-fixed issues*\n"

        urls = ""
        if frontend_url:
            urls += f"🌐 Frontend: {frontend_url}\n"
        if backend_url:
            urls += f"⚙️ Backend: {backend_url}\n"
        if repo_url:
            urls += f"📦 GitHub: {repo_url}\n"

        return (
            f"🎉 *Pipeline Complete!*\n"
            f"⏱️ Total time: *{self.elapsed()}*\n"
            f"📁 Files: {self.pushed_files}/{self.total_files}\n"
            f"🤖 AI: {self.ai_provider}\n"
            f"💰 Cost: *₹0*\n\n"
            f"{urls}"
            f"{error_section}"
            f"\nSession: `{self.session_id}`"
        )


# ─────────────────────────────────────────────────────
#  Message Formatters
# ─────────────────────────────────────────────────────

def fmt_file_pushed(path: str, batch_num: int, total_batches: int, progress: PipelineProgress) -> str:
    return (
        f"📤 *Batch {batch_num}/{total_batches} pushed*\n"
        f"{progress.file_bar()}\n"
        f"⏱️ {progress.elapsed()}"
    )


def fmt_test_result(path: str, passed: bool, attempt: int = 0) -> str:
    if passed:
        return f"✅ `{path}` — passed"
    return f"🔧 `{path}` — fixing (attempt {attempt})"


def fmt_deploy_step(platform: str, status: str, url: str = "") -> str:
    icons = {"supabase": "🗄️", "render": "⚙️", "vercel": "🌐"}
    icon = icons.get(platform.lower(), "🚀")
    url_str = f"\n   `{url}`" if url else ""
    return f"{icon} *{platform}* — {status}{url_str}"


def fmt_health(url: str, healthy: bool, attempt: int = 1) -> str:
    status = "✅ UP" if healthy else "❌ DOWN"
    return f"{status} `{url}` (checked {attempt}x)"


def fmt_error_fixed(path: str, attempt: int, error_preview: str) -> str:
    return (
        f"🔧 *Auto-fixing* `{path}`\n"
        f"Attempt {attempt}/{5}\n"
        f"Error: `{error_preview[:80]}...`"
    )


def fmt_all_limited(wait_mins: int) -> str:
    return (
        f"⏳ *All free AI limits reached*\n"
        f"Resuming automatically in *{wait_mins} minutes*\n"
        f"No action needed — bot will continue on its own."
    )


def fmt_secret_blocked(filepath: str, pattern: str) -> str:
    return (
        f"🔒 *Secret detected & BLOCKED*\n"
        f"File: `{filepath}`\n"
        f"Pattern: `{pattern[:40]}`\n"
        f"File was NOT pushed. AI will regenerate without the secret."
    )


def fmt_setup_complete(missing: list[str]) -> str:
    if not missing:
        return "✅ *All tokens configured! Bot is ready.*"
    missing_str = "\n".join(f"  ❌ {m}" for m in missing)
    return (
        f"⚠️ *Missing tokens:*\n{missing_str}\n\n"
        f"Use /setup to see where to get each token."
    )
