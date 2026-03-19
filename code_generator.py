"""
Code Generator
Generates every file with full project brain context.
Handles batching, contract-first, dependency-first ordering.
"""

import json
import re
import os
from typing import Optional
from cascade import generate, generate_json
from project_brain import ProjectBrain, FileRecord, save_brain
from design import get_preset, preset_to_css_vars, fetch_images, images_to_html_context

# ─────────────────────────────────────────────────────
#  Interview & Planning
# ─────────────────────────────────────────────────────

INTERVIEW_SYSTEM = """You are a senior software architect.
Ask clarifying questions and plan projects in structured JSON."""


async def run_interview(user_prompt: str) -> tuple[dict, str]:
    """Extract project details from user's natural language prompt."""
    prompt = f"""
Analyze this project request and extract details:
"{user_prompt}"

Return ONLY this JSON (fill every field):
{{
  "project_name": "snake_case_name",
  "description": "one sentence description",
  "project_type": "landing|blog|portfolio|saas|ecommerce|fullstack|api",
  "frontend_stack": "ONE of: html/css/js OR react OR nextjs OR vue",
  "backend_stack": "ONE of: nodejs OR python-flask OR python-fastapi OR none",
  "db_type": "ONE of: postgresql OR mongodb OR none",
  "needs_auth": true/false,
  "needs_payments": true/false,
  "is_realtime": true/false,
  "expected_users": "small(<100)|medium(<10000)|large(>10000)",
  "design_style": "minimal|bold|corporate|startup|dark"
}}
"""
    return await generate_json(prompt, INTERVIEW_SYSTEM)


def _build_design_context(brain: ProjectBrain) -> str:
    preset = get_preset(brain.design_style)
    css_vars = preset_to_css_vars(preset).strip()
    query = f"{brain.project_name} {brain.description}".strip()
    images = fetch_images(query=query, count=4, access_key=os.getenv("UNSPLASH_ACCESS_KEY", ""))
    image_context = images_to_html_context(images, brain.project_name)
    return (
        "DESIGN SYSTEM:\n"
        f"{css_vars}\n"
        f"Design style: {preset.get('description','')}\n"
        f"Typography: headings use {preset.get('font_heading','')}, body uses {preset.get('font_body','')}\n"
        "Layout: strong hero, clear sections, bold hierarchy, responsive grid.\n"
        "Include CTA, features, testimonials, pricing, FAQ where relevant.\n"
        "Use gradients/shapes or subtle patterns. Avoid default-looking layouts.\n"
        f"{image_context}\n"
    )


async def plan_file_structure(brain: ProjectBrain) -> tuple[list[dict], str]:
    """Plan ALL files needed for the project."""
    prompt = f"""
{brain.to_context_string()}

Plan the COMPLETE file structure for this project.
Include EVERY file needed: frontend, backend, DB, config, tests, CI/CD.

Return ONLY this JSON:
{{
  "files": [
    {{
      "path": "relative/path/file.ext",
      "purpose": "what this file does in one sentence",
      "layer": "frontend|backend|database|config|test|cicd",
      "depends_on": ["other/file.ext"],
      "priority": 1
    }}
  ]
}}

ORDERING RULES:
- priority 1: package.json, requirements.txt, .gitignore, .env.example
- priority 2: database schema/migrations
- priority 3: backend core files
- priority 4: frontend files
- priority 5: tests
- priority 6: CI/CD, docker, config
"""
    result, provider = await generate_json(prompt)
    files = sorted(result["files"], key=lambda x: x.get("priority", 99))
    return files, provider


async def build_contract(brain: ProjectBrain) -> tuple[dict, str]:
    """Build API + DB contract that ALL files must follow."""
    prompt = f"""
{brain.to_context_string()}

Create a strict contract for this project that EVERY file must follow.

Return ONLY this JSON:
{{
  "api_endpoints": [
    {{
      "method": "GET|POST|PUT|DELETE",
      "path": "/api/...",
      "description": "what it does",
      "request_body": {{}},
      "response": {{}}
    }}
  ],
  "db_tables": [
    {{
      "name": "table_name",
      "columns": [
        {{"name": "id", "type": "uuid", "primary": true}},
        {{"name": "col", "type": "text", "nullable": false}}
      ]
    }}
  ],
  "env_variables": ["DB_URL", "JWT_SECRET", "..."],
  "frontend_routes": ["/", "/login", "/dashboard"],
  "cors_origins": ["{{FRONTEND_URL}}"]
}}
"""
    return await generate_json(prompt)


# ─────────────────────────────────────────────────────
#  File Content Generation
# ─────────────────────────────────────────────────────

