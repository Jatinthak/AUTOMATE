"""
Learning Engine
Bot stores every error + fix it encounters.
Before generating any file, it checks known patterns and avoids them.
Gets smarter with every project.
"""

import json
import os
from datetime import datetime
from pathlib import Path
from collections import defaultdict
from config import config


LEARN_FILE = Path(config.DATA_DIR) / "learned_patterns.json"


class LearningEngine:
    """
    Stores error→fix pairs across all sessions.
    Injects relevant past fixes into AI prompts automatically.
    """

    def __init__(self):
        self.patterns: list[dict] = []
        self._load()

    def _load(self):
        os.makedirs(LEARN_FILE.parent, exist_ok=True)
        if LEARN_FILE.exists():
            try:
                self.patterns = json.loads(LEARN_FILE.read_text())
            except Exception:
                self.patterns = []

    def _save(self):
        LEARN_FILE.write_text(json.dumps(self.patterns, indent=2))

    def record_fix(
        self,
        file_ext: str,
        error_snippet: str,
        broken_code_snippet: str,
        fix_description: str,
        project_type: str = "",
    ):
        """Record a successful fix for future reference."""
        self.patterns.append({
            "ext":            file_ext,
            "error":          error_snippet[:300],
            "broken_snippet": broken_code_snippet[:200],
            "fix":            fix_description[:300],
            "project_type":   project_type,
            "count":          1,
            "last_seen":      datetime.now().isoformat(),
        })
        # Deduplicate by merging similar errors (same ext + similar error)
        self._deduplicate()
        self._save()

    def _deduplicate(self):
        """Merge duplicate patterns, increment count."""
        seen: dict[str, int] = {}
        merged = []
        for p in self.patterns:
            key = f"{p['ext']}::{p['error'][:80]}"
            if key in seen:
                merged[seen[key]]["count"] += 1
                merged[seen[key]]["last_seen"] = p["last_seen"]
            else:
                seen[key] = len(merged)
                merged.append(p)
        self.patterns = merged

    def get_relevant_hints(self, file_ext: str, project_type: str = "") -> str:
        """
        Get a concise hint string for the AI about known issues with this file type.
        Injected into every generate prompt.
        """
        relevant = [
            p for p in self.patterns
            if p["ext"] == file_ext and p.get("count", 1) >= 1
        ]
        if not relevant:
            return ""

        # Sort by frequency
        relevant.sort(key=lambda x: x.get("count", 0), reverse=True)
        top = relevant[:5]

        lines = [f"⚠️ Known issues to AVOID for .{file_ext} files (from past projects):"]
        for p in top:
            lines.append(
                f"  - Error: \"{p['error'][:80]}\" → Fix: {p['fix'][:100]}"
            )
        return "\n".join(lines)

    def get_stats(self) -> dict:
        by_ext: dict = defaultdict(int)
        for p in self.patterns:
            by_ext[p["ext"]] += p.get("count", 1)
        total_fixes = sum(p.get("count", 1) for p in self.patterns)
        return {
            "total_patterns": len(self.patterns),
            "total_fixes_applied": total_fixes,
            "by_extension": dict(by_ext),
        }

    def format_stats(self) -> str:
        s = self.get_stats()
        if not s["total_patterns"]:
            return "No patterns learned yet. Will improve after first project!"
        ext_lines = "\n".join(
            f"  .{ext}: {count} fixes" for ext, count in
            sorted(s["by_extension"].items(), key=lambda x: -x[1])[:8]
        )
        return (
            f"🧠 *Learning Engine Stats*\n"
            f"Patterns stored: {s['total_patterns']}\n"
            f"Total fixes applied: {s['total_fixes_applied']}\n\n"
            f"*By file type:*\n{ext_lines}"
        )


# Global singleton
learner = LearningEngine()
