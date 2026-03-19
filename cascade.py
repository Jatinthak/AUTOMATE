"""
AI Cascade Engine
Groq (primary) → Gemini → Mistral → HuggingFace
Never fails, just queues when all limits hit.
"""

import asyncio
import time
import json
import re
from datetime import datetime, timedelta
from typing import Optional
import requests
from config import config


class RateLimitTracker:
    def __init__(self):
        self.limits: dict = {}  # provider → reset_time

    def mark_limited(self, provider: str, minutes: int = 60):
        self.limits[provider] = datetime.now() + timedelta(minutes=minutes)
        print(f"[AI] {provider} rate limited until {self.limits[provider].strftime('%H:%M')}")

    def is_available(self, provider: str) -> bool:
        if provider not in self.limits:
            return True
        if datetime.now() > self.limits[provider]:
            del self.limits[provider]
            return True
        return False

    def next_available_in(self) -> int:
        """Minutes until any provider is available."""
        if not self.limits:
            return 0
        earliest = min(self.limits.values())
        delta = (earliest - datetime.now()).total_seconds()
        return max(0, int(delta // 60))


tracker = RateLimitTracker()


# ─────────────────────────────────────────────────────
#  Provider Callers
# ─────────────────────────────────────────────────────

def _call_groq(prompt: str, system: str) -> str:
    if not config.GROQ_API_KEY:
        raise ValueError("No Groq key")
    headers = {
        "Authorization": f"Bearer {config.GROQ_API_KEY}",
        "Content-Type": "application/json",
    }
    body = {
        "model": config.GROQ_MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user",   "content": prompt},
        ],
        "max_tokens": 8192,
        "temperature": 0.2,
    }
    r = requests.post("https://api.groq.com/openai/v1/chat/completions",
                      headers=headers, json=body, timeout=60)
    if r.status_code == 429:
        tracker.mark_limited("groq", 60)
        raise RuntimeError("Groq rate limited")
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


def _call_gemini(prompt: str, system: str) -> str:
    if not config.GEMINI_API_KEY:
        raise ValueError("No Gemini key")
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
           f"{config.GEMINI_MODEL}:generateContent?key={config.GEMINI_API_KEY}")
    body = {
        "system_instruction": {"parts": [{"text": system}]},
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"maxOutputTokens": 8192, "temperature": 0.2},
    }
    r = requests.post(url, json=body, timeout=60)
    if r.status_code == 429:
        tracker.mark_limited("gemini", 60)
        raise RuntimeError("Gemini rate limited")
    r.raise_for_status()
    return r.json()["candidates"][0]["content"]["parts"][0]["text"]


def _call_mistral(prompt: str, system: str) -> str:
    if not config.MISTRAL_API_KEY:
        raise ValueError("No Mistral key")
    headers = {
        "Authorization": f"Bearer {config.MISTRAL_API_KEY}",
        "Content-Type": "application/json",
    }
    body = {
        "model": config.MISTRAL_MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user",   "content": prompt},
        ],
        "max_tokens": 8192,
    }
    r = requests.post("https://api.mistral.ai/v1/chat/completions",
                      headers=headers, json=body, timeout=60)
    if r.status_code == 429:
        tracker.mark_limited("mistral", 60)
        raise RuntimeError("Mistral rate limited")
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


def _call_huggingface(prompt: str, system: str) -> str:
    if not config.HUGGINGFACE_TOKEN:
        raise ValueError("No HuggingFace token")
    headers = {"Authorization": f"Bearer {config.HUGGINGFACE_TOKEN}"}
    full_prompt = f"<|system|>\n{system}\n<|user|>\n{prompt}\n<|assistant|>"
    body = {"inputs": full_prompt, "parameters": {"max_new_tokens": 4096}}
    url = f"https://api-inference.huggingface.co/models/{config.HF_MODEL}"
    r = requests.post(url, headers=headers, json=body, timeout=120)
    if r.status_code == 429:
        tracker.mark_limited("huggingface", 30)
        raise RuntimeError("HuggingFace rate limited")
    r.raise_for_status()
    result = r.json()
    if isinstance(result, list):
        return result[0].get("generated_text", "")
    return str(result)


def _call_openai(prompt: str, system: str) -> str:
    if not config.OPENAI_API_KEY:
        raise ValueError("No OpenAI key")
    headers = {
        "Authorization": f"Bearer {config.OPENAI_API_KEY}",
        "Content-Type": "application/json",
    }
    body = {
        "model": config.OPENAI_MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user",   "content": prompt},
        ],
        "max_tokens": 2048,
        "temperature": 0.2,
    }
    r = requests.post(config.OPENAI_BASE_URL, headers=headers, json=body, timeout=120)
    if r.status_code == 429:
        tracker.mark_limited("openai", 60)
        raise RuntimeError("OpenAI rate limited")
    r.raise_for_status()
    data = r.json()
    return data["choices"][0]["message"]["content"]