async def generate_file_content(
    file_record: FileRecord,
    brain: ProjectBrain,
) -> tuple[str, str]:
    """Generate the actual content of a single file."""

    ext = file_record.path.split(".")[-1].lower()
    lang_map = {
        "js": "JavaScript", "ts": "TypeScript", "jsx": "React JSX",
        "tsx": "React TSX", "py": "Python", "html": "HTML5",
        "css": "CSS3", "sql": "SQL", "json": "JSON",
        "yml": "YAML", "yaml": "YAML", "md": "Markdown",
        "sh": "Bash", "toml": "TOML", "env": "Environment",
        "dockerfile": "Dockerfile",
    }
    lang = lang_map.get(ext, ext.upper())

    prompt = f"""
{brain.to_context_string()}

Generate the COMPLETE content for this file:
Path: {file_record.path}
Purpose: {file_record.purpose}
Language: {lang}

STRICT RULES:
1. Write COMPLETE, working code — no placeholders, no TODOs
2. Follow the API contract exactly
3. Use correct ENV variable names from the contract
4. Add proper error handling
5. Add JSDoc/docstrings for functions
6. For frontend: include loading states, error states, empty states
7. For backend: include input validation, rate limiting middleware
8. For database: use migrations format
9. Never hardcode secrets — use process.env or os.environ
10. Output ONLY the file content, no explanation, no markdown fences
"""
    path_lower = file_record.path.lower()
    is_frontend = (
        ext in {"html", "css", "jsx", "tsx"} or
        (ext in {"js", "ts"} and any(k in path_lower for k in [
            "frontend", "client", "public", "ui", "components", "pages", "app.js", "main.js"
        ]) and "server" not in path_lower and "backend" not in path_lower)
    )
    if is_frontend:
        prompt += "\n" + _build_design_context(brain)
    return await generate(prompt)


async def generate_tests(
    file_record: FileRecord,
    brain: ProjectBrain,
) -> tuple[str, str]:
    """Generate tests for a file."""
    prompt = f"""
{brain.to_context_string()}

Generate comprehensive tests for:
Path: {file_record.path}
Purpose: {file_record.purpose}

Include:
- Unit tests for every function
- Integration tests for API endpoints
- Edge cases
- Error scenarios

Output ONLY test code, no explanation.
"""
    return await generate(prompt)


async def fix_file(
    file_path: str,
    original_content: str,
    error_output: str,
    brain: ProjectBrain,
    attempt: int,
) -> tuple[str, str]:
    """Surgically fix a file given its full error context."""
    prompt = f"""
{brain.to_context_string()}

FILE THAT FAILED: {file_path}
FIX ATTEMPT: {attempt}/{5}

ORIGINAL FILE CONTENT:
{original_content}

FULL ERROR OUTPUT:
{error_output}

Analyze the error carefully and fix ONLY what's broken.
Keep all working code intact.
Output ONLY the complete fixed file content, no explanation.
"""
    system = (
        "You are an expert debugger. Analyze errors precisely and fix them "
        "surgically. Never break working code while fixing bugs."
    )
    return await generate(prompt, system)


async def generate_readme(brain: ProjectBrain) -> tuple[str, str]:
    """Generate complete README.md."""
    prompt = f"""
{brain.to_context_string()}

Generate a comprehensive README.md including:
- Project title and description
- Tech stack
- Architecture overview (text diagram)
- All API endpoints (from contract)
- ENV variables explained
- Local setup instructions (docker-compose up)
- Deploy instructions
- File structure

Output only the README.md content.
"""
    return await generate(prompt)


async def generate_docker_compose(brain: ProjectBrain) -> tuple[str, str]:
    """Generate docker-compose.yml for local development."""
    prompt = f"""
{brain.to_context_string()}

Generate a docker-compose.yml for local development that includes:
- Frontend service
- Backend service (if exists)
- Database service (PostgreSQL/MongoDB based on project)
- All proper environment variables
- Volume mounts for hot reload
- Health checks for each service
- Proper networking between services

Output ONLY the docker-compose.yml content.
"""
    return await generate(prompt)


async def generate_github_actions(brain: ProjectBrain) -> tuple[str, str]:
    """Generate .github/workflows/ci.yml"""
    prompt = f"""
{brain.to_context_string()}

Generate a .github/workflows/ci.yml that:
1. Triggers on push to main and PRs
2. Runs linting
3. Runs tests
4. Builds Docker image
5. Deploys frontend to Vercel (on main branch only)
6. Deploys backend to Render (on main branch only)
7. Uses secrets: VERCEL_TOKEN, RENDER_TOKEN, RENDER_SERVICE_ID

Output ONLY the YAML content.
"""
    return await generate(prompt)


async def generate_security_headers(brain: ProjectBrain) -> tuple[str, str]:
    """Generate security middleware/config for the backend."""
    prompt = f"""
{brain.to_context_string()}

Generate a security middleware file for the backend ({brain.backend_stack}) that includes:
- Rate limiting (100 requests/minute per IP)
- CORS configuration (allow only frontend URL)
- XSS protection headers
- SQL injection prevention helpers
- Input sanitization utilities
- Helmet-style security headers

Output ONLY the code, no explanation.
"""
    return await generate(prompt)
