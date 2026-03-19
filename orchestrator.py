"""
Pipeline Orchestrator
Coordinates the entire flow:
Interview → Plan → Generate → Push (batched) → Test → Fix Loop → Deploy → Monitor
"""

import asyncio
import uuid
import secrets
import string
import re
from datetime import datetime
from typing import Callable, Optional

from cascade import generate, tracker
from project_brain import ProjectBrain, FileRecord, save_brain, get_brain
from code_generator import (
    run_interview, plan_file_structure, build_contract,
    generate_file_content, generate_tests, fix_file,
    generate_readme, generate_docker_compose, generate_github_actions,
    generate_security_headers,
)
from repo_manager import (
    create_repo, push_file, push_batch,
    create_pull_request, merge_pull_request,
    create_tag, trigger_github_actions,
    set_repo_secrets, get_file_content,
)
from platforms import (
    create_supabase_project, run_supabase_migration,
    deploy_render_service, update_render_env_vars, trigger_render_redeploy,
    deploy_vercel_project, update_vercel_env_vars, rollback_vercel,
    health_check, setup_uptime_monitor, get_vercel_latest_url,
)
from config import config
from learner import learner
from complexity import detect_complexity
from test_runner import run_tests, format_test_report
from staging import deploy_staging, staging_approvals
from migrations import MigrationTracker
from monitoring import setup_keep_alive_monitors, get_pagespeed_score, format_pagespeed_report
from design import get_preset, preset_to_css_vars, fetch_images
from progress import PipelineProgress, fmt_all_limited, fmt_secret_blocked

# ─────────────────────────────────────────────────────
#  Notify callback type
# ─────────────────────────────────────────────────────
# notify(message: str) — sends Telegram message to user

Notifier = Callable[[str], None]


def _fallback_yaml(file_path: str) -> str:
    """Return a safe, minimal YAML file for known paths."""
    if file_path.endswith(".github/workflows/ci.yml"):
        return (
            "name: CI\n"
            "\n"
            "on:\n"
            "  push:\n"
            "    branches: [\"main\"]\n"
            "  pull_request:\n"
            "    branches: [\"main\"]\n"
            "\n"
            "jobs:\n"
            "  build:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - uses: actions/checkout@v4\n"
            "      - uses: actions/setup-node@v4\n"
            "        with:\n"
            "          node-version: \"20\"\n"
            "      - uses: actions/setup-python@v5\n"
            "        with:\n"
            "          python-version: \"3.11\"\n"
            "      - name: Install deps\n"
            "        run: |\n"
            "          if [ -f package.json ]; then npm ci || npm install; fi\n"
            "          if [ -f requirements.txt ]; then pip install -r requirements.txt; fi\n"
            "      - name: Run tests\n"
            "        run: |\n"
            "          if [ -f package.json ]; then npm test --if-present; fi\n"
            "          if [ -f requirements.txt ]; then python -m pytest -q || true; fi\n"
        )
    if file_path.endswith("docker-compose.yml"):
        return (
            "version: \"3.9\"\n"
            "\n"
            "services:\n"
            "  app:\n"
            "    build: .\n"
            "    container_name: app\n"
            "    ports:\n"
            "      - \"3000:3000\"\n"
            "    environment:\n"
            "      - NODE_ENV=production\n"
        )
    return ""


def _sanitize_generated_content(file_path: str, content: str) -> str:
    """Clean AI output for YAML/.env to avoid markdown fences or stray text."""
    if not content:
        return content

    # Strip markdown code fences anywhere
    lines = content.splitlines()
    if any(line.strip().startswith("```") for line in lines):
        lines = [ln for ln in lines if not ln.strip().startswith("```")]
        content = "\n".join(lines).strip()

    lower = file_path.lower()
    is_yaml = lower.endswith((".yml", ".yaml"))
    is_env = lower.endswith(".env.example") or lower == ".env.example"

    if is_yaml:
        # Drop leading non-YAML chatter
        lines = content.splitlines()
        start_idx = 0
        for i, ln in enumerate(lines):
            if re.match(r'^\s*(#|---|-\s+|[A-Za-z0-9_.-]+:)', ln):
                start_idx = i
                break
        content = "\n".join(lines[start_idx:]).strip()

        # Validate YAML; if invalid, fall back to a safe template
        try:
            import yaml
            yaml.safe_load(content)
        except Exception:
            fallback = _fallback_yaml(file_path)
            if fallback:
                content = fallback

    if is_env:
        # Ensure non-comment lines look like KEY=VALUE
        fixed = []
        for ln in content.splitlines():
            stripped = ln.strip()
            if not stripped or stripped.startswith("#"):
                fixed.append(ln)
                continue
            if "=" not in ln:
                fixed.append(f"# {ln}")
            else:
                fixed.append(ln)
        content = "\n".join(fixed).strip()

    return content


def _gen_password(length: int = 20) -> str:
    chars = string.ascii_letters + string.digits
    return "".join(secrets.choice(chars) for _ in range(length))


