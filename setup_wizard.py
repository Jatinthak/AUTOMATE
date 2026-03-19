"""
Token Setup Wizard
Step-by-step Telegram conversation to collect all API tokens.
Validates each token before saving to encrypted vault.
"""

import re
import requests
from vault import store_tokens, load_tokens, has_required_tokens
from github import Github


# ─────────────────────────────────────────────────────
#  Token Validators
# ─────────────────────────────────────────────────────

def validate_github_token(token: str) -> tuple[bool, str]:
    try:
        g = Github(token)
        user = g.get_user()
        return True, user.login
    except Exception:
        return False, ""


def validate_groq_key(key: str) -> bool:
    try:
        r = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={
                "model": "llama-3.3-70b-versatile",
                "messages": [{"role": "user", "content": "hi"}],
                "max_tokens": 5,
            },
            timeout=10,
        )
        return r.status_code == 200
    except Exception:
        return False


def validate_gemini_key(key: str) -> bool:
    try:
        r = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={key}",
            json={"contents": [{"parts": [{"text": "hi"}]}]},
            timeout=10,
        )
        return r.status_code == 200
    except Exception:
        return False


def validate_vercel_token(token: str) -> bool:
    try:
        r = requests.get(
            "https://api.vercel.com/v2/user",
            headers={"Authorization": f"Bearer {token}"},
            timeout=10,
        )
        return r.status_code == 200
    except Exception:
        return False


def validate_render_token(token: str) -> bool:
    try:
        r = requests.get(
            "https://api.render.com/v1/services?limit=1",
            headers={"Authorization": f"Bearer {token}"},
            timeout=10,
        )
        return r.status_code == 200
    except Exception:
        return False


def validate_supabase_token(token: str) -> bool:
    try:
        r = requests.get(
            "https://api.supabase.com/v1/organizations",
            headers={"Authorization": f"Bearer {token}"},
            timeout=10,
        )
        return r.status_code == 200
    except Exception:
        return False


def validate_koyeb_token(token: str) -> bool:
    # Koyeb token validation endpoint isn't public in docs; accept non-empty token.
    return bool(token.strip())


def validate_railway_token(token: str) -> bool:
    # Railway token validation endpoint isn't public in docs; accept non-empty token.
    return bool(token.strip())


# ─────────────────────────────────────────────────────
#  Setup Wizard Steps
# ─────────────────────────────────────────────────────

WIZARD_STEPS = [
    {
        "key": "GITHUB_TOKEN",
        "label": "GitHub Token",
        "prompt": (
            "🐙 *Step 1/10 — GitHub Token*\n\n"
            "1. Go to: github.com/settings/tokens\n"
            "2. Click *Generate new token (classic)*\n"
            "3. Select scopes: `repo` ✅ and `workflow` ✅\n"
            "4. Copy and paste the token here:"
        ),
        "validator": lambda t: (validate_github_token(t)[0], ""),
        "example": "ghp_xxxxxxxxxxxxxxxxxxxx",
    },
    {
        "key": "GITHUB_USERNAME",
        "label": "GitHub Username",
        "prompt": "👤 *Step 2/10 — GitHub Username*\n\nWhat is your GitHub username?",
        "validator": lambda t: (bool(t.strip()), ""),
        "example": "yourusername",
    },
    {
        "key": "GROQ_API_KEY",
        "label": "Groq API Key (Primary AI — Free)",
        "prompt": (
            "🤖 *Step 3/10 — Groq API Key (Free AI)*\n\n"
            "1. Go to: console.groq.com\n"
            "2. Sign up free → API Keys → Create key\n"
            "3. Paste here:\n\n"
            "_Skip with /skip if you want to set up later_"
        ),
        "validator": lambda t: (validate_groq_key(t), ""),
        "example": "gsk_xxxxxxxxxxxx",
        "optional": True,
    },
    {
        "key": "GEMINI_API_KEY",
        "label": "Gemini API Key (Backup AI — Free)",
        "prompt": (
            "🤖 *Step 4/10 — Gemini API Key (Free Backup AI)*\n\n"
            "1. Go to: aistudio.google.com/apikey\n"
            "2. Click *Create API key*\n"
            "3. Paste here:\n\n"
            "_Skip with /skip_"
        ),
        "validator": lambda t: (validate_gemini_key(t), ""),
        "example": "AIzaxxxxxxxxxxxxxxxxx",
        "optional": True,
    },
    {
        "key": "VERCEL_TOKEN",
        "label": "Vercel Token (Frontend Deploy — Free)",
        "prompt": (
            "🌐 *Step 5/10 — Vercel Token*\n\n"
            "1. Go to: vercel.com/account/tokens\n"
            "2. Click *Create Token*\n"
            "3. Paste here:"
        ),
        "validator": lambda t: (validate_vercel_token(t), ""),
        "example": "xxxxxxxxxxxxxxxxxxxxxxxx",
    },
    {
        "key": "RENDER_TOKEN",
        "label": "Render Token (Backend Deploy — Free)",
        "prompt": (
            "⚙️ *Step 6/10 — Render Token*\n\n"
            "1. Go to: dashboard.render.com/u/settings\n"
            "2. Scroll to *API Keys* → New API Key\n"
            "3. Paste here:"
        ),
        "validator": lambda t: (validate_render_token(t), ""),
        "example": "rnd_xxxxxxxxxxxxxxxxxxxx",
        "optional": True,
    },
    {
        "key": "KOYEB_API_TOKEN",
        "label": "Koyeb API Token (Backend Deploy — No Card)",
        "prompt": (
            "🛰️ *Step 7/10 — Koyeb API Token (No Card)*\n\n"
            "1. Go to: app.koyeb.com/account/api\n"
            "2. Click *Create token*\n"
            "3. Paste here:\n\n"
            "_Skip with /skip_"
        ),
        "validator": lambda t: (validate_koyeb_token(t), ""),
        "example": "koyeb_xxxxxxxxxxxxxxxxxxxx",
        "optional": True,
    },
    {
        "key": "RAILWAY_TOKEN",
        "label": "Railway Project Token (Backend Deploy — No Card to Start)",
        "prompt": (
            "🚂 *Step 8/10 — Railway Project Token*\n\n"
            "1. Go to: railway.com/new\n"
            "2. Create a project → Settings → Tokens\n"
            "3. Create a *Project Token* and paste it here:\n\n"
            "_Skip with /skip_"
        ),
        "validator": lambda t: (validate_railway_token(t), ""),
        "example": "railway_xxxxxxxxxxxxxxxxxxxx",
        "optional": True,
    },
    {
        "key": "SUPABASE_ACCESS_TOKEN",
        "label": "Supabase Token (Database — Free)",
        "prompt": (
            "🗄️ *Step 9/10 — Supabase Token*\n\n"
            "1. Go to: app.supabase.com/account/tokens\n"
            "2. Click *Generate new token*\n"
            "3. Paste here:"
        ),
        "validator": lambda t: (validate_supabase_token(t), ""),
        "example": "sbp_xxxxxxxxxxxxxxxxxxxx",
    },
    {
        "key": "SUPABASE_ORG_ID",
        "label": "Supabase Org ID",
        "prompt": (
            "🧭 *Step 10/10 — Supabase Org ID*\n\n"
            "Open your Supabase dashboard and copy the organization ID\n"
            "from the URL or org settings page, then paste it here:"
        ),
        "validator": lambda t: (bool(t.strip()), ""),
        "example": "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx",
    },
]


