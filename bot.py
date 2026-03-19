"""
DevOps Telegram Bot — Main Entry Point
One message → full automated pipeline
"""

import asyncio
import os
import json
from datetime import datetime
from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup, BotCommand
)
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, ContextTypes, filters,
    ConversationHandler,
)
from telegram.constants import ParseMode

from config import config
from orchestrator import run_full_pipeline, resume_pipeline
from cascade import tracker as ai_tracker
from project_brain import get_brain, save_brain, ProjectBrain
from repo_manager import (
    create_repo, trigger_github_actions, get_file_content
)
from platforms import health_check, get_vercel_latest_url
from vault import has_required_tokens, load_tokens, delete_vault
from setup_wizard import wizard
from monitoring import get_pagespeed_score, format_pagespeed_report

# ── Conversation states ───────────────────────────────
AWAITING_PROMPT = 1

# ─────────────────────────────────────────────────────
#  Helpers
# ─────────────────────────────────────────────────────

def _session(user_id: int) -> str:
    return f"usr{user_id}"


def _get_recent_sessions(limit: int = 5) -> list[dict]:
    """Return recent sessions from data dir, newest first."""
    try:
        data_dir = config.DATA_DIR
        if not os.path.isdir(data_dir):
            return []
        files = [
            os.path.join(data_dir, f)
            for f in os.listdir(data_dir)
            if f.endswith("_brain.json")
        ]
        files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        sessions = []
        for path in files[:limit]:
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                sessions.append({
                    "session_id": data.get("session_id") or os.path.basename(path).replace("_brain.json", ""),
                    "project_name": data.get("project_name", "unknown"),
                    "pushed": data.get("pushed_count", 0),
                    "total": data.get("total_files", 0),
                })
            except Exception:
                sessions.append({
                    "session_id": os.path.basename(path).replace("_brain.json", ""),
                    "project_name": "unknown",
                    "pushed": 0,
                    "total": 0,
                })
        return sessions
    except Exception:
        return []


