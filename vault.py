"""
Security Vault
Tokens encrypted with user's Telegram ID as key.
Never stored in plain text. Never logged.
"""

import os
import json
import base64
import hashlib
from pathlib import Path
from cryptography.fernet import Fernet
from config import config


def _derive_key(user_id: int) -> bytes:
    """Derive an encryption key from user's Telegram ID."""
    raw = f"devops_bot_{user_id}_salt_8f3k2j".encode()
    digest = hashlib.sha256(raw).digest()
    return base64.urlsafe_b64encode(digest)


def _vault_path(user_id: int) -> Path:
    path = Path(config.DATA_DIR) / "vaults"
    path.mkdir(parents=True, exist_ok=True)
    return path / f"{user_id}.vault"


def store_tokens(user_id: int, tokens: dict) -> bool:
    """Encrypt and store user tokens."""
    try:
        key = _derive_key(user_id)
        fernet = Fernet(key)
        encrypted = fernet.encrypt(json.dumps(tokens).encode())
        _vault_path(user_id).write_bytes(encrypted)
        return True
    except Exception as e:
        print(f"[Vault] Store error: {e}")
        return False


def load_tokens(user_id: int) -> dict:
    """Decrypt and return user tokens."""
    path = _vault_path(user_id)
    if not path.exists():
        return {}
    try:
        key = _derive_key(user_id)
        fernet = Fernet(key)
        decrypted = fernet.decrypt(path.read_bytes())
        return json.loads(decrypted.decode())
    except Exception as e:
        print(f"[Vault] Load error: {e}")
        return {}


def delete_vault(user_id: int) -> bool:
    """Permanently delete user vault."""
    path = _vault_path(user_id)
    if path.exists():
        path.unlink()
        return True
    return False


def get_token(user_id: int, key: str) -> str:
    """Get a single token value. Falls back to env var."""
    tokens = load_tokens(user_id)
    if key in tokens:
        return tokens[key]
    # Fall back to global env
    return getattr(config, key, "") or os.getenv(key, "")


def has_required_tokens(user_id: int) -> dict:
    """Check which required tokens are set. Returns status per token."""
    tokens = load_tokens(user_id)

    required = {
        "TELEGRAM_TOKEN":          "Telegram Bot Token",
        "GITHUB_TOKEN":            "GitHub Token",
        "GITHUB_USERNAME":         "GitHub Username",
        "VERCEL_TOKEN":            "Vercel Token",
        "SUPABASE_ACCESS_TOKEN":   "Supabase Access Token",
        "SUPABASE_ORG_ID":         "Supabase Org ID",
    }
    # Render is optional if using a free alternative (Koyeb/Railway) or explicitly skipped
    if not (config.BACKEND_SKIP or config.RENDER_SKIP or config.KOYEB_API_TOKEN or config.RAILWAY_TOKEN):
        required["RENDER_TOKEN"] = "Render Token"
    ai_keys = {
        "GROQ_API_KEY":      "Groq AI",
        "GEMINI_API_KEY":    "Gemini AI",
        "MISTRAL_API_KEY":   "Mistral AI",
        "HUGGINGFACE_TOKEN": "HuggingFace",
    }

    status = {}
    for key, label in required.items():
        val = tokens.get(key) or getattr(config, key, "") or os.getenv(key, "")
        status[label] = bool(val)

    # At least one AI key needed
    has_ai = any(
        tokens.get(k) or getattr(config, k, "") or os.getenv(k, "")
        for k in ai_keys
    )
    status["AI Provider (min 1)"] = has_ai

    return status