def _call_gpt4all(prompt: str, system: str) -> str:
    """
    GPT4All local server (OpenAI-compatible) fallback.
    Expects GPT4ALL_URL like http://localhost:4891/v1/chat/completions
    """
    if not config.GPT4ALL_URL:
        raise ValueError("No GPT4All URL")
    if not config.GPT4ALL_MODEL:
        raise ValueError("No GPT4All model set")

    body = {
        "model": config.GPT4ALL_MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user",   "content": prompt},
        ],
        "max_tokens": 2048,
        "temperature": 0.2,
    }
    try:
        r = requests.post(config.GPT4ALL_URL, json=body, timeout=120)
        r.raise_for_status()
        data = r.json()
    except requests.exceptions.RequestException:
        tracker.mark_limited("gpt4all", 10)
        raise
    if isinstance(data, dict) and data.get("choices"):
        choice = data["choices"][0]
        if isinstance(choice, dict):
            msg = choice.get("message", {})
            if isinstance(msg, dict) and "content" in msg:
                return msg["content"]
            if "text" in choice:
                return choice["text"]
    return str(data)


# ─────────────────────────────────────────────────────
#  Main Cascade Function
# ─────────────────────────────────────────────────────

PROVIDERS = []

# Preferred order:
# 1) Gemini (primary)
# 2) GPT4All (local fallback)
# 3) Groq
# 4) Mistral
# 5) HuggingFace
#
# If GPT4ALL_PREFERRED=1, GPT4All is moved to the front.
if config.GPT4ALL_PREFERRED and config.GPT4ALL_URL:
    PROVIDERS.append(("gpt4all", _call_gpt4all))

PROVIDERS.append(("gemini", _call_gemini))

if config.OPENAI_PREFERRED and config.OPENAI_API_KEY:
    PROVIDERS.append(("openai", _call_openai))

if (not config.GPT4ALL_PREFERRED) and config.GPT4ALL_URL:
    PROVIDERS.append(("gpt4all", _call_gpt4all))

if (not config.OPENAI_PREFERRED) and config.OPENAI_API_KEY:
    PROVIDERS.append(("openai", _call_openai))

PROVIDERS.extend([
    ("groq",         _call_groq),
    ("mistral",      _call_mistral),
    ("huggingface",  _call_huggingface),
])

# In-memory queue when ALL providers limited
_queue: list = []


async def generate(prompt: str, system: str = "", used_provider: list = None) -> tuple[str, str]:
    """
    Returns (response_text, provider_name)
    Cascades through all free providers automatically.
    """
    system = system or (
        "You are an expert full-stack developer. Generate clean, "
        "production-ready code with proper error handling and comments. "
        "Never use placeholder code. Always write complete implementations."
    )

    for name, caller in PROVIDERS:
        if not tracker.is_available(name):
            continue
        try:
            print(f"[AI] Trying {name}...")
            response = await asyncio.get_event_loop().run_in_executor(
                None, caller, prompt, system
            )
            print(f"[AI] ✅ {name} responded")
            return response, name
        except ValueError:
            continue  # No API key configured, skip
        except RuntimeError as e:
            print(f"[AI] ⚠️ {name}: {e}")
            continue
        except Exception as e:
            print(f"[AI] ❌ {name} error: {e}")
            continue

    # All providers limited — calculate wait time
    wait_mins = tracker.next_available_in()
    raise RuntimeError(f"ALL_LIMITED:{wait_mins}")


async def generate_json(prompt: str, system: str = "") -> tuple[dict, str]:
    """Generate and parse JSON response."""
    json_system = (system or "") + (
        "\n\nIMPORTANT: Respond ONLY with valid JSON. "
        "No markdown, no backticks, no explanation. Pure JSON only."
    )
    text, provider = await generate(prompt, json_system)
    # Strip any markdown fences if model still adds them
    text = re.sub(r"```json|```", "", text).strip()
    try:
        return json.loads(text), provider
    except json.JSONDecodeError:
        # Try to extract JSON from response
        match = re.search(r'\{.*\}', text, re.DOTALL)
        if match:
            return json.loads(match.group()), provider
        raise ValueError(f"Could not parse JSON from AI response: {text[:200]}")