async def _notify_factory(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Creates a notify function bound to this chat."""
    chat_id = update.effective_chat.id
    async def notify(msg: str):
        try:
            await context.bot.send_message(
                chat_id=chat_id,
                text=msg,
                parse_mode=ParseMode.MARKDOWN,
                disable_web_page_preview=True,
            )
        except Exception as e:
            # Suppress noisy markdown parse errors, fallback to plain text.
            if "Can't parse entities" in str(e):
                try:
                    await context.bot.send_message(chat_id=chat_id, text=msg)
                except Exception:
                    pass
                return
            print(f"[Notify] error: {e}")
            try:
                await context.bot.send_message(chat_id=chat_id, text=msg)
            except Exception:
                pass
    return notify


# ─────────────────────────────────────────────────────
#  /start
# ─────────────────────────────────────────────────────

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [
        [
            InlineKeyboardButton("🚀 Build Full Project",   callback_data="action_build"),
            InlineKeyboardButton("⚡ Quick Deploy",          callback_data="action_quick"),
        ],
        [
            InlineKeyboardButton("📊 Pipeline Status",       callback_data="action_status"),
            InlineKeyboardButton("🔄 Redeploy Last",         callback_data="action_redeploy"),
        ],
        [
            InlineKeyboardButton("🔧 Setup Tokens",          callback_data="action_setup"),
            InlineKeyboardButton("❓ Help",                   callback_data="action_help"),
        ],
    ]
    await update.message.reply_text(
        "👋 *DevOps Bot — Zero Touch Pipeline*\n\n"
        "Give me a project idea → I'll build, test & deploy everything automatically.\n\n"
        "*What I do:*\n"
        "🤖 Generate all code (AI-powered)\n"
        "📦 Create GitHub repo + push all files\n"
        "🧪 Test every file + auto-fix errors\n"
        "🚀 Deploy: Frontend→Vercel | Backend→Render | DB→Supabase\n"
        "🩺 Health check + auto-rollback if needed\n"
        "📡 Set up monitoring (UptimeRobot)\n\n"
        "💰 *Cost: ₹0 forever (all free tier)*\n\n"
        "Just tap *Build Full Project* or type your idea! 👇",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


# ─────────────────────────────────────────────────────
#  /build — Main pipeline trigger
# ─────────────────────────────────────────────────────

async def build_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    prompt = " ".join(context.args) if context.args else ""
    if not prompt:
        await update.message.reply_text(
            "💬 *What do you want to build?*\n\n"
            "Examples:\n"
            "• `build me a food delivery app`\n"
            "• `create a portfolio website`\n"
            "• `make a SaaS dashboard with auth`\n"
            "• `build an e-commerce store with payments`\n\n"
            "Type your idea:",
            parse_mode=ParseMode.MARKDOWN,
        )
        context.user_data["awaiting_build"] = True
        return

    await _start_pipeline(update, context, prompt)


async def _start_pipeline(update: Update, context: ContextTypes.DEFAULT_TYPE, prompt: str):
    notify = await _notify_factory(update, context)
    user_id = update.effective_user.id
    session_id = f"{user_id}_{datetime.now().strftime('%m%d%H%M')}"

    # Ask a few quick clarifying questions via inline buttons
    keyboard = [
        [
            InlineKeyboardButton("🌐 Web App",    callback_data=f"pt_fullstack_{session_id}"),
            InlineKeyboardButton("📄 Landing Page", callback_data=f"pt_landing_{session_id}"),
        ],
        [
            InlineKeyboardButton("⚡ API Only",   callback_data=f"pt_api_{session_id}"),
            InlineKeyboardButton("📝 Blog/CMS",   callback_data=f"pt_blog_{session_id}"),
        ],
    ]
    context.user_data[f"prompt_{session_id}"] = prompt
    await update.effective_message.reply_text(
        f"📋 Got it! *\"{prompt[:60]}...\"*\n\nProject type?",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


# ─────────────────────────────────────────────────────
#  Callback Handlers
# ─────────────────────────────────────────────────────

async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data

    notify = await _notify_factory(update, context)

    if data == "confirm_delete":
        user_id = query.from_user.id
        delete_vault(user_id)
        await query.edit_message_text("✅ Vault deleted. Use /setup to configure again.")
        return

    if data == "cancel_delete":
        await query.edit_message_text("❌ Cancelled. Your data is safe.")
        return

    if data == "wizard_start":
        user_id = query.from_user.id
        first_msg = wizard.start(user_id)
        await query.edit_message_text(first_msg, parse_mode=ParseMode.MARKDOWN)
        return

    if data == "show_env":
        await query.edit_message_text(
            "📋 *Environment Template*\n\n"
            "Copy `.env.example` from the project folder and fill in your tokens.\n\n"
            "```\n"
            "TELEGRAM_TOKEN=        # @BotFather\n"
            "GROQ_API_KEY=          # console.groq.com\n"
            "GEMINI_API_KEY=        # aistudio.google.com\n"
            "GITHUB_TOKEN=          # github.com/settings/tokens\n"
            "GITHUB_USERNAME=       # your username\n"
            "VERCEL_TOKEN=          # vercel.com/account/tokens\n"
            "RENDER_TOKEN=          # dashboard.render.com\n"
            "SUPABASE_ACCESS_TOKEN= # app.supabase.com/account/tokens\n"
            "SUPABASE_ORG_ID=       # from supabase URL\n"
            "```\n\n"
            "Or use /setup for step-by-step wizard ✨",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    # ── Main menu actions ─────────────────────────────
    if data == "action_build":
        await query.edit_message_text(
            "💬 Type your project idea:\n\n"
            "Example: `build a food delivery app with auth and payments`",
            parse_mode=ParseMode.MARKDOWN,
        )
        context.user_data["awaiting_build"] = True
        return

    if data == "action_status":
        await _show_status(update, context)
        return

    if data == "action_redeploy":
        await _redeploy_last(update, context, notify)
        return

    if data == "action_setup":
        await _show_setup_guide(update, context)
        return

    if data == "action_help":
        await _show_help(update, context)
        return

    if data == "action_quick":
        await query.edit_message_text(
            "⚡ *Quick Deploy*\n\nSend me a prompt and I'll deploy ASAP:\n"
            "`/build your idea here`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    # ── Project type selection ────────────────────────
    if data.startswith("pt_"):
        parts = data.split("_", 2)
        pt = parts[1]
        session_id = parts[2] if len(parts) > 2 else ""
        prompt = context.user_data.get(f"prompt_{session_id}", "")

        type_map = {
            "fullstack": "fullstack",
            "landing": "landing",
            "api": "api",
            "blog": "blog",
        }
        project_type = type_map.get(pt, "fullstack")

        # Track last session so /redeploy, /rollback, /pagespeed work
        context.user_data["last_session"] = session_id

        await query.edit_message_text(
            f"✅ *{pt.title()} project selected!*\n\n🚀 Starting full pipeline...",
            parse_mode=ParseMode.MARKDOWN,
        )

        asyncio.create_task(
            run_full_pipeline(
                user_prompt=prompt,
                notify=notify,
                session_id=session_id,
                extra_answers={"project_type": project_type},
            )
        )
        return

    # ── Confirm fixes ─────────────────────────────────
    if data.startswith("fix_"):
        session_id = data.replace("fix_", "")
        await query.edit_message_text("🔧 Resuming auto-fix loop...")
        return


# ─────────────────────────────────────────────────────
#  Message Handler — catches free text
# ─────────────────────────────────────────────────────

async def message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    user_id = update.effective_user.id

    # Setup wizard is active
    if wizard.is_active(user_id):
        response, complete = wizard.process_input(user_id, text)
        await update.message.reply_text(response, parse_mode=ParseMode.MARKDOWN)
        return

    # If bot was waiting for a build prompt
    if context.user_data.get("awaiting_build"):
        context.user_data["awaiting_build"] = False
        await _start_pipeline(update, context, text)
        return

    # Otherwise treat as build prompt directly
    keywords = ["build", "create", "make", "develop", "app", "website", "project", "system"]
    if any(k in text.lower() for k in keywords):
        await _start_pipeline(update, context, text)
    else:
        await update.message.reply_text(
            "💬 Tell me what to build!\n\nExample: `build a food delivery app`",
            parse_mode=ParseMode.MARKDOWN,
        )


# ─────────────────────────────────────────────────────
#  /status
# ─────────────────────────────────────────────────────

async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _show_status(update, context)


async def _show_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message

    # Check AI providers
    ai_status = []
    providers = ["groq", "gemini", "mistral", "huggingface"]
    for p in providers:
        avail = ai_tracker.is_available(p)
        ai_status.append(f"{'✅' if avail else '⏳'} {p.title()}")

    # Check tokens
    token_status = [
        f"{'✅' if config.GITHUB_TOKEN    else '❌'} GitHub",
        f"{'✅' if config.VERCEL_TOKEN    else '❌'} Vercel",
        f"{'✅' if config.RENDER_TOKEN    else '❌'} Render",
        f"{'✅' if config.SUPABASE_ACCESS_TOKEN else '❌'} Supabase",
        f"{'✅' if config.GROQ_API_KEY    else '❌'} Groq AI",
        f"{'✅' if config.GEMINI_API_KEY  else '❌'} Gemini AI",
    ]

    await msg.reply_text(
        "📊 *System Status*\n\n"
        "*AI Providers:*\n" + "\n".join(ai_status) + "\n\n"
        "*Platform Tokens:*\n" + "\n".join(token_status) + "\n\n"
        f"🕐 {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        parse_mode=ParseMode.MARKDOWN,
    )


# ─────────────────────────────────────────────────────
#  /redeploy
# ─────────────────────────────────────────────────────

async def redeploy_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    notify = await _notify_factory(update, context)
    await _redeploy_last(update, context, notify)


async def _redeploy_last(update: Update, context, notify):
    session_id = context.user_data.get("last_session")
    if not session_id:
        await update.effective_message.reply_text("No previous session found. Use /build first.")
        return
    brain = get_brain(session_id)
    if not brain:
        await update.effective_message.reply_text("Session data not found.")
        return
    await notify(f"🔄 Redeploying `{brain.project_name}`...")
    if brain.repo_name:
        result = await trigger_github_actions(brain.repo_name, "ci.yml", "main")
        await notify(f"✅ GitHub Actions triggered: {result}")


# ─────────────────────────────────────────────────────
#  /rollback
# ─────────────────────────────────────────────────────

async def rollback_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    from platforms import rollback_vercel
    session_id = context.user_data.get("last_session")
    brain = get_brain(session_id) if session_id else None
    if brain and brain.vercel_project_id:
        success = await rollback_vercel(brain.vercel_project_id)
        await update.message.reply_text(
            f"{'✅ Rollback successful!' if success else '❌ Rollback failed.'}"
        )
    else:
        await update.message.reply_text("No deployable session found.")


# ─────────────────────────────────────────────────────
#  /setup — Show token setup guide
# ─────────────────────────────────────────────────────

async def setup_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _show_setup_guide(update, context)


async def _show_setup_guide(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    keyboard = [[
        InlineKeyboardButton("🧙 Start Interactive Setup", callback_data="wizard_start"),
        InlineKeyboardButton("📋 Show .env Template",       callback_data="show_env"),
    ]]
    # Check current token status
    token_status = has_required_tokens(user_id)
    status_lines = "\n".join(
        f"{'✅' if ok else '❌'} {label}"
        for label, ok in token_status.items()
    )
    await update.effective_message.reply_text(
        f"🔧 *Setup — Current Status*\n\n{status_lines}\n\n"
        "Choose how to configure:",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


# ─────────────────────────────────────────────────────
#  /help
# ─────────────────────────────────────────────────────

async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _show_help(update, context)


async def _show_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "📖 *All Commands*\n\n"
        "*🚀 Build*\n"
        "/build `<idea>` — Full automated pipeline\n"
        "/complexity `<idea>` — Analyse before building\n\n"
        "*📊 Monitor*\n"
        "/status — Check all service connections\n"
        "/pagespeed `<url>` — Run Lighthouse score\n"
        "/learn — See what bot learned from past projects\n\n"
        "*🔄 Deploy*\n"
        "/redeploy — Redeploy last project\n"
        "/rollback — Rollback frontend to previous version\n"
        "/link — Show live frontend URL\n"
        "/resume — Resume last pipeline session\n"
        "/sessions — List recent sessions\n\n"
        "*🔧 Setup*\n"
        "/setup — Interactive token setup wizard\n"
        "/skip — Skip optional wizard step\n"
        "/deletedata — Delete your encrypted vault\n\n"
        "*Pipeline Phases:*\n"
        "1️⃣ Complexity detection + stack selection\n"
        "2️⃣ AI interview + contract + file plan\n"
        "3️⃣ GitHub repo creation\n"
        "4️⃣ Batch generate + push (secret scan every file)\n"
        "5️⃣ Deep tests + auto-fix loop + learning engine\n"
        "6️⃣ PR → merge → git tag\n"
        "7️⃣ DB→Supabase | Backend→Render | Frontend→Vercel\n"
        "8️⃣ CORS update + ENV injection + health check\n"
        "9️⃣ Auto-rollback if unhealthy + PageSpeed\n"
        "🔟 Live links + performance report in Telegram\n\n"
        "💰 *Total cost: ₹0 forever*",
        parse_mode=ParseMode.MARKDOWN,
    )


# ─────────────────────────────────────────────────────
#  Error Handler
# ─────────────────────────────────────────────────────

async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    print(f"[Bot Error] {context.error}")
    if isinstance(update, Update) and update.effective_message:
        await update.effective_message.reply_text(
            f"⚠️ An error occurred: `{str(context.error)[:200]}`\n\nTry again or use /status",
            parse_mode=ParseMode.MARKDOWN,
        )


async def learn_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show what the bot has learned from past projects."""
    from learner import learner
    await update.message.reply_text(learner.format_stats(), parse_mode=ParseMode.MARKDOWN)


async def complexity_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Analyse a project idea without starting the pipeline."""
    from complexity import detect_complexity
    prompt = " ".join(context.args)
    if not prompt:
        await update.message.reply_text(
            "Usage: `/complexity <project idea>`\n"
            "Example: `/complexity food delivery app with payments and real-time tracking`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return
    result = detect_complexity(prompt)
    await update.message.reply_text(result.to_telegram_msg(), parse_mode=ParseMode.MARKDOWN)


async def skip_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Skip optional setup step."""
    user_id = update.effective_user.id
    if wizard.is_active(user_id):
        msg = wizard.skip_step(user_id)
        await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)
    else:
        await update.message.reply_text("No active setup. Use /setup to start.")


