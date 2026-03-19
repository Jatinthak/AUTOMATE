#!/usr/bin/env python3
"""
DevOps Telegram Bot — Entry Point
Loads .env, runs startup checks, then starts the bot.
"""

import os
import sys

# Load .env file if present
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from config import config


def startup_check():
    """Verify minimum required config before starting."""
    errors = []

    if not config.TELEGRAM_TOKEN:
        errors.append("❌ TELEGRAM_TOKEN is not set")

    if not config.GITHUB_TOKEN:
        errors.append("❌ GITHUB_TOKEN is not set")

    if not config.GITHUB_USERNAME:
        errors.append("❌ GITHUB_USERNAME is not set")

    # At least one AI key needed
    has_ai = any([
        config.GROQ_API_KEY,
        config.GEMINI_API_KEY,
        config.MISTRAL_API_KEY,
        config.HUGGINGFACE_TOKEN,
        config.OPENAI_API_KEY,
        config.GPT4ALL_URL,  # local provider
    ])
    if not has_ai:
        errors.append("❌ At least one AI key is required (GROQ, GEMINI, MISTRAL, or HUGGINGFACE)")

    if errors:
        print("\n🚫 Startup failed — missing required config:\n")
        for e in errors:
            print(f"  {e}")
        print(
            "\n📖 Run the bot and use /setup inside Telegram to configure tokens interactively."
            "\n   Or copy .env.example to .env and fill in the values.\n"
        )
        # Don't hard exit — allow bot to run so user can do /setup via Telegram
        if not config.TELEGRAM_TOKEN:
            sys.exit(1)   # Can't run at all without this one

    os.makedirs(config.DATA_DIR, exist_ok=True)

    print("╔══════════════════════════════════════════╗")
    print("║     🤖  DevOps Telegram Bot  v1.0        ║")
    print("╠══════════════════════════════════════════╣")
    print(f"║  GitHub:   {'✅' if config.GITHUB_TOKEN   else '❌ missing'}                           ║")
    print(f"║  Vercel:   {'✅' if config.VERCEL_TOKEN   else '❌ missing'}                           ║")
    print(f"║  Render:   {'✅' if config.RENDER_TOKEN   else '❌ missing'}                           ║")
    print(f"║  Koyeb:    {'✅' if config.KOYEB_API_TOKEN else '❌ missing'}                           ║")
    print(f"║  Railway:  {'✅' if config.RAILWAY_TOKEN else '❌ missing'}                           ║")
    print(f"║  Backend:  {'⏭️ skipped' if config.BACKEND_SKIP else '✅ enabled'}                           ║")
    print(f"║  Supabase: {'✅' if config.SUPABASE_ACCESS_TOKEN else '❌ missing'}                           ║")
    print(f"║  Groq:     {'✅' if config.GROQ_API_KEY   else '❌ missing'}                           ║")
    print(f"║  Gemini:   {'✅' if config.GEMINI_API_KEY else '❌ missing'}                           ║")
    print(f"║  Mistral:  {'✅' if config.MISTRAL_API_KEY else '❌ missing'}                           ║")
    print(f"║  OpenAI:   {'✅' if config.OPENAI_API_KEY else '❌ missing'}                           ║")
    print(f"║  GPT4All:  {'✅' if config.GPT4ALL_URL else '❌ missing'}                           ║")
    print("╚══════════════════════════════════════════╝\n")
    print("Bot starting... Send /start in Telegram\n")


if __name__ == "__main__":
    startup_check()
    from bot import main
    main()
