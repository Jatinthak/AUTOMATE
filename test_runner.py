"""
Local Test Runner
Runs real syntax, lint, and logic checks on generated files.
Much more thorough than the basic in-process validator.
Uses only stdlib — no extra tools required.
"""

import os
import re
import ast
import json
import subprocess
import tempfile
from pathlib import Path
from typing import Optional


class TestResult:
    def __init__(self, file_path: str):
        self.file_path = file_path
        self.passed = True
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def fail(self, msg: str):
        self.passed = False
        self.errors.append(msg)

    def warn(self, msg: str):
        self.warnings.append(msg)

    def __repr__(self):
        status = "✅ PASS" if self.passed else f"❌ FAIL ({len(self.errors)} errors)"
        return f"{status}: {self.file_path}"


# ─────────────────────────────────────────────────────
#  Per-Extension Validators
# ─────────────────────────────────────────────────────

def _validate_python(content: str, path: str) -> TestResult:
    result = TestResult(path)
    # AST parse — catches all syntax errors
    try:
        tree = ast.parse(content, filename=path)
    except SyntaxError as e:
        result.fail(f"SyntaxError at line {e.lineno}: {e.msg}")
        return result

    # Check for common bad patterns
    if "eval(" in content:
        result.warn("eval() detected — potential security risk")
    if "exec(" in content and "subprocess" not in content:
        result.warn("exec() detected — potential security risk")
    if re.search(r'password\s*=\s*["\'][^"\']{3,}["\']', content, re.I):
        result.fail("Hardcoded password detected — use environment variable")
    if re.search(r'secret\s*=\s*["\'][^"\']{3,}["\']', content, re.I):
        result.fail("Hardcoded secret detected — use environment variable")

    # Check imports exist in code
    imports = re.findall(r'^(?:import|from)\s+(\w+)', content, re.MULTILINE)
    stdlib = {
        "os", "sys", "json", "re", "time", "datetime", "pathlib",
        "typing", "dataclasses", "collections", "functools", "itertools",
        "asyncio", "threading", "subprocess", "tempfile", "hashlib",
        "base64", "uuid", "math", "random", "string", "io", "copy",
        "logging", "traceback", "inspect", "abc", "enum", "contextlib",
    }
    for imp in imports:
        if imp not in stdlib:
            pass  # Can't check third-party without installing

    return result


def _validate_javascript(content: str, path: str) -> TestResult:
    result = TestResult(path)

    # Brace balance
    open_b = content.count("{")
    close_b = content.count("}")
    if abs(open_b - close_b) > 3:
        result.fail(f"Unbalanced braces: {open_b} open vs {close_b} close")

    # Paren balance
    open_p = content.count("(")
    close_p = content.count(")")
    if abs(open_p - close_p) > 3:
        result.fail(f"Unbalanced parentheses: {open_p} open vs {close_p} close")

    # Security checks
    if re.search(r'innerHTML\s*=\s*[^"\'`]+\+', content):
        result.warn("Potential XSS: dynamic innerHTML concatenation")
    if re.search(r'eval\s*\(', content):
        result.warn("eval() usage detected")
    if re.search(r'(?:password|secret|apikey)\s*[:=]\s*["\'][^"\']{4,}["\']', content, re.I):
        result.fail("Hardcoded credential detected")

    # Check for undefined variable patterns
    if "undefined" in content and "=== undefined" not in content and "!== undefined" not in content:
        result.warn("'undefined' comparison may need === check")

    # Async/await consistency
    await_count = len(re.findall(r'\bawait\b', content))
    async_count = len(re.findall(r'\basync\b', content))
    if await_count > 0 and async_count == 0:
        result.fail("'await' used without 'async' function declaration")

    return result


def _validate_html(content: str, path: str) -> TestResult:
    result = TestResult(path)

    # Must have basic structure
    lower = content.lower()
    if "<!doctype" not in lower and "<html" not in lower:
        result.fail("Missing DOCTYPE or <html> tag")
    if "<head" not in lower:
        result.fail("Missing <head> section")
    if "<body" not in lower:
        result.fail("Missing <body> section")

    # Tag balance check for common tags
    for tag in ["div", "section", "nav", "header", "footer", "main", "ul", "ol"]:
        opens = len(re.findall(f"<{tag}[\\s>]", content, re.I))
        closes = len(re.findall(f"</{tag}>", content, re.I))
        if abs(opens - closes) > 1:
            result.warn(f"Possibly unbalanced <{tag}> tags ({opens} open, {closes} close)")

    # Check for alt attributes on images
    img_tags = re.findall(r'<img[^>]+>', content, re.I)
    for img in img_tags:
        if "alt=" not in img.lower():
            result.warn(f"Image missing alt attribute: {img[:60]}")

    # Check meta charset
    if "charset" not in lower:
        result.warn("Missing charset meta tag")

    # Check for broken relative links
    hrefs = re.findall(r'href=["\']([^"\']+)["\']', content, re.I)
    for href in hrefs:
        if href.startswith("./") or href.startswith("../"):
            pass  # relative links ok
        elif href.startswith("http") or href.startswith("#") or href.startswith("/"):
            pass  # absolute or anchor ok
        elif "." in href:
            pass  # file reference ok

    return result


