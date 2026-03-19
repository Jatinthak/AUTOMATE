import os
from dataclasses import dataclass, field
from typing import Optional

@dataclass
class Config:
    # ── Telegram ──────────────────────────────
    TELEGRAM_TOKEN: str = os.getenv("TELEGRAM_TOKEN", "")

    # ── AI Cascade (all free) ─────────────────
    GROQ_API_KEY: str        = os.getenv("GROQ_API_KEY", "")
    GEMINI_API_KEY: str      = os.getenv("GEMINI_API_KEY", "")
    MISTRAL_API_KEY: str     = os.getenv("MISTRAL_API_KEY", "")
    HUGGINGFACE_TOKEN: str   = os.getenv("HUGGINGFACE_TOKEN", "")

    # ── GitHub ────────────────────────────────
    GITHUB_TOKEN: str        = os.getenv("GITHUB_TOKEN", "")
    GITHUB_USERNAME: str     = os.getenv("GITHUB_USERNAME", "")

    # ── Deploy Platforms ──────────────────────
    VERCEL_TOKEN: str        = os.getenv("VERCEL_TOKEN", "")
    VERCEL_TEAM_ID: str      = os.getenv("VERCEL_TEAM_ID", "")
    RENDER_TOKEN: str        = os.getenv("RENDER_TOKEN", "")
    RENDER_OWNER_ID: str     = os.getenv("RENDER_OWNER_ID", "")
    RENDER_SKIP: bool        = os.getenv("RENDER_SKIP", "0") == "1"
    BACKEND_SKIP: bool       = os.getenv("BACKEND_SKIP", "0") == "1"
    KOYEB_API_TOKEN: str     = os.getenv("KOYEB_API_TOKEN", "")
    KOYEB_APP_NAME: str      = os.getenv("KOYEB_APP_NAME", "")
    KOYEB_SERVICE_NAME: str  = os.getenv("KOYEB_SERVICE_NAME", "")
    KOYEB_REGION: str        = os.getenv("KOYEB_REGION", "fra")
    KOYEB_INSTANCE_TYPE: str = os.getenv("KOYEB_INSTANCE_TYPE", "nano")

    # ── Railway (Backend Deploy — Free Trial, No Card Required) ──
    RAILWAY_TOKEN: str           = os.getenv("RAILWAY_TOKEN", "")
    RAILWAY_PROJECT_ID: str      = os.getenv("RAILWAY_PROJECT_ID", "")
    RAILWAY_ENVIRONMENT_ID: str  = os.getenv("RAILWAY_ENVIRONMENT_ID", "")
    RAILWAY_SERVICE_NAME: str    = os.getenv("RAILWAY_SERVICE_NAME", "")
    SUPABASE_ACCESS_TOKEN: str = os.getenv("SUPABASE_ACCESS_TOKEN", "")
    SUPABASE_ORG_ID: str     = os.getenv("SUPABASE_ORG_ID", "")

    # ── Bot Settings ──────────────────────────
    MAX_FIX_LOOPS: int       = 5
    BATCH_SIZE: int          = 8   # files per GitHub batch push
    DATA_DIR: str            = os.getenv("DATA_DIR", "./data")
    STATIC_FALLBACK: bool    = os.getenv("STATIC_FALLBACK", "0") == "1"
    UNSPLASH_ACCESS_KEY: str = os.getenv("UNSPLASH_ACCESS_KEY", "")

    # ── AI Models ────────────────────────────
    GROQ_MODEL: str          = "llama-3.3-70b-versatile"
    GEMINI_MODEL: str        = "gemini-2.0-flash"
    MISTRAL_MODEL: str       = "mistral-large-latest"
    HF_MODEL: str            = "Qwen/Qwen2.5-Coder-32B-Instruct"

    # ── OpenAI (ChatGPT API) ─────────────────
    OPENAI_API_KEY: str      = os.getenv("OPENAI_API_KEY", "")
    OPENAI_MODEL: str        = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
    OPENAI_BASE_URL: str     = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1/chat/completions")
    OPENAI_PREFERRED: bool   = os.getenv("OPENAI_PREFERRED", "0") == "1"

    # ── Local AI (GPT4All) ───────────────────
    GPT4ALL_URL: str         = os.getenv("GPT4ALL_URL", "")
    GPT4ALL_MODEL: str       = os.getenv("GPT4ALL_MODEL", "")
    GPT4ALL_PREFERRED: bool  = os.getenv("GPT4ALL_PREFERRED", "0") == "1"

config = Config()