class SetupWizard:
    """Manages token setup conversation state per user."""

    def __init__(self):
        self._state: dict[int, dict] = {}  # user_id → {step, tokens}

    def start(self, user_id: int) -> str:
        self._state[user_id] = {"step": 0, "tokens": {}}
        return WIZARD_STEPS[0]["prompt"]

    def is_active(self, user_id: int) -> bool:
        return user_id in self._state

    def current_step(self, user_id: int) -> dict:
        state = self._state.get(user_id)
        if not state:
            return {}
        idx = state["step"]
        if idx >= len(WIZARD_STEPS):
            return {}
        return WIZARD_STEPS[idx]

    def process_input(self, user_id: int, text: str) -> tuple[str, bool]:
        """
        Process user input for current step.
        Returns (next_message, is_complete).
        """
        state = self._state.get(user_id)
        if not state:
            return "Use /setup to start.", False

        idx = state["step"]
        if idx >= len(WIZARD_STEPS):
            return "Setup already complete.", True

        step = WIZARD_STEPS[idx]

        # Validate token
        try:
            valid, extra = step["validator"](text.strip())
        except Exception:
            valid = bool(text.strip())
            extra = ""

        if not valid and not step.get("optional"):
            return (
                f"❌ *Invalid {step['label']}*\n\n"
                f"Expected format: `{step['example']}`\n\n"
                f"Please try again or check the link in the previous message."
            ), False

        # Save token
        if valid:
            state["tokens"][step["key"]] = text.strip()
            if extra and step["key"] == "GITHUB_TOKEN":
                state["tokens"]["GITHUB_USERNAME"] = extra

        # Move to next step
        state["step"] += 1

        if state["step"] >= len(WIZARD_STEPS):
            # Save all to vault
            store_tokens(user_id, state["tokens"])
            del self._state[user_id]
            count = len(state["tokens"])
            return (
                f"✅ *Setup Complete!*\n\n"
                f"Saved {count} tokens securely (encrypted).\n\n"
                f"🚀 You're ready! Try:\n"
                f"`/build a simple landing page`"
            ), True

        next_step = WIZARD_STEPS[state["step"]]
        check = "✅" if valid else "⚠️ Skipped"
        return (
            f"{check} *{step['label']}* saved!\n\n"
            f"━━━━━━━━━━━━━━━━━━━━\n\n"
            f"{next_step['prompt']}"
        ), False

    def skip_step(self, user_id: int) -> str:
        """Skip optional step."""
        state = self._state.get(user_id)
        if not state:
            return "No active setup."
        idx = state["step"]
        if idx >= len(WIZARD_STEPS):
            return "Setup already done."
        step = WIZARD_STEPS[idx]
        if not step.get("optional"):
            return f"❌ `{step['label']}` is required and cannot be skipped."

        state["step"] += 1
        if state["step"] >= len(WIZARD_STEPS):
            store_tokens(user_id, state["tokens"])
            del self._state[user_id]
            return "✅ Setup complete!"

        return f"⏭️ Skipped.\n\n{WIZARD_STEPS[state['step']]['prompt']}"


# Global wizard instance
wizard = SetupWizard()