async def pagespeed_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Run PageSpeed check on a URL."""
    url = " ".join(context.args) if context.args else ""
    if not url:
        # Check last deployed project
        session_id = context.user_data.get("last_session")
        brain = get_brain(session_id) if session_id else None
        url = brain.frontend_url if brain else ""

    if not url:
        await update.message.reply_text(
            "Usage: `/pagespeed https://yoursite.vercel.app`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    msg = await update.message.reply_text(f"📊 Running PageSpeed on `{url}`...", parse_mode=ParseMode.MARKDOWN)
    scores = get_pagespeed_score(url)
    await msg.edit_text(format_pagespeed_report(scores), parse_mode=ParseMode.MARKDOWN)


async def link_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show the live frontend link for the last (or specified) session."""
    session_id = context.args[0] if context.args else context.user_data.get("last_session")
    if not session_id:
        recent = _get_recent_sessions(limit=1)
        if recent:
            session_id = recent[0]["session_id"]
        else:
            await update.effective_message.reply_text(
                "No session found. Use `/sessions` to list or `/resume <session_id>` first.",
                parse_mode=ParseMode.MARKDOWN,
            )
            return

    brain = get_brain(session_id)
    if not brain:
        await update.effective_message.reply_text(
            "Session not found. Use `/sessions` to list valid sessions.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    url = brain.frontend_url
    if not url:
        url = await get_vercel_latest_url(brain.project_name, brain.vercel_project_id)
        if url:
            brain.frontend_url = url
            save_brain(brain)

    if url:
        await update.effective_message.reply_text(
            f"🌐 *Live URL:*\n{url}",
            parse_mode=ParseMode.MARKDOWN,
            disable_web_page_preview=True,
        )
    else:
        await update.effective_message.reply_text(
            "No frontend URL found yet. Run `/resume` after a successful Vercel deploy.",
            parse_mode=ParseMode.MARKDOWN,
        )


async def deletedata_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Delete user's stored vault data."""
    user_id = update.effective_user.id
    keyboard = [[
        InlineKeyboardButton("✅ Yes, delete everything", callback_data="confirm_delete"),
        InlineKeyboardButton("❌ Cancel", callback_data="cancel_delete"),
    ]]
    await update.message.reply_text(
        "⚠️ *Delete all stored tokens?*\n\nThis will remove your encrypted vault. You'll need to run /setup again.",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


# ─────────────────────────────────────────────────────
#  /resume — Resume last session
# ─────────────────────────────────────────────────────

async def resume_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Resume the last pipeline session (or a specific session_id)."""
    notify = await _notify_factory(update, context)
    session_id = context.args[0] if context.args else context.user_data.get("last_session")
    if not session_id:
        recent = _get_recent_sessions(limit=1)
        if recent:
            session_id = recent[0]["session_id"]
            await notify(
                f"🔁 Resuming most recent session `{session_id}` "
                f"({recent[0]['project_name']})..."
            )
        else:
            await update.effective_message.reply_text(
                "No session found. Use `/resume <session_id>` or `/sessions` to list.",
                parse_mode=ParseMode.MARKDOWN,
            )
            return

    context.user_data["last_session"] = session_id
    await notify(f"🔁 Resuming session `{session_id}`...")
    asyncio.create_task(resume_pipeline(session_id, notify))


# ─────────────────────────────────────────────────────
#  /sessions — List recent sessions
# ─────────────────────────────────────────────────────

async def sessions_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """List recent pipeline sessions."""
    sessions = _get_recent_sessions(limit=8)
    if not sessions:
        await update.effective_message.reply_text(
            "No sessions found yet. Run `/build` to start one.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return
    lines = ["📂 *Recent Sessions:*"]
    for s in sessions:
        progress = f"{s['pushed']}/{s['total']}" if s["total"] else "unknown"
        lines.append(f"• `{s['session_id']}` — {s['project_name']} ({progress})")
    await update.effective_message.reply_text(
        "\n".join(lines),
        parse_mode=ParseMode.MARKDOWN,
    )


# ─────────────────────────────────────────────────────
#  App Bootstrap
# ─────────────────────────────────────────────────────

def main():
    os.makedirs(config.DATA_DIR, exist_ok=True)

    if not config.TELEGRAM_TOKEN:
        raise RuntimeError("TELEGRAM_TOKEN not set in environment!")

    app = Application.builder().token(config.TELEGRAM_TOKEN).build()

    # Commands
    app.add_handler(CommandHandler("start",      start))
    app.add_handler(CommandHandler("build",      build_cmd))
    app.add_handler(CommandHandler("status",     status_cmd))
    app.add_handler(CommandHandler("redeploy",   redeploy_cmd))
    app.add_handler(CommandHandler("rollback",   rollback_cmd))
    app.add_handler(CommandHandler("setup",      setup_cmd))
    app.add_handler(CommandHandler("skip",       skip_cmd))
    app.add_handler(CommandHandler("pagespeed",  pagespeed_cmd))
    app.add_handler(CommandHandler("link",       link_cmd))
    app.add_handler(CommandHandler("deletedata", deletedata_cmd))
    app.add_handler(CommandHandler("resume",     resume_cmd))
    app.add_handler(CommandHandler("sessions",   sessions_cmd))
    app.add_handler(CommandHandler("learn",      learn_cmd))
    app.add_handler(CommandHandler("complexity", complexity_cmd))
    app.add_handler(CommandHandler("help",       help_cmd))

    # Callbacks
    app.add_handler(CallbackQueryHandler(callback_handler))

    # Free text
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, message_handler))

    # Errors
    app.add_error_handler(error_handler)

    print("🤖 DevOps Bot started!")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
