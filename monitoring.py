"""
Monitoring & Analytics
- UptimeRobot: keeps Render + Supabase awake, alerts on downtime
- PageSpeed Insights: performance score after deploy
- Analytics snippet injection
"""

import requests
from config import config


# ─────────────────────────────────────────────────────
#  UptimeRobot
# ─────────────────────────────────────────────────────

UPTIME_API = "https://api.uptimerobot.com/v2"


def setup_monitor(
    url: str,
    friendly_name: str,
    api_key: str,
    interval: int = 300,  # 5 minutes
) -> dict:
    """Register a URL with UptimeRobot free tier."""
    if not api_key:
        return {"success": False, "reason": "No UptimeRobot key"}

    r = requests.post(
        f"{UPTIME_API}/newMonitor",
        data={
            "api_key": api_key,
            "format": "json",
            "type": 1,               # HTTP(s)
            "url": url,
            "friendly_name": friendly_name,
            "interval": interval,
        },
        timeout=15,
    )
    data = r.json()
    return {
        "success": data.get("stat") == "ok",
        "monitor_id": data.get("monitor", {}).get("id"),
        "url": url,
    }


def setup_keep_alive_monitors(
    frontend_url: str,
    backend_url: str,
    api_key: str,
    project_name: str,
) -> list[dict]:
    """
    Set up monitors for:
    - Frontend (5 min interval)
    - Backend (14 min interval — keeps Render free tier awake)
    - Backend health endpoint (3 day interval — keeps Supabase awake)
    """
    results = []

    if frontend_url:
        r = setup_monitor(
            url=frontend_url,
            friendly_name=f"{project_name} — Frontend",
            api_key=api_key,
            interval=300,
        )
        results.append(r)

    if backend_url:
        # 14 min ping to prevent Render sleep
        r = setup_monitor(
            url=f"{backend_url}/health",
            friendly_name=f"{project_name} — Backend (keep-alive)",
            api_key=api_key,
            interval=840,   # 14 minutes
        )
        results.append(r)

    return results


# ─────────────────────────────────────────────────────
#  Google PageSpeed Insights (free, no key needed)
# ─────────────────────────────────────────────────────

def get_pagespeed_score(url: str) -> dict:
    """Fetch Lighthouse scores for a URL. Free, no API key."""
    try:
        api_url = (
            f"https://www.googleapis.com/pagespeedonline/v5/runPagespeed"
            f"?url={url}&strategy=mobile"
        )
        r = requests.get(api_url, timeout=30)
        data = r.json()
        cats = data.get("lighthouseResult", {}).get("categories", {})
        return {
            "performance":   int(cats.get("performance",   {}).get("score", 0) * 100),
            "accessibility": int(cats.get("accessibility", {}).get("score", 0) * 100),
            "seo":           int(cats.get("seo",           {}).get("score", 0) * 100),
            "best_practices":int(cats.get("best-practices",{}).get("score", 0) * 100),
            "url": url,
        }
    except Exception as e:
        return {"error": str(e), "url": url}


def format_pagespeed_report(scores: dict) -> str:
    """Format PageSpeed scores for Telegram."""
    if "error" in scores:
        return f"⚠️ PageSpeed check failed: {scores['error']}"

    def grade(score: int) -> str:
        if score >= 90: return "🟢"
        if score >= 50: return "🟡"
        return "🔴"

    return (
        f"📊 *PageSpeed Report*\n"
        f"{grade(scores['performance'])} Performance:    {scores['performance']}/100\n"
        f"{grade(scores['accessibility'])} Accessibility: {scores['accessibility']}/100\n"
        f"{grade(scores['seo'])} SEO:             {scores['seo']}/100\n"
        f"{grade(scores['best_practices'])} Best Practices: {scores['best_practices']}/100"
    )


# ─────────────────────────────────────────────────────
#  Analytics Snippet Generator
# ─────────────────────────────────────────────────────

def generate_analytics_snippet(provider: str = "umami", tracker_id: str = "") -> str:
    """
    Generate analytics script tag.
    Default: Umami (self-hostable, privacy-first, free)
    """
    if provider == "google" and tracker_id:
        return (
            f'<script async src="https://www.googletagmanager.com/gtag/js?id={tracker_id}"></script>\n'
            f'<script>\n'
            f'  window.dataLayer = window.dataLayer || [];\n'
            f'  function gtag(){{dataLayer.push(arguments);}}\n'
            f'  gtag("js", new Date());\n'
            f'  gtag("config", "{tracker_id}");\n'
            f'</script>'
        )
    elif provider == "plausible" and tracker_id:
        return (
            f'<script defer data-domain="{tracker_id}" '
            f'src="https://plausible.io/js/script.js"></script>'
        )
    else:
        # Umami cloud free tier
        return (
            '<!-- Analytics: Add your Umami tracker ID at app.umami.is (free) -->\n'
            '<!-- <script async src="https://analytics.umami.is/script.js" '
            'data-website-id="YOUR_ID"></script> -->'
        )


def inject_analytics_into_html(html: str, snippet: str) -> str:
    """Inject analytics snippet before </head> tag."""
    if "</head>" in html:
        return html.replace("</head>", f"{snippet}\n</head>")
    return html + "\n" + snippet


# ─────────────────────────────────────────────────────
#  SEO Meta Tags Generator
# ─────────────────────────────────────────────────────

def generate_seo_meta_tags(
    title: str,
    description: str,
    url: str = "",
    image: str = "",
) -> str:
    """Generate complete SEO + OG + Twitter meta tags."""
    return f"""
  <!-- SEO -->
  <meta name="description" content="{description}">
  <meta name="robots" content="index, follow">
  <link rel="canonical" href="{url}">

  <!-- Open Graph -->
  <meta property="og:type" content="website">
  <meta property="og:title" content="{title}">
  <meta property="og:description" content="{description}">
  <meta property="og:url" content="{url}">
  {f'<meta property="og:image" content="{image}">' if image else ''}

  <!-- Twitter Card -->
  <meta name="twitter:card" content="summary_large_image">
  <meta name="twitter:title" content="{title}">
  <meta name="twitter:description" content="{description}">
  {f'<meta name="twitter:image" content="{image}">' if image else ''}
"""
