"""
Complexity Detector
Scans the user prompt and decides:
- How complex is this project?
- Should it be phased?
- What stack is most appropriate?
- Estimated file count and pipeline time
"""

import re
from dataclasses import dataclass


# ─────────────────────────────────────────────────────
#  Signal dictionaries
# ─────────────────────────────────────────────────────

COMPLEXITY_SIGNALS = {
    # +1 each
    "low": [
        "landing page", "portfolio", "simple", "basic", "one page",
        "static", "html", "showcase", "personal site", "resume",
    ],
    # +2 each
    "medium": [
        "blog", "cms", "dashboard", "admin panel", "api", "rest api",
        "login", "auth", "user accounts", "database", "crud",
        "contact form", "newsletter",
    ],
    # +3 each
    "high": [
        "e-commerce", "payment", "stripe", "shop", "store", "cart",
        "checkout", "real-time", "websocket", "chat", "notification",
        "subscription", "saas", "multi-tenant", "role", "permission",
        "search", "filter", "analytics",
    ],
    # +5 each — forces phased approach
    "very_high": [
        "social network", "marketplace", "booking system", "delivery",
        "ride sharing", "food delivery", "video", "streaming", "ai powered",
        "machine learning", "recommendation", "microservices",
        "multi-language", "multi-currency",
    ],
}

STACK_SIGNALS = {
    "nextjs":    ["next.js", "nextjs", "next js", "ssr", "server side"],
    "react":     ["react", "spa", "single page"],
    "vue":       ["vue", "vuejs", "nuxt"],
    "html":      ["html", "vanilla", "no framework", "plain js", "static"],
    "nodejs":    ["node", "express", "nodejs", "javascript backend"],
    "fastapi":   ["fastapi", "fast api", "python api", "python backend"],
    "flask":     ["flask", "python"],
    "postgresql":["postgres", "postgresql", "sql", "relational"],
    "mongodb":   ["mongo", "mongodb", "nosql", "document"],
}


@dataclass
class ComplexityResult:
    score: int
    level: str              # low / medium / high / very_high
    use_phases: bool
    phases: list[str]       # phase descriptions if phased
    estimated_files: int
    estimated_minutes: int
    recommended_stack: dict
    warnings: list[str]

    def to_telegram_msg(self) -> str:
        phase_str = ""
        if self.use_phases:
            phase_str = "\n\n*Phases:*\n" + "\n".join(
                f"  {i+1}. {p}" for i, p in enumerate(self.phases)
            )
        warn_str = ""
        if self.warnings:
            warn_str = "\n\n⚠️ *Notes:*\n" + "\n".join(f"  - {w}" for w in self.warnings)

        stack = self.recommended_stack
        return (
            f"🔍 *Project Analysis*\n\n"
            f"Complexity: *{self.level.replace('_', ' ').title()}*\n"
            f"Est. files: ~{self.estimated_files}\n"
            f"Est. time: ~{self.estimated_minutes} minutes\n"
            f"Phased: {'Yes ✅' if self.use_phases else 'No — single run'}\n\n"
            f"*Stack:*\n"
            f"  Frontend: {stack.get('frontend', 'html/css/js')}\n"
            f"  Backend:  {stack.get('backend', 'nodejs')}\n"
            f"  Database: {stack.get('db', 'postgresql')}"
            f"{phase_str}{warn_str}"
        )


def detect_complexity(prompt: str) -> ComplexityResult:
    """Analyze prompt and return ComplexityResult."""
    text = prompt.lower()
    score = 0
    warnings = []

    for level, signals in COMPLEXITY_SIGNALS.items():
        weight = {"low": 1, "medium": 2, "high": 3, "very_high": 5}[level]
        for signal in signals:
            if signal in text:
                score += weight

    # Determine level
    if score <= 3:
        level = "low"
        estimated_files = 8
        estimated_minutes = 6
    elif score <= 8:
        level = "medium"
        estimated_files = 25
        estimated_minutes = 20
    elif score <= 15:
        level = "high"
        estimated_files = 55
        estimated_minutes = 50
    else:
        level = "very_high"
        estimated_files = 90
        estimated_minutes = 90

    # Detect recommended stack
    stack = _detect_stack(text, level)

    # Warnings
    if "payment" in text or "stripe" in text:
        warnings.append("Payment integration requires Stripe test keys for validation")
    if "real-time" in text or "websocket" in text:
        warnings.append("Real-time features need Render paid plan for WebSockets")
    if "video" in text or "streaming" in text:
        warnings.append("Video/streaming requires CDN — consider Cloudflare free tier")
    if "machine learning" in text or "ai powered" in text:
        warnings.append("ML features will use HuggingFace Inference API (free)")

    # Phasing decision: split very large projects into logical phases
    use_phases = level in ("high", "very_high")
    phases = _build_phases(text, level) if use_phases else []

    return ComplexityResult(
        score=score,
        level=level,
        use_phases=use_phases,
        phases=phases,
        estimated_files=estimated_files,
        estimated_minutes=estimated_minutes,
        recommended_stack=stack,
        warnings=warnings,
    )


def _detect_stack(text: str, level: str) -> dict:
    frontend = "html/css/js"
    backend = "nodejs"
    db = "postgresql"

    for stack_name, signals in STACK_SIGNALS.items():
        for signal in signals:
            if signal in text:
                if stack_name in ("nextjs", "react", "vue", "html"):
                    frontend = stack_name
                elif stack_name in ("nodejs", "fastapi", "flask"):
                    backend = stack_name
                elif stack_name in ("postgresql", "mongodb"):
                    db = stack_name
                break

    # Smart defaults by level
    if level in ("high", "very_high") and frontend == "html/css/js":
        frontend = "nextjs"   # Better for complex apps
    if "no backend" in text or "static" in text:
        backend = "none"
        db = "none"

    return {"frontend": frontend, "backend": backend, "db": db}


def _build_phases(text: str, level: str) -> list[str]:
    """Break a complex project into logical deployment phases."""
    phases = [
        "Phase 1: Core foundation — auth, DB schema, basic layout",
        "Phase 2: Main features — primary user flows",
    ]
    if level == "very_high":
        phases.append("Phase 3: Advanced features — payments, real-time, search")
        phases.append("Phase 4: Polish — performance, SEO, mobile optimization")

    # Domain-specific phase names
    if any(w in text for w in ["delivery", "food", "order"]):
        phases = [
            "Phase 1: Core — auth, restaurant/menu listings, DB",
            "Phase 2: Ordering — cart, checkout, order tracking",
            "Phase 3: Payments + real-time order status",
            "Phase 4: Admin panel + analytics dashboard",
        ]
    elif any(w in text for w in ["e-commerce", "shop", "store"]):
        phases = [
            "Phase 1: Core — auth, product catalog, DB",
            "Phase 2: Cart + checkout flow",
            "Phase 3: Stripe payments + order management",
            "Phase 4: Admin panel + inventory management",
        ]
    elif any(w in text for w in ["social", "network", "community"]):
        phases = [
            "Phase 1: Core — auth, user profiles, DB",
            "Phase 2: Posts, feed, follow/unfollow",
            "Phase 3: Real-time messaging + notifications",
            "Phase 4: Search, recommendations, media uploads",
        ]
    elif any(w in text for w in ["saas", "dashboard", "subscription"]):
        phases = [
            "Phase 1: Auth + organization/team model",
            "Phase 2: Core dashboard + data visualization",
            "Phase 3: Stripe subscriptions + billing portal",
            "Phase 4: API access, webhooks, integrations",
        ]

    return phases