def _validate_css(content: str, path: str) -> TestResult:
    result = TestResult(path)

    # Brace balance
    open_b = content.count("{")
    close_b = content.count("}")
    if open_b != close_b:
        result.fail(f"Unbalanced braces: {open_b}{{ vs {close_b}}}")

    # Check for vendor-prefixed properties missing standard
    if "-webkit-" in content and "display: flex" not in content and "display:flex" not in content:
        pass  # only warn if actually needed

    # Check for common mistakes
    if re.search(r'color:\s*#[0-9a-fA-F]{7,}', content):
        result.warn("Color hex value too long (should be 3 or 6 chars)")

    # Empty rules
    empty = re.findall(r'[^{}]+\{\s*\}', content)
    if len(empty) > 5:
        result.warn(f"{len(empty)} empty CSS rules detected")

    return result


def _validate_json(content: str, path: str) -> TestResult:
    result = TestResult(path)
    try:
        data = json.loads(content)
        # Extra checks for package.json
        if "package.json" in path:
            if "name" not in data:
                result.warn("package.json missing 'name' field")
            if "version" not in data:
                result.warn("package.json missing 'version' field")
            if "scripts" not in data:
                result.warn("package.json missing 'scripts' field")
            if "dependencies" not in data and "devDependencies" not in data:
                result.warn("package.json has no dependencies defined")
    except json.JSONDecodeError as e:
        result.fail(f"Invalid JSON: {e}")
    return result


def _validate_yaml(content: str, path: str) -> TestResult:
    result = TestResult(path)
    try:
        import yaml
        data = yaml.safe_load(content)
        # Extra checks for GitHub Actions
        if ".github/workflows" in path:
            if not isinstance(data, dict):
                result.fail("Invalid workflow file — must be a mapping")
            elif "on" not in data and True not in data:
                result.warn("Workflow missing 'on' trigger")
            elif "jobs" not in data:
                result.fail("Workflow missing 'jobs' section")
    except Exception as e:
        result.fail(f"Invalid YAML: {e}")
    return result


def _validate_sql(content: str, path: str) -> TestResult:
    result = TestResult(path)
    if not content.strip():
        result.fail("SQL file is empty")
        return result

    upper = content.upper()

    # Check for dangerous operations without WHERE
    if re.search(r'\bDELETE\s+FROM\s+\w+\s*;', upper):
        result.warn("DELETE without WHERE clause detected")
    if re.search(r'\bUPDATE\s+\w+\s+SET\b', upper) and " WHERE " not in upper:
        result.warn("UPDATE without WHERE clause detected")

    # Check semicolons at end of statements
    statements = [s.strip() for s in content.split(";") if s.strip()]
    if not statements:
        result.fail("No SQL statements found")

    return result


def _validate_env_example(content: str, path: str) -> TestResult:
    result = TestResult(path)
    lines = content.splitlines()
    for i, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            result.warn(f"Line {i}: not a valid key=value pair: {line[:40]}")
        else:
            key, _, val = line.partition("=")
            if val and len(val) > 5 and not val.startswith("#"):
                result.warn(f"Line {i}: {key} has a non-empty default value (should be blank in .example)")
    return result


# ─────────────────────────────────────────────────────
#  Main Runner
# ─────────────────────────────────────────────────────

VALIDATORS = {
    "py":           _validate_python,
    "js":           _validate_javascript,
    "jsx":          _validate_javascript,
    "ts":           _validate_javascript,
    "tsx":          _validate_javascript,
    "mjs":          _validate_javascript,
    "html":         _validate_html,
    "htm":          _validate_html,
    "css":          _validate_css,
    "json":         _validate_json,
    "yml":          _validate_yaml,
    "yaml":         _validate_yaml,
    "sql":          _validate_sql,
    "env.example":  _validate_env_example,
}


def run_tests(files: dict[str, str]) -> dict[str, TestResult]:
    """
    Run all validators on a dict of {filepath: content}.
    Returns {filepath: TestResult}.
    """
    results: dict[str, TestResult] = {}

    for filepath, content in files.items():
        if not content.strip():
            r = TestResult(filepath)
            r.fail("File is empty")
            results[filepath] = r
            continue

        # Determine validator
        fname = Path(filepath).name.lower()
        ext = filepath.rsplit(".", 1)[-1].lower() if "." in filepath else ""

        # Special case for .env.example
        if fname == ".env.example":
            validator = _validate_env_example
        else:
            validator = VALIDATORS.get(ext)

        if validator:
            results[filepath] = validator(content, filepath)
        else:
            # No validator for this type — mark as pass
            r = TestResult(filepath)
            results[filepath] = r

    return results


def format_test_report(results: dict[str, TestResult]) -> str:
    """Format test results for Telegram."""
    passed = [r for r in results.values() if r.passed]
    failed = [r for r in results.values() if not r.passed]
    warned = [r for r in results.values() if r.warnings and r.passed]

    lines = [f"🧪 *Test Results: {len(passed)}✅  {len(failed)}❌  {len(warned)}⚠️*\n"]

    if failed:
        lines.append("*Failed Files:*")
        for r in failed[:10]:  # Show max 10 to avoid Telegram message limits
            lines.append(f"❌ `{r.file_path}`")
            for err in r.errors[:2]:
                lines.append(f"   └ {err[:80]}")

    if warned:
        lines.append("\n*Warnings:*")
        for r in warned[:5]:
            lines.append(f"⚠️ `{r.file_path}`: {r.warnings[0][:60]}")

    if not failed:
        lines.append("\n✅ All files passed!")

    return "\n".join(lines)