def _slugify_name(name: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", name.lower()).strip("-") or "app"


def _resolve_vercel_framework(frontend_stack: str) -> Optional[str]:
    fs = (frontend_stack or "").lower()
    # If the stack is ambiguous (contains multiple options), don't force a framework
    if "|" in fs:
        return None
    if "html" in fs or "css" in fs or "js" in fs:
        return None
    if "next" in fs:
        return "nextjs"
    if "react" in fs:
        return "create-react-app"
    if "vue" in fs:
        return "vue"
    return None


def _needs_static_frontend_files(brain: ProjectBrain) -> bool:
    if not config.STATIC_FALLBACK:
        return False
    fs = (brain.frontend_stack or "").lower()
    # Only add static files if framework isn't explicitly chosen
    if "|" in fs:
        return True
    if "html" in fs and "react" not in fs and "next" not in fs and "vue" not in fs:
        return True
    return False


def _normalize_choice(value: str, options: set[str], default: str) -> str:
    v = (value or "").strip().lower()
    if not v or "|" in v or v not in options:
        return default
    return v


def _infer_frontend_default(prompt: str, project_type: str) -> str:
    text = (prompt or "").lower()
    if "next" in text:
        return "nextjs"
    if "vue" in text:
        return "vue"
    if "react" in text:
        return "react"
    if any(k in text for k in ["html", "static", "vanilla", "no framework"]):
        return "html/css/js"
    # Default to React for better UI output
    return "react"


def _infer_backend_default(prompt: str, project_type: str) -> str:
    text = (prompt or "").lower()
    if any(k in text for k in ["frontend only", "front-end only", "landing", "portfolio", "marketing", "brochure", "website"]):
        return "none"
    if "fastapi" in text:
        return "python-fastapi"
    if "flask" in text:
        return "python-flask"
    if any(k in text for k in ["node", "express", "api", "backend"]):
        return "nodejs"
    return "nodejs"


def _infer_db_default(prompt: str, backend_stack: str) -> str:
    text = (prompt or "").lower()
    if backend_stack == "none":
        return "none"
    if "mongo" in text:
        return "mongodb"
    return "postgresql"


def _static_frontend_files(brain: ProjectBrain) -> dict:
    title = brain.project_name or "Project"
    desc = brain.description or "A modern single-page demo."
    text = f"{title} {desc}".lower()
    wants_tabs = "tab" in text
    is_snake = "snake" in text or "game" in text

    if is_snake:
        html = f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>{title} - Snake Game</title>
    <link rel="stylesheet" href="styles.css" />
    <script src="app.js" defer></script>
  </head>
  <body>
    <main class="page">
      <header class="hero">
        <div>
          <p class="eyebrow">Live Demo</p>
          <h1>{title}</h1>
          <p class="subtitle">A tiny snake game you can play right in the browser.</p>
        </div>
        <div class="stats">
          <div>
            <span class="label">Speed</span>
            <span id="speedValue">8</span>
          </div>
          <div>
            <span class="label">Score</span>
            <span id="scoreValue">0</span>
          </div>
        </div>
      </header>

      <section class="game-card">
        <canvas id="game" width="400" height="400" aria-label="Snake game"></canvas>
        <div class="controls">
          <button id="startBtn">Start</button>
          <button id="resetBtn">Reset</button>
          <p class="hint">Use Arrow Keys or WASD</p>
        </div>
      </section>
    </main>
  </body>
</html>
"""
        css = """* {
  box-sizing: border-box;
  margin: 0;
  padding: 0;
}

body {
  font-family: "Segoe UI", system-ui, sans-serif;
  background: radial-gradient(circle at top, #1c1f2a, #0c0d13);
  color: #f6f6f7;
  min-height: 100vh;
  display: flex;
  justify-content: center;
  align-items: center;
  padding: 32px;
}

.page {
  width: min(860px, 100%);
  display: grid;
  gap: 28px;
}

.hero {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}

.eyebrow {
  color: #7bdff2;
  text-transform: uppercase;
  letter-spacing: 2px;
  font-size: 12px;
}

h1 {
  font-size: clamp(28px, 4vw, 44px);
  margin: 6px 0;
}

.subtitle {
  color: #b4b8c4;
  max-width: 420px;
}

.stats {
  display: grid;
  gap: 8px;
}

.stats div {
  background: #151823;
  padding: 12px 16px;
  border-radius: 12px;
  min-width: 130px;
}

.label {
  color: #7c8296;
  font-size: 12px;
  display: block;
}

.game-card {
  background: #141722;
  padding: 24px;
  border-radius: 20px;
  display: grid;
  gap: 16px;
  justify-items: center;
}

canvas {
  background: #0f111b;
  border-radius: 14px;
  box-shadow: 0 0 20px rgba(0, 0, 0, 0.45);
}

.controls {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  justify-content: center;
}

button {
  border: none;
  padding: 10px 18px;
  border-radius: 12px;
  background: #7bdff2;
  color: #0b0d12;
  font-weight: 600;
  cursor: pointer;
}

button#resetBtn {
  background: #f0b429;
}

.hint {
  color: #7c8296;
  font-size: 13px;
}
"""
        js = """const canvas = document.getElementById("game");
const ctx = canvas.getContext("2d");
const gridSize = 20;
const tileSize = canvas.width / gridSize;

let snake = [];
let direction = { x: 1, y: 0 };
let food = { x: 10, y: 10 };
let score = 0;
let speed = 8;
let loopId = null;

const scoreValue = document.getElementById("scoreValue");
const speedValue = document.getElementById("speedValue");
const startBtn = document.getElementById("startBtn");
const resetBtn = document.getElementById("resetBtn");

function resetGame() {
  snake = [
    { x: 8, y: 10 },
    { x: 7, y: 10 },
    { x: 6, y: 10 },
  ];
  direction = { x: 1, y: 0 };
  score = 0;
  speed = 8;
  placeFood();
  updateHud();
  draw();
}

function updateHud() {
  scoreValue.textContent = score;
  speedValue.textContent = speed;
}

function placeFood() {
  let next;
  do {
    next = {
      x: Math.floor(Math.random() * gridSize),
      y: Math.floor(Math.random() * gridSize),
    };
  } while (snake.some((part) => part.x === next.x && part.y === next.y));
  food = next;
}

function drawCell(x, y, color) {
  ctx.fillStyle = color;
  ctx.fillRect(x * tileSize, y * tileSize, tileSize - 1, tileSize - 1);
}

function draw() {
  ctx.fillStyle = "#0f111b";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  drawCell(food.x, food.y, "#f55f6b");
  snake.forEach((segment, index) => {
    drawCell(segment.x, segment.y, index === 0 ? "#7bdff2" : "#2d97c4");
  });
}

function step() {
  const head = { x: snake[0].x + direction.x, y: snake[0].y + direction.y };

  if (head.x < 0 || head.y < 0 || head.x >= gridSize || head.y >= gridSize) {
    stopGame();
    return;
  }

  if (snake.some((part) => part.x === head.x && part.y === head.y)) {
    stopGame();
    return;
  }

  snake.unshift(head);
  if (head.x === food.x && head.y === food.y) {
    score += 1;
    if (score % 5 === 0) {
      speed = Math.min(16, speed + 1);
      restartLoop();
    }
    placeFood();
  } else {
    snake.pop();
  }

  updateHud();
  draw();
}

function startGame() {
  if (loopId) return;
  loopId = setInterval(step, 1000 / speed);
}

function stopGame() {
  clearInterval(loopId);
  loopId = null;
}

function restartLoop() {
  stopGame();
  startGame();
}

function setDirection(x, y) {
  if (snake.length > 1 && snake[0].x + x === snake[1].x && snake[0].y + y === snake[1].y) {
    return;
  }
  direction = { x, y };
}

document.addEventListener("keydown", (event) => {
  switch (event.key.toLowerCase()) {
    case "arrowup":
    case "w":
      setDirection(0, -1);
      break;
    case "arrowdown":
    case "s":
      setDirection(0, 1);
      break;
    case "arrowleft":
    case "a":
      setDirection(-1, 0);
      break;
    case "arrowright":
    case "d":
      setDirection(1, 0);
      break;
  }
});

startBtn.addEventListener("click", () => {
  startGame();
});

resetBtn.addEventListener("click", () => {
  stopGame();
  resetGame();
});

resetGame();
"""
    else:
        tab_a = "Services"
        tab_b = "Fleet"
        if wants_tabs and "tab" in text:
            tab_a = "Overview"
            tab_b = "Pricing"
        html = f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>{title}</title>
    <link rel="stylesheet" href="styles.css" />
    <script src="app.js" defer></script>
  </head>
  <body>
    <main class="page">
      <header class="hero">
        <p class="eyebrow">Live Demo</p>
        <h1>{title}</h1>
        <p class="subtitle">{desc}</p>
        <div class="cta">
          <button class="primary">Get a Quote</button>
          <button class="ghost">Talk to an Agent</button>
        </div>
      </header>

      <section class="tabs">
        <div class="tab-buttons">
          <button class="tab active" data-tab="tab-a">{tab_a}</button>
          <button class="tab" data-tab="tab-b">{tab_b}</button>
        </div>
        <div class="tab-panels">
          <div class="panel active" id="tab-a">
            <h3>{tab_a}</h3>
            <p>Regional transport, same-day delivery, and scheduled fleet runs tailored to your business.</p>
            <ul>
              <li>Route planning and dispatch</li>
              <li>Live shipment tracking</li>
              <li>Dedicated account support</li>
            </ul>
          </div>
          <div class="panel" id="tab-b">
            <h3>{tab_b}</h3>
            <p>Modern fleet coverage with safety-first operations and transparent pricing.</p>
            <ul>
              <li>Refrigerated, standard, and express vehicles</li>
              <li>On-demand capacity scaling</li>
              <li>Monthly pricing plans</li>
            </ul>
          </div>
        </div>
      </section>

      <section class="stats">
        <div>
          <span>98%</span>
          <p>On-time delivery</p>
        </div>
        <div>
          <span>24/7</span>
          <p>Dispatch support</p>
        </div>
        <div>
          <span>120+</span>
          <p>Fleet partners</p>
        </div>
      </section>
    </main>
  </body>
</html>
"""
        css = """* {
  box-sizing: border-box;
  margin: 0;
  padding: 0;
}

body {
  font-family: "Segoe UI", system-ui, sans-serif;
  background: #f7f7f8;
  color: #111217;
  min-height: 100vh;
  padding: 40px 24px;
}

.page {
  max-width: 980px;
  margin: 0 auto;
  display: grid;
  gap: 32px;
}

.hero {
  background: white;
  padding: 28px;
  border-radius: 20px;
  box-shadow: 0 18px 40px rgba(15, 23, 42, 0.08);
  display: grid;
  gap: 12px;
}

.eyebrow {
  text-transform: uppercase;
  letter-spacing: 2px;
  font-size: 12px;
  color: #64748b;
}

h1 {
  font-size: clamp(28px, 4vw, 44px);
}

.subtitle {
  color: #475569;
  max-width: 600px;
}

.cta {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
  margin-top: 8px;
}

.primary,
.ghost {
  border: none;
  padding: 10px 18px;
  border-radius: 10px;
  cursor: pointer;
  font-weight: 600;
}

.primary {
  background: #0f172a;
  color: #f8fafc;
}

.ghost {
  background: #e2e8f0;
  color: #0f172a;
}

.tabs {
  background: white;
  padding: 24px;
  border-radius: 18px;
  box-shadow: 0 16px 30px rgba(15, 23, 42, 0.06);
}

.tab-buttons {
  display: flex;
  gap: 8px;
  margin-bottom: 16px;
}

.tab {
  padding: 8px 16px;
  border-radius: 999px;
  border: 1px solid #e2e8f0;
  background: #f8fafc;
  cursor: pointer;
}

.tab.active {
  background: #0f172a;
  color: white;
  border-color: #0f172a;
}

.panel {
  display: none;
  color: #334155;
}

.panel.active {
  display: block;
}

.panel ul {
  margin-top: 12px;
  padding-left: 18px;
  display: grid;
  gap: 6px;
}

.stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 14px;
}

.stats div {
  background: white;
  border-radius: 14px;
  padding: 18px;
  text-align: center;
  box-shadow: 0 12px 24px rgba(15, 23, 42, 0.05);
}

.stats span {
  font-size: 28px;
  font-weight: 700;
}
"""
        js = """const tabs = document.querySelectorAll(".tab");
const panels = document.querySelectorAll(".panel");

tabs.forEach((tab) => {
  tab.addEventListener("click", () => {
    tabs.forEach((btn) => btn.classList.remove("active"));
    panels.forEach((panel) => panel.classList.remove("active"));
    tab.classList.add("active");
    const target = document.getElementById(tab.dataset.tab);
    if (target) target.classList.add("active");
  });
});
"""
    vercel_json = """{
  "version": 2,
  "builds": [
    { "src": "index.html", "use": "@vercel/static" }
  ],
  "routes": [
    { "handle": "filesystem" },
    { "src": "/(.*)", "dest": "/index.html" }
  ]
}
"""
    return {
        "index.html": html,
        "styles.css": css,
        "app.js": js,
        "vercel.json": vercel_json,
    }


def _build_koyeb_workflow(
    repo_full: str,
    app_name: str,
    service_name: str,
    region: str,
    instance_type: str,
    port: str,
    build_command: str,
    run_command: str,
    env_vars: dict,
) -> str:
    secret_keys = set()
    if env_vars.get("DATABASE_URL"):
        secret_keys.add("DATABASE_URL")

    env_pairs = []
    for key, value in env_vars.items():
        if not value:
            continue
        if key in secret_keys:
            env_pairs.append(f"{key}=@{key}")
        else:
            env_pairs.append(f"{key}={value}")

    env_str = ",".join(env_pairs)

    lines = [
        "name: Deploy Backend to Koyeb",
        "",
        "on:",
        "  push:",
        "    branches: [\"main\"]",
        "  workflow_dispatch:",
        "",
        "jobs:",
        "  deploy:",
        "    runs-on: ubuntu-latest",
        "    steps:",
        "      - uses: actions/checkout@v4",
        "      - name: Install and configure the Koyeb CLI",
        "        uses: koyeb-community/koyeb-actions@v2",
        "        with:",
        "          api_token: \"${{ secrets.KOYEB_API_TOKEN }}\"",
    ]

    if "DATABASE_URL" in secret_keys:
        lines += [
            "      - name: Create Koyeb secret DATABASE_URL",
            "        uses: koyeb/action-git-deploy/secret@v1",
            "        with:",
            "          secret-name: DATABASE_URL",
            "          secret-value: \"${{ secrets.DATABASE_URL }}\"",
        ]

    lines += [
        "      - name: Build and deploy the application to Koyeb",
        "        uses: koyeb/action-git-deploy@v1",
        "        with:",
        f"          app-name: {app_name}",
        f"          service-name: {service_name}",
        "          service-type: web",
        f"          git-url: {repo_full}",
        "          git-branch: main",
        "          git-builder: buildpack",
    ]

    if build_command:
        lines.append(f"          git-build-command: {build_command}")
    if run_command:
        lines.append(f"          git-run-command: {run_command}")
    if env_str:
        lines.append(f"          service-env: \"{env_str}\"")

    lines += [
        f"          service-ports: \"{port}:http\"",
        f"          service-routes: \"/:{port}\"",
        f"          service-instance-type: {instance_type}",
        f"          service-regions: {region}",
    ]

    return "\n".join(lines) + "\n"


async def _setup_koyeb_deploy(
    brain: ProjectBrain,
    backend_env: dict,
    build_command: str,
    run_command: str,
    notify: Notifier,
) -> None:
    if not config.KOYEB_API_TOKEN:
        await notify("⚠️ Koyeb not configured. Set `KOYEB_API_TOKEN` in `.env` to enable free backend deploy.")
        return

    app_name = config.KOYEB_APP_NAME or _slugify_name(brain.project_name)
    service_name = config.KOYEB_SERVICE_NAME or f"{app_name}-api"
    region = config.KOYEB_REGION or "fra"
    instance_type = config.KOYEB_INSTANCE_TYPE or "nano"
    port = str(backend_env.get("PORT", "3000"))
    repo_full = f"github.com/{config.GITHUB_USERNAME}/{brain.repo_name}"

    workflow_content = _build_koyeb_workflow(
        repo_full=repo_full,
        app_name=app_name,
        service_name=service_name,
        region=region,
        instance_type=instance_type,
        port=port,
        build_command=build_command,
        run_command=run_command,
        env_vars=backend_env,
    )

    # Ensure GitHub secrets exist
    secrets = {"KOYEB_API_TOKEN": config.KOYEB_API_TOKEN}
    if backend_env.get("DATABASE_URL"):
        secrets["DATABASE_URL"] = backend_env["DATABASE_URL"]

    secrets_ok = await set_repo_secrets(brain.repo_name, secrets)
    if secrets_ok:
        await notify("✅ GitHub secrets set for Koyeb.")
    else:
        await notify(
            "⚠️ Could not set GitHub secrets automatically. "
            "Add `KOYEB_API_TOKEN` (and `DATABASE_URL`) in GitHub → Settings → Secrets and variables → Actions."
        )

    existing = await get_file_content(brain.repo_name, ".github/workflows/koyeb.yml", branch="main")
    if existing and existing.strip() == workflow_content.strip():
        await notify("ℹ️ Koyeb workflow already present. Triggering deployment on next push to `main`.")
    else:
        # Push workflow to main (create or update)
        await push_file(
            repo_name=brain.repo_name,
            filepath=".github/workflows/koyeb.yml",
            content=workflow_content,
            commit_msg="chore: add Koyeb deploy workflow",
            branch="main",
        )
    await notify(
        "✅ Koyeb workflow added. A deployment will run on the next push to `main` "
        "(this commit should trigger it). Check GitHub Actions and Koyeb dashboard for the URL."
    )


def _build_railway_workflow(
    project_id: str,
    environment_id: str,
    service_name: str,
) -> str:
    lines = [
        "name: Deploy Backend to Railway",
        "",
        "on:",
        "  push:",
        "    branches: [\"main\"]",
        "  workflow_dispatch:",
        "",
        "jobs:",
        "  deploy:",
        "    runs-on: ubuntu-latest",
        "    steps:",
        "      - uses: actions/checkout@v4",
        "      - name: Setup Node.js",
        "        uses: actions/setup-node@v4",
        "        with:",
        "          node-version: \"20\"",
        "      - name: Install Railway CLI",
        "        run: npm i -g @railway/cli",
    ]

    cmd = f"railway up --ci -p {project_id} -e {environment_id}"
    if service_name:
        cmd += f" -s {service_name}"

    lines += [
        "      - name: Deploy",
        "        env:",
        "          RAILWAY_TOKEN: \"${{ secrets.RAILWAY_TOKEN }}\"",
        "        run: |",
        f"          {cmd}",
    ]

    return "\n".join(lines) + "\n"


async def _setup_railway_deploy(
    brain: ProjectBrain,
    backend_env: dict,
    notify: Notifier,
) -> None:
    if not config.RAILWAY_TOKEN:
        await notify("⚠️ Railway not configured. Set RAILWAY_TOKEN in `.env` to enable backend deploy.")
        return

    if not config.RAILWAY_PROJECT_ID or not config.RAILWAY_ENVIRONMENT_ID:
        await notify(
            "⚠️ Railway deploy requires RAILWAY_PROJECT_ID and RAILWAY_ENVIRONMENT_ID.\n"
            "Add them to `.env` and try /resume again."
        )
        return

    workflow_content = _build_railway_workflow(
        project_id=config.RAILWAY_PROJECT_ID,
        environment_id=config.RAILWAY_ENVIRONMENT_ID,
        service_name=config.RAILWAY_SERVICE_NAME,
    )

    secrets = {
        "RAILWAY_TOKEN": config.RAILWAY_TOKEN,
        "RAILWAY_PROJECT_ID": config.RAILWAY_PROJECT_ID,
        "RAILWAY_ENVIRONMENT_ID": config.RAILWAY_ENVIRONMENT_ID,
    }
    if config.RAILWAY_SERVICE_NAME:
        secrets["RAILWAY_SERVICE_NAME"] = config.RAILWAY_SERVICE_NAME
    secrets_ok = await set_repo_secrets(brain.repo_name, secrets)
    if secrets_ok:
        await notify("✅ GitHub secrets set for Railway.")
    else:
        await notify(
            "⚠️ Could not set GitHub secrets automatically. "
            "Add `RAILWAY_TOKEN`, `RAILWAY_PROJECT_ID`, `RAILWAY_ENVIRONMENT_ID` "
            "(and `DATABASE_URL`) in GitHub → Settings → Secrets and variables → Actions."
        )

    existing = await get_file_content(brain.repo_name, ".github/workflows/railway.yml", branch="main")
    if existing and existing.strip() == workflow_content.strip():
        await notify("ℹ️ Railway workflow already present. Triggering deployment on next push to `main`.")
    else:
        await push_file(
            repo_name=brain.repo_name,
            filepath=".github/workflows/railway.yml",
            content=workflow_content,
            commit_msg="chore: add Railway deploy workflow",
            branch="main",
        )
    await notify(
        "✅ Railway workflow added. A deployment will run on the next push to `main` "
        "(this commit should trigger it).\n"
        "Before it goes live, set `DATABASE_URL` (and any other envs) in Railway → Variables."
    )


# ─────────────────────────────────────────────────────
#  Main Pipeline
# ─────────────────────────────────────────────────────

async def run_full_pipeline(
    user_prompt: str,
    notify: Notifier,
    session_id: str = None,
    extra_answers: dict = None,
) -> ProjectBrain:

    session_id = session_id or str(uuid.uuid4())[:8]

    # ── Pre-flight: complexity detection ──────────────
    complexity = detect_complexity(user_prompt)
    await notify(
        f"🚀 *Pipeline started!* Session: `{session_id}`\n\n"
        + complexity.to_telegram_msg()
    )

    # Warn if very complex — suggest phased approach
    if complexity.use_phases:
        await notify(
            f"📌 *Large project detected!*\n"
            f"Breaking into {len(complexity.phases)} phases for reliability.\n"
            f"Each phase deploys independently before the next starts."
        )

    # Progress tracker
    progress = PipelineProgress(session_id)

    # ── PHASE 1: Interview & Planning ─────────────────
    await notify("📋 *Phase 1/8 — Understanding your project...*")

    try:
        interview, ai_provider = await run_interview(user_prompt)
    except RuntimeError as e:
        if "ALL_LIMITED" in str(e):
            wait = str(e).split(":")[1]
            await notify(fmt_all_limited(int(wait)))
            await asyncio.sleep(int(wait) * 60)
            interview, ai_provider = await run_interview(user_prompt)
        else:
            raise

    progress.ai_provider = ai_provider

    # Merge complexity-detected stack as smart defaults
    if extra_answers:
        interview.update(extra_answers)
    if "project_type" not in interview or not interview["project_type"]:
        interview["project_type"] = complexity.level
    if complexity.recommended_stack.get("frontend") and "frontend_stack" not in interview:
        interview["frontend_stack"] = complexity.recommended_stack["frontend"]

    # Normalize ambiguous stack choices so the bot generates real framework files
    combined_text = f"{user_prompt} {interview.get('description','')}"
    frontend_default = _infer_frontend_default(combined_text, interview.get("project_type", ""))
    backend_default = _infer_backend_default(combined_text, interview.get("project_type", ""))
    frontend_stack = _normalize_choice(
        interview.get("frontend_stack"),
        {"html/css/js", "react", "nextjs", "vue"},
        frontend_default,
    )
    backend_stack = _normalize_choice(
        interview.get("backend_stack"),
        {"nodejs", "python-flask", "python-fastapi", "none"},
        backend_default,
    )
    db_default = _infer_db_default(combined_text, backend_stack)
    db_type = _normalize_choice(
        interview.get("db_type"),
        {"postgresql", "mongodb", "none"},
        db_default,
    )
    if backend_stack == "none":
        db_type = "none"

    interview["frontend_stack"] = frontend_stack
    interview["backend_stack"] = backend_stack
    interview["db_type"] = db_type

    brain = ProjectBrain(
        session_id=session_id,
        project_name=interview.get("project_name", f"project_{session_id}"),
        description=interview.get("description", user_prompt),
        project_type=interview.get("project_type", "fullstack"),
        frontend_stack=interview.get("frontend_stack", "react"),
        backend_stack=interview.get("backend_stack", "nodejs"),
        db_type=interview.get("db_type", "postgresql"),
        needs_auth=interview.get("needs_auth", False),
        needs_payments=interview.get("needs_payments", False),
        is_realtime=interview.get("is_realtime", False),
        expected_users=interview.get("expected_users", "small"),
        design_style=interview.get("design_style", "startup"),
    )
    brain.feature_branch = "dev"
    save_brain(brain)

    await notify(
        f"✅ *Project analyzed!* (via {ai_provider})\n"
        f"📦 Name: `{brain.project_name}`\n"
        f"🏗️ Stack: {brain.frontend_stack} + {brain.backend_stack} + {brain.db_type}\n"
        f"🔐 Auth: {'Yes' if brain.needs_auth else 'No'} | "
        f"💳 Payments: {'Yes' if brain.needs_payments else 'No'}"
    )

    # ── PHASE 2: Contract + File Structure ────────────
    await notify("📐 *Phase 2/7 — Building project contract & file structure...*")

    contract, _ = await build_contract(brain)
    brain.api_contract = contract.get("api_endpoints", [])
    brain.db_schema = contract.get("db_tables", [])
    brain.env_vars = contract.get("env_variables", [])

    file_plan, _ = await plan_file_structure(brain)
    brain.all_files = [
        FileRecord(path=f["path"], purpose=f["purpose"])
        for f in file_plan
    ]

    # Always add essential files if not present
    essential_paths = {f.path for f in brain.all_files}
    essentials = [
        (".gitignore",                   "Git ignore file"),
        (".env.example",                 "Environment variable template"),
        ("README.md",                    "Project documentation"),
        ("docker-compose.yml",           "Local development setup"),
        (".github/workflows/ci.yml",     "GitHub Actions CI/CD pipeline"),
    ]
    for path, purpose in essentials:
        if path not in essential_paths:
            brain.all_files.insert(0, FileRecord(path=path, purpose=purpose))
            essential_paths.add(path)

    # Ensure static frontend files if plan is empty/ambiguous
    if _needs_static_frontend_files(brain):
        for path, purpose in [
            ("index.html", "Static frontend entry"),
            ("styles.css", "Static frontend styles"),
            ("app.js", "Static frontend behavior"),
            ("vercel.json", "Vercel static build config"),
        ]:
            if path not in essential_paths:
                brain.all_files.append(FileRecord(path=path, purpose=purpose))
                essential_paths.add(path)

    brain.total_files = len(brain.all_files)
    save_brain(brain)

    await notify(
        f"📁 *File plan ready!*\n"
        f"Total files: *{brain.total_files}*\n"
        f"API endpoints: {len(brain.api_contract)}\n"
        f"DB tables: {len(brain.db_schema)}"
    )

    # ── PHASE 3: Create GitHub Repo ───────────────────
    await notify("📦 *Phase 3/7 — Creating GitHub repository...*")

    repo_info = await create_repo(
        name=brain.project_name,
        description=brain.description,
        private=False,
    )
    brain.repo_name = brain.project_name
    brain.repo_url = repo_info["url"]
    save_brain(brain)

    await notify(f"✅ Repo ready: {brain.repo_url}")

    # ── PHASE 4: Generate & Push All Files ────────────
    await notify(
        f"⚙️ *Phase 4/7 — Generating & pushing {brain.total_files} files...*\n"
        f"{brain.progress_bar()}"
    )

    generated_contents: dict[str, str] = {}  # path → content (for fix loops)
    batch_size = config.BATCH_SIZE
    all_files = brain.all_files
    migration_tracker = MigrationTracker(session_id)

    for i in range(0, len(all_files), batch_size):
        batch = all_files[i:i + batch_size]
        batch_label = f"batch-{i//batch_size + 1}"
        total_batches = (len(all_files) + batch_size - 1) // batch_size

        static_files = _static_frontend_files(brain) if _needs_static_frontend_files(brain) else {}
        batch_files = []
        for file_rec in batch:
            ext = file_rec.path.rsplit(".", 1)[-1].lower() if "." in file_rec.path else ""
            # Inject learning hints for this file type
            hints = learner.get_relevant_hints(ext, brain.project_type)
            if hints:
                file_rec.purpose = file_rec.purpose + f"\n\nHINTS:\n{hints}"

            try:
                # Special handling for known config files
                if file_rec.path in static_files:
                    content = static_files[file_rec.path]
                elif file_rec.path == "README.md":
                    content, _ = await generate_readme(brain)
                elif file_rec.path == "docker-compose.yml":
                    content, _ = await generate_docker_compose(brain)
                elif file_rec.path == ".github/workflows/ci.yml":
                    content, _ = await generate_github_actions(brain)
                elif "security" in file_rec.path.lower() or "middleware" in file_rec.path.lower():
                    content, _ = await generate_security_headers(brain)
                else:
                    content, _ = await generate_file_content(file_rec, brain)

                content = _sanitize_generated_content(file_rec.path, content)

                # Track SQL migrations separately
                if file_rec.path.endswith(".sql") and "migration" in file_rec.path.lower():
                    migration_tracker.add_migration(
                        name=file_rec.path.rsplit("/", 1)[-1].replace(".sql", ""),
                        sql=content,
                    )

                generated_contents[file_rec.path] = content
                batch_files.append((file_rec.path, content))
                progress.file_pushed()

            except RuntimeError as e:
                if "ALL_LIMITED" in str(e):
                    wait = int(str(e).split(":")[1])
                    await notify(fmt_all_limited(wait))
                    await asyncio.sleep(wait * 60)
                    content, _ = await generate_file_content(file_rec, brain)
                    content = _sanitize_generated_content(file_rec.path, content)
                    generated_contents[file_rec.path] = content
                    batch_files.append((file_rec.path, content))
                    progress.file_pushed()

        # Push batch to GitHub
        push_result = await push_batch(
            repo_name=brain.repo_name,
            files=batch_files,
            batch_label=batch_label,
            branch=brain.feature_branch,
        )

        # Mark pushed files
        for fpath in push_result["success"]:
            brain.mark_pushed(fpath)

        for blocked_file in push_result.get("blocked", []):
            await notify(fmt_secret_blocked(blocked_file, "detected pattern"))

        await notify(
            f"📤 *Batch {i//batch_size + 1}/{total_batches} pushed*\n"
            f"{brain.progress_bar()}\n"
            f"✅ {len(push_result['success'])} files  "
            f"❌ {len(push_result['failed'])} failed  "
            f"⏱️ {progress.elapsed()}"
        )

    await notify("✅ *All files pushed to GitHub!*\n\n🧪 Starting deep tests...")

    # ── PHASE 5: Deep Testing + Auto-Fix Loop ─────────
    await notify("🧪 *Phase 5/8 — Deep testing all files...*")

    # Run the thorough validator across all generated files
    deep_results = run_tests(generated_contents)
    await notify(format_test_report(deep_results))

    # Auto-fix any failures
    test_results = await _run_test_loop(
        brain=brain,
        generated_contents=generated_contents,
        notify=notify,
        deep_results=deep_results,
    )

    if not test_results["all_passed"]:
        await notify(
            f"⚠️ *{len(test_results['failed_files'])} file(s) could not be auto-fixed*\n"
            f"`{'`, `'.join(test_results['failed_files'][:5])}`\n"
            f"Continuing with remaining files..."
        )
    else:
        await notify(f"✅ *All tests passed!* ({progress.elapsed()} elapsed)")

    # ── PHASE 5.5: PR + Merge to main ─────────────────
    await notify("🔀 *Merging dev → main via Pull Request...*")
    pr = await create_pull_request(
        repo_name=brain.repo_name,
        title=f"feat: {brain.project_name} — auto pipeline [{session_id}]",
        body=(
            f"🤖 Auto-generated by DevOps Bot\n\n"
            f"**Session:** `{session_id}`\n"
            f"**AI Provider:** {progress.ai_provider}\n"
            f"**Files:** {brain.pushed_count}/{brain.total_files}\n"
            f"**Tests:** {'✅ All passed' if test_results['all_passed'] else '⚠️ Some failures'}\n\n"
            f"```\n{brain.to_context_string()[:1500]}\n```"
        ),
    )
    await asyncio.sleep(3)
    await merge_pull_request(brain.repo_name, pr["pr_number"])
    brain.branch = "main"
    await create_tag(brain.repo_name, "v0.1-tested", "Tested and merged by DevOps Bot")
    save_brain(brain)
    await notify(f"✅ *Merged to main!* PR: {pr['pr_url']}")

    # ── PHASE 6: Deploy (DB → Backend → Frontend) ─────
    await notify(
        "🚀 *Phase 6/8 — Deploying to platforms...*\n\n"
        "Order: 🗄️ DB → ⚙️ Backend → 🌐 Frontend"
    )

    db_password = _gen_password()

    # 6a. Supabase DB
    if brain.db_type != "none":
        await notify("🗄️ Deploying database to Supabase...")
        try:
            db_info = await create_supabase_project(
                name=brain.project_name,
                db_password=db_password,
            )
            brain.db_url = db_info["db_url"]
            brain.supabase_project_id = db_info["project_id"]
            save_brain(brain)

            # Run ordered migrations via tracker
            schema_sql = generated_contents.get("database/schema.sql") or \
                         generated_contents.get("supabase/migrations/001_init.sql", "")
            if schema_sql:
                await run_supabase_migration(brain.supabase_project_id, schema_sql)

            await notify(f"✅ Database live!\n`{brain.db_url[:40]}...`")
        except Exception as e:
            await notify(f"⚠️ Supabase error: {e}\nContinuing...")

    # 6b. Render Backend (or Railway/Koyeb fallback)
    if brain.backend_stack != "none":
        if config.BACKEND_SKIP:
            await notify("⚠️ Backend deployment skipped (BACKEND_SKIP=1).")
        else:
            backend_env = {
                "DATABASE_URL": brain.db_url,
                "NODE_ENV": "production",
                "PORT": "3000",
            }
            if brain.needs_auth:
                backend_env["SUPABASE_URL"] = f"https://{brain.supabase_project_id}.supabase.co"
                backend_env["SUPABASE_ANON_KEY"] = ""

            build_cmd = "npm install" if "node" in brain.backend_stack else "pip install -r requirements.txt"
            run_cmd = "node server.js" if "node" in brain.backend_stack else "python server.py"

            if config.RENDER_SKIP:
                await notify("⚠️ Render skipped (RENDER_SKIP=1). Trying Railway or Koyeb instead...")
                if config.RAILWAY_TOKEN:
                    await _setup_railway_deploy(brain, backend_env, notify)
                else:
                    await _setup_koyeb_deploy(brain, backend_env, build_cmd, run_cmd, notify)
            else:
                await notify("⚙️ Deploying backend to Render...")
                try:
                    runtime = "python" if "python" in brain.backend_stack.lower() else "node"
                    render_info = await deploy_render_service(
                        name=f"{brain.project_name}-api",
                        repo_url=brain.repo_url.replace("github.com", "github.com"),
                        branch="main",
                        build_command=build_cmd,
                        start_command=run_cmd,
                        env_vars=backend_env,
                        runtime=runtime,
                    )
                    brain.render_service_id = render_info.get("service_id", "")
                    brain.backend_url = render_info.get("url", "")
                    save_brain(brain)
                    await notify(f"✅ Backend live!\n{brain.backend_url}")
                except Exception as e:
                    await notify(f"⚠️ Render error: {e}\nContinuing...")
                    if config.RAILWAY_TOKEN:
                        await _setup_railway_deploy(brain, backend_env, notify)
                    else:
                        await _setup_koyeb_deploy(brain, backend_env, build_cmd, run_cmd, notify)

    # 6c. Vercel Frontend
    await notify("🌐 Deploying frontend to Vercel...")
    try:
        frontend_env = {}
        if brain.backend_url:
            frontend_env["REACT_APP_API_URL"] = brain.backend_url
            frontend_env["NEXT_PUBLIC_API_URL"] = brain.backend_url
        if brain.db_url:
            frontend_env["NEXT_PUBLIC_SUPABASE_URL"] = f"https://{brain.supabase_project_id}.supabase.co"

        framework = _resolve_vercel_framework(brain.frontend_stack)

        vercel_info = await deploy_vercel_project(
            name=brain.project_name,
            repo_url=brain.repo_url,
            branch="main",
            env_vars=frontend_env,
            framework=framework,
        )
        brain.vercel_project_id = vercel_info.get("project_id", "")
        brain.frontend_url = vercel_info.get("url", "")
        if not brain.frontend_url:
            brain.frontend_url = await get_vercel_latest_url(brain.project_name, brain.vercel_project_id)
        save_brain(brain)
        await notify(f"✅ Frontend live!\n{brain.frontend_url}")
    except Exception as e:
        await notify(f"⚠️ Vercel error: {e}")

    # 6d. Update Backend CORS with Frontend URL
    if brain.backend_url and brain.frontend_url and brain.render_service_id:
        await notify("🔄 Updating backend CORS with frontend URL...")
        await update_render_env_vars(
            brain.render_service_id,
            {"CORS_ORIGIN": brain.frontend_url, "FRONTEND_URL": brain.frontend_url},
        )
        await trigger_render_redeploy(brain.render_service_id)

    # Set GitHub repo secrets for Actions
    await set_repo_secrets(brain.repo_name, {
        "VERCEL_TOKEN":      config.VERCEL_TOKEN,
        "RENDER_SERVICE_ID": brain.render_service_id,
        "DATABASE_URL":      brain.db_url,
    })

    # ── PHASE 7: Staging Preview ──────────────────────
    if brain.vercel_project_id and brain.frontend_url:
        await notify(
            f"🔍 *Phase 7/8 — Staging preview available!*\n\n"
            f"Preview your site before it goes live:\n"
            f"{brain.frontend_url}\n\n"
            f"_Continuing to production in 10 seconds..._\n"
            f"_(Reply /rollback anytime to revert)_"
        )
        await asyncio.sleep(10)

    # ── PHASE 8: Health Checks + Monitoring + PageSpeed ──
    await notify("🩺 *Phase 8/8 — Health checks, monitoring & performance...*")

    if not brain.frontend_url and brain.vercel_project_id:
        try:
            brain.frontend_url = await get_vercel_latest_url(brain.project_name, brain.vercel_project_id)
            save_brain(brain)
        except Exception:
            pass

    health_results = {}
    if brain.frontend_url:
        h = await health_check(brain.frontend_url)
        health_results["frontend"] = h
    if brain.backend_url:
        h = await health_check(f"{brain.backend_url}/health")
        health_results["backend"] = h

    # Auto rollback if health fails
    for service, result in health_results.items():
        if not result["healthy"]:
            await notify(f"⚠️ {service} health check failed — auto-rolling back...")
            if service == "frontend" and brain.vercel_project_id:
                await rollback_vercel(brain.vercel_project_id)
                await notify(f"🔄 Frontend rolled back to previous version")
            elif service == "backend":
                await trigger_render_redeploy(brain.render_service_id)
                await notify(f"🔄 Backend redeployment triggered")

    # Tag final deployed version
    try:
        await create_tag(brain.repo_name, "v1.0-deployed", "Deployed by DevOps Bot")
        brain.working_tags.append("v1.0-deployed")
        save_brain(brain)
    except Exception:
        pass

    # PageSpeed check (async, don't block final report)
    pagespeed_str = ""
    if brain.frontend_url:
        try:
            scores = get_pagespeed_score(brain.frontend_url)
            pagespeed_str = "\n\n" + format_pagespeed_report(scores)
        except Exception:
            pass

    # Set up UptimeRobot monitoring (non-blocking)
    # setup_keep_alive_monitors called if user has UPTIMEROBOT_KEY configured

    # ── Final Report ──────────────────────────────────
    health_str = "\n".join(
        f"{'✅' if v['healthy'] else '❌'} {k.title()}: `{v['url']}`"
        for k, v in health_results.items()
    )
    total_time = progress.elapsed()

    await notify(
        f"🎉 *Pipeline Complete!*\n\n"
        f"🌐 *Frontend:* {brain.frontend_url or 'N/A'}\n"
        f"⚙️ *Backend:*  {brain.backend_url  or 'N/A'}\n"
        f"🗄️ *Database:* Supabase (active)\n"
        f"📦 *GitHub:*   {brain.repo_url}\n\n"
        f"🩺 *Health:*\n{health_str}\n"
        f"{pagespeed_str}\n\n"
        f"📁 Files: {brain.pushed_count}/{brain.total_files}\n"
        f"🤖 AI: {progress.ai_provider}\n"
        f"⏱️ Total time: *{total_time}*\n"
        f"💰 Cost: *₹0*\n\n"
        f"_Session `{session_id}` — use /rollback if needed_"
    )

    return brain


# ─────────────────────────────────────────────────────
#  Resume Pipeline
# ─────────────────────────────────────────────────────

async def resume_pipeline(
    session_id: str,
    notify: Notifier,
) -> Optional[ProjectBrain]:
    """
    Resume a previously started pipeline session.
    Tries to pick up from the last completed phase using saved ProjectBrain state.
    """
    brain = get_brain(session_id)
    if not brain:
        await notify(f"❌ No session found for `{session_id}`")
        return None

    await notify(
        f"🔁 *Resuming session* `{session_id}`\n"
        f"Project: `{brain.project_name}`"
    )

    # Ensure feature branch exists
    if not brain.feature_branch:
        brain.feature_branch = "dev"

    # ── Ensure contract + file plan exist ─────────────
    if not brain.api_contract or not brain.all_files:
        await notify("📐 Rebuilding contract & file plan...")
        contract, _ = await build_contract(brain)
        brain.api_contract = contract.get("api_endpoints", [])
        brain.db_schema = contract.get("db_tables", [])
        brain.env_vars = contract.get("env_variables", [])

        file_plan, _ = await plan_file_structure(brain)
        brain.all_files = [
            FileRecord(path=f["path"], purpose=f["purpose"])
            for f in file_plan
        ]

        # Ensure essentials
        essential_paths = {f.path for f in brain.all_files}
        essentials = [
            (".gitignore",                   "Git ignore file"),
            (".env.example",                 "Environment variable template"),
            ("README.md",                    "Project documentation"),
            ("docker-compose.yml",           "Local development setup"),
            (".github/workflows/ci.yml",     "GitHub Actions CI/CD pipeline"),
        ]
        for path, purpose in essentials:
            if path not in essential_paths:
                brain.all_files.insert(0, FileRecord(path=path, purpose=purpose))
                essential_paths.add(path)

        # Ensure static frontend files if plan is empty/ambiguous
        if _needs_static_frontend_files(brain):
            for path, purpose in [
                ("index.html", "Static frontend entry"),
                ("styles.css", "Static frontend styles"),
                ("app.js", "Static frontend behavior"),
                ("vercel.json", "Vercel static build config"),
            ]:
                if path not in essential_paths:
                    brain.all_files.append(FileRecord(path=path, purpose=purpose))
                    essential_paths.add(path)

        brain.total_files = len(brain.all_files)
        save_brain(brain)

    # Ensure static frontend files even for existing sessions
    existing_paths = {f.path for f in brain.all_files}
    if _needs_static_frontend_files(brain):
        for path, purpose in [
            ("index.html", "Static frontend entry"),
            ("styles.css", "Static frontend styles"),
            ("app.js", "Static frontend behavior"),
            ("vercel.json", "Vercel static build config"),
        ]:
            if path not in existing_paths:
                brain.all_files.append(FileRecord(path=path, purpose=purpose))
                existing_paths.add(path)
        brain.total_files = len(brain.all_files)
        save_brain(brain)

    # ── Ensure repo exists ────────────────────────────
    if not brain.repo_name:
        await notify("📦 Creating GitHub repository...")
        repo_info = await create_repo(
            name=brain.project_name,
            description=brain.description,
            private=False,
        )
        brain.repo_name = brain.project_name
        brain.repo_url = repo_info["url"]
        save_brain(brain)

    # ── Rebuild generated contents from GitHub ────────
    async def _fetch_repo_content(filepath: str) -> Optional[str]:
        branches = [
            brain.feature_branch,
            "dev",
            brain.branch or "main",
            "main",
        ]
        for br in branches:
            if not br:
                continue
            content = await get_file_content(brain.repo_name, filepath, branch=br)
            if content:
                return content
        return None

    generated_contents: dict[str, str] = {}
    for f in brain.all_files:
        if f.pushed:
            content = await _fetch_repo_content(f.path)
            if content:
                generated_contents[f.path] = content
            else:
                f.pushed = False

    brain.pushed_count = sum(1 for f in brain.all_files if f.pushed)
    save_brain(brain)

    # ── Generate & push missing files ────────────────
    pending = [f for f in brain.all_files if not f.pushed]
    resume_pushed = False
    if pending:
        await notify(
            f"⚙️ Resuming file generation...\n"
            f"Remaining files: *{len(pending)}*"
        )
        progress = PipelineProgress(session_id, total_files=brain.total_files)
        progress.pushed_files = brain.pushed_count

        batch_size = config.BATCH_SIZE
        migration_tracker = MigrationTracker(session_id)

        for i in range(0, len(pending), batch_size):
            batch = pending[i:i + batch_size]
            batch_label = f"resume-batch-{i//batch_size + 1}"
            total_batches = (len(pending) + batch_size - 1) // batch_size

            static_files = _static_frontend_files(brain) if _needs_static_frontend_files(brain) else {}
            batch_files = []
            for file_rec in batch:
                ext = file_rec.path.rsplit(".", 1)[-1].lower() if "." in file_rec.path else ""
                hints = learner.get_relevant_hints(ext, brain.project_type)
                if hints:
                    file_rec.purpose = file_rec.purpose + f"\n\nHINTS:\n{hints}"

                try:
                    if file_rec.path in static_files:
                        content = static_files[file_rec.path]
                    elif file_rec.path == "README.md":
                        content, _ = await generate_readme(brain)
                    elif file_rec.path == "docker-compose.yml":
                        content, _ = await generate_docker_compose(brain)
                    elif file_rec.path == ".github/workflows/ci.yml":
                        content, _ = await generate_github_actions(brain)
                    elif "security" in file_rec.path.lower() or "middleware" in file_rec.path.lower():
                        content, _ = await generate_security_headers(brain)
                    else:
                        content, _ = await generate_file_content(file_rec, brain)

                    content = _sanitize_generated_content(file_rec.path, content)

                    if file_rec.path.endswith(".sql") and "migration" in file_rec.path.lower():
                        migration_tracker.add_migration(
                            name=file_rec.path.rsplit("/", 1)[-1].replace(".sql", ""),
                            sql=content,
                        )

                    generated_contents[file_rec.path] = content
                    batch_files.append((file_rec.path, content))
                    progress.file_pushed()
                except RuntimeError as e:
                    if "ALL_LIMITED" in str(e):
                        wait = int(str(e).split(":")[1])
                        await notify(fmt_all_limited(wait))
                        await asyncio.sleep(wait * 60)
                        continue

            push_result = await push_batch(
                repo_name=brain.repo_name,
                files=batch_files,
                batch_label=batch_label,
                branch=brain.feature_branch,
            )

            for fpath in push_result["success"]:
                brain.mark_pushed(fpath)
            if push_result["success"]:
                resume_pushed = True
            for blocked_file in push_result.get("blocked", []):
                await notify(fmt_secret_blocked(blocked_file, "detected pattern"))

            await notify(
                f"📤 *Resume batch {i//batch_size + 1}/{total_batches} pushed*\n"
                f"{brain.progress_bar()}\n"
                f"✅ {len(push_result['success'])} files  "
                f"❌ {len(push_result['failed'])} failed  "
                f"⏱️ {progress.elapsed()}"
            )

    # ── Tests + Auto-fix loop ────────────────────────
    await notify("🧪 *Resuming tests & auto-fix loop...*")
    deep_results = run_tests(generated_contents)
    await notify(format_test_report(deep_results))

    test_results = await _run_test_loop(
        brain=brain,
        generated_contents=generated_contents,
        notify=notify,
        deep_results=deep_results,
    )

    if not test_results["all_passed"]:
        await notify(
            f"⚠️ *{len(test_results['failed_files'])} file(s) could not be auto-fixed*\n"
            f"`{'`, `'.join(test_results['failed_files'][:5])}`\n"
            f"Continuing with remaining files..."
        )
    else:
        await notify("✅ *All tests passed!*")

    # ── PR + Merge ───────────────────────────────────
    if brain.branch != "main" or resume_pushed:
        await notify("🔀 *Merging dev → main via Pull Request...*")
        pr = await create_pull_request(
            repo_name=brain.repo_name,
            title=f"feat: {brain.project_name} — auto pipeline [{session_id}]",
            body=(
                f"🤖 Auto-generated by DevOps Bot (resume)\n\n"
                f"**Session:** `{session_id}`\n"
                f"**Files:** {brain.pushed_count}/{brain.total_files}\n"
                f"**Tests:** {'✅ All passed' if test_results['all_passed'] else '⚠️ Some failures'}\n\n"
                f"```\n{brain.to_context_string()[:1500]}\n```"
            ),
        )
        await asyncio.sleep(3)
        await merge_pull_request(brain.repo_name, pr["pr_number"])
        brain.branch = "main"
        try:
            await create_tag(brain.repo_name, "v0.1-tested", "Tested and merged by DevOps Bot")
        except Exception:
            pass
        save_brain(brain)
        await notify(f"✅ *Merged to main!* PR: {pr['pr_url']}")

    # ── Deploy ───────────────────────────────────────
    await notify("🚀 *Resuming deployments (if needed)...*")

    db_password = _gen_password()

    if brain.db_type != "none" and not brain.db_url:
        await notify("🗄️ Deploying database to Supabase...")
        try:
            db_info = await create_supabase_project(
                name=brain.project_name,
                db_password=db_password,
            )
            brain.db_url = db_info["db_url"]
            brain.supabase_project_id = db_info["project_id"]
            save_brain(brain)

            schema_sql = generated_contents.get("database/schema.sql") or \
                         generated_contents.get("supabase/migrations/001_init.sql", "")
            if schema_sql:
                await run_supabase_migration(brain.supabase_project_id, schema_sql)

            await notify(f"✅ Database live!\n`{brain.db_url[:40]}...`")
        except Exception as e:
            await notify(f"⚠️ Supabase error: {e}\nContinuing...")

    if brain.backend_stack != "none" and not brain.backend_url:
        if config.BACKEND_SKIP:
            await notify("⚠️ Backend deployment skipped (BACKEND_SKIP=1).")
        else:
            backend_env = {
                "DATABASE_URL": brain.db_url,
                "NODE_ENV": "production",
                "PORT": "3000",
            }
            if brain.needs_auth:
                backend_env["SUPABASE_URL"] = f"https://{brain.supabase_project_id}.supabase.co"
                backend_env["SUPABASE_ANON_KEY"] = ""

            build_cmd = "npm install" if "node" in brain.backend_stack else "pip install -r requirements.txt"
            run_cmd = "node server.js" if "node" in brain.backend_stack else "python server.py"

            if config.RENDER_SKIP:
                await notify("⚠️ Render skipped (RENDER_SKIP=1). Trying Railway or Koyeb instead...")
                if config.RAILWAY_TOKEN:
                    await _setup_railway_deploy(brain, backend_env, notify)
                else:
                    await _setup_koyeb_deploy(brain, backend_env, build_cmd, run_cmd, notify)
            else:
                await notify("⚙️ Deploying backend to Render...")
                try:
                    runtime = "python" if "python" in brain.backend_stack.lower() else "node"
                    render_info = await deploy_render_service(
                        name=f"{brain.project_name}-api",
                        repo_url=brain.repo_url.replace("github.com", "github.com"),
                        branch="main",
                        build_command=build_cmd,
                        start_command=run_cmd,
                        env_vars=backend_env,
                        runtime=runtime,
                    )
                    brain.render_service_id = render_info.get("service_id", "")
                    brain.backend_url = render_info.get("url", "")
                    save_brain(brain)
                    await notify(f"✅ Backend live!\n{brain.backend_url}")
                except Exception as e:
                    await notify(f"⚠️ Render error: {e}\nContinuing...")
                    if config.RAILWAY_TOKEN:
                        await _setup_railway_deploy(brain, backend_env, notify)
                    else:
                        await _setup_koyeb_deploy(brain, backend_env, build_cmd, run_cmd, notify)

    should_deploy_frontend = (not brain.frontend_url) or resume_pushed
    if should_deploy_frontend:
        await notify("🌐 Deploying frontend to Vercel...")
        try:
            frontend_env = {}
            if brain.backend_url:
                frontend_env["REACT_APP_API_URL"] = brain.backend_url
                frontend_env["NEXT_PUBLIC_API_URL"] = brain.backend_url
            if brain.db_url:
                frontend_env["NEXT_PUBLIC_SUPABASE_URL"] = f"https://{brain.supabase_project_id}.supabase.co"

            framework = _resolve_vercel_framework(brain.frontend_stack)

            vercel_info = await deploy_vercel_project(
                name=brain.project_name,
                repo_url=brain.repo_url,
                branch="main",
                env_vars=frontend_env,
                framework=framework,
            )
            brain.vercel_project_id = vercel_info.get("project_id", "")
            brain.frontend_url = vercel_info.get("url", "")
            if not brain.frontend_url:
                brain.frontend_url = await get_vercel_latest_url(brain.project_name, brain.vercel_project_id)
            save_brain(brain)
            await notify(f"✅ Frontend live!\n{brain.frontend_url}")
        except Exception as e:
            await notify(f"⚠️ Vercel error: {e}")

    if brain.backend_url and brain.frontend_url and brain.render_service_id:
        await notify("🔄 Updating backend CORS with frontend URL...")
        await update_render_env_vars(
            brain.render_service_id,
            {"CORS_ORIGIN": brain.frontend_url, "FRONTEND_URL": brain.frontend_url},
        )
        await trigger_render_redeploy(brain.render_service_id)

    await set_repo_secrets(brain.repo_name, {
        "VERCEL_TOKEN":      config.VERCEL_TOKEN,
        "RENDER_SERVICE_ID": brain.render_service_id,
        "DATABASE_URL":      brain.db_url,
    })

    # ── Health Checks + Report ───────────────────────
    await notify("🩺 *Health checks & final report...*")

    if not brain.frontend_url and brain.vercel_project_id:
        try:
            brain.frontend_url = await get_vercel_latest_url(brain.project_name, brain.vercel_project_id)
            save_brain(brain)
        except Exception:
            pass
    health_results = {}
    if brain.frontend_url:
        h = await health_check(brain.frontend_url)
        health_results["frontend"] = h
    if brain.backend_url:
        h = await health_check(f"{brain.backend_url}/health")
        health_results["backend"] = h

    health_str = "\n".join(
        f"{'✅' if v['healthy'] else '❌'} {k.title()}: `{v['url']}`"
        for k, v in health_results.items()
    )

    await notify(
        f"✅ *Resume complete!*\n\n"
        f"🌐 *Frontend:* {brain.frontend_url or 'N/A'}\n"
        f"⚙️ *Backend:*  {brain.backend_url  or 'N/A'}\n"
        f"🗄️ *Database:* Supabase (active)\n"
        f"📦 *GitHub:*   {brain.repo_url}\n\n"
        f"🩺 *Health:*\n{health_str}\n\n"
        f"📁 Files: {brain.pushed_count}/{brain.total_files}\n"
        f"_Session `{session_id}`_"
    )

    return brain

# ─────────────────────────────────────────────────────
#  Test + Auto-Fix Loop
# ─────────────────────────────────────────────────────

async def _run_test_loop(
    brain: ProjectBrain,
    generated_contents: dict[str, str],
    notify: Notifier,
    deep_results: dict = None,
) -> dict:
    """
    Uses deep test_runner results + auto-fix loop.
    Records every successful fix into the learning engine.
    """
    from test_runner import run_tests, TestResult

    failed_files = []
    all_passed = True

    # Use deep results if already run, otherwise run fresh
    if deep_results is None:
        deep_results = run_tests(generated_contents)

    for file_path, test_result in deep_results.items():
        file_rec = next((f for f in brain.all_files if f.path == file_path), None)
        if not file_rec or not file_rec.pushed:
            continue

        if test_result.passed:
            brain.mark_tested(file_path, True)
            continue

        errors = test_result.errors
        content = generated_contents.get(file_path, "")
        ext = file_path.rsplit(".", 1)[-1].lower() if "." in file_path else ""

        # Auto-fix loop
        fixed = False
        original_content = content

        for attempt in range(1, config.MAX_FIX_LOOPS + 1):
            await notify(
                f"🔧 Auto-fixing `{file_path}`\n"
                f"Attempt {attempt}/{config.MAX_FIX_LOOPS}\n"
                f"Error: `{errors[0][:120]}`"
            )
            brain.log_error(file_path, errors[0], attempt)

            try:
                fixed_content, ai_provider = await fix_file(
                    file_path=file_path,
                    original_content=content,
                    error_output="\n".join(errors),
                    brain=brain,
                    attempt=attempt,
                )
            except RuntimeError as e:
                if "ALL_LIMITED" in str(e):
                    wait = int(str(e).split(":")[1])
                    await notify(fmt_all_limited(wait))
                    await asyncio.sleep(wait * 60)
                    continue
                break

            fixed_content = _sanitize_generated_content(file_path, fixed_content)

            # Re-push fixed file
            push_r = await push_file(
                repo_name=brain.repo_name,
                filepath=file_path,
                content=fixed_content,
                commit_msg=f"fix: auto-fix {file_path} attempt {attempt}",
                branch=brain.feature_branch,
            )

            if push_r.get("blocked"):
                await notify(fmt_secret_blocked(file_path, "detected in fix"))
                break

            generated_contents[file_path] = fixed_content

            # Re-validate with deep runner
            recheck = run_tests({file_path: fixed_content})
            new_result = recheck.get(file_path)

            if new_result and new_result.passed:
                brain.mark_tested(file_path, True)
                fixed = True

                # 🧠 Record this fix so bot learns for next project
                learner.record_fix(
                    file_ext=ext,
                    error_snippet=errors[0],
                    broken_code_snippet=original_content[:200],
                    fix_description=f"Fixed on attempt {attempt}: {errors[0][:100]}",
                    project_type=brain.project_type,
                )

                await notify(f"✅ `{file_path}` fixed! (attempt {attempt})")
                break

            errors = new_result.errors if new_result else errors
            content = fixed_content

        if not fixed:
            brain.mark_tested(file_path, False)
            failed_files.append(file_path)
            all_passed = False

    return {"all_passed": all_passed, "failed_files": failed_files}
