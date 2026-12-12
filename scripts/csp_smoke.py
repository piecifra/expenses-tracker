#!/usr/bin/env python3
"""Built-app security smoke test: CSP, login, charts and the offline queue.

The backend unit tests cover the header values. This script proves the policy does
not break the real Vite build: it starts the app against `backend/static`, logs in,
adds an expense, adds one while the browser is offline, reconnects, and renders an
ECharts dashboard. Any CSP violation, page error or console "Refused to" message
fails the run.

Requirements:
  * the frontend has been built into backend/static (`npm run build` in frontend/)
  * Playwright for Python with Chromium installed

Usage:
  python3 scripts/csp_smoke.py [--screenshot-dir DIR] [--headed]

On this machine the bundled Playwright driver needs libatomic from ~/.local/lib:
  LD_LIBRARY_PATH=$HOME/.local/lib python3 scripts/csp_smoke.py
"""
from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_for_health(url: str, proc: subprocess.Popen, log_path: Path, timeout: float = 30) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        try:
            with urllib.request.urlopen(url + "/api/health", timeout=1) as response:
                if response.status == 200:
                    return
        except OSError:
            pass
        time.sleep(0.2)
    tail = log_path.read_text(errors="replace")[-4000:] if log_path.exists() else "(no log)"
    raise RuntimeError(f"server did not become healthy at {url}\n--- server log ---\n{tail}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--static-dir", type=Path, default=BACKEND / "static")
    parser.add_argument("--screenshot-dir", type=Path, default=None)
    parser.add_argument("--headed", action="store_true")
    args = parser.parse_args()

    if not (args.static_dir / "index.html").is_file():
        print(f"error: no built frontend at {args.static_dir} (run `npm run build` in frontend/)", file=sys.stderr)
        return 2
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("error: Playwright for Python is not installed (pip install playwright)", file=sys.stderr)
        return 2

    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    data_dir = Path(tempfile.mkdtemp(prefix="expenses-csp-smoke-"))
    server_log = data_dir / "server.log"
    password = "smoke-password"
    env = os.environ.copy()
    env.update({
        "DATA_DIR": str(data_dir),
        "DB_PATH": str(data_dir / "expenses.db"),
        "GAS_DB_PATH": str(data_dir / "gas.db"),
        "STATIC_DIR": str(args.static_dir.resolve()),
        "APP_PASSWORD": password,
        "FX_ENABLED": "0",
        "BACKGROUND_TASKS": "0",
        "TZ": "UTC",
    })
    cmd = [
        sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port),
        "--proxy-headers", "--forwarded-allow-ips", "*", "--no-server-header",
    ]
    log_handle = server_log.open("w")
    proc = subprocess.Popen(cmd, cwd=BACKEND, env=env, stdout=log_handle, stderr=subprocess.STDOUT)

    violations: list[dict] = []
    page_errors: list[str] = []
    refused: list[str] = []
    checks: list[str] = []

    try:
        _wait_for_health(base, proc, server_log)

        response = urllib.request.urlopen(base + "/api/health", timeout=5)
        headers = {k.lower(): v for k, v in response.headers.items()}
        assert "content-security-policy" in headers, headers
        assert "frame-ancestors 'none'" in headers["content-security-policy"]
        assert "strict-transport-security" not in headers  # this smoke runs on plain HTTP
        checks.append("security headers on the live HTTP response, no HSTS over plain HTTP")

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=not args.headed)
            context = browser.new_context(viewport={"width": 1280, "height": 900})
            page = context.new_page()
            page.add_init_script(
                """
                window.__cspViolations = [];
                document.addEventListener('securitypolicyviolation', (event) => {
                  window.__cspViolations.push({
                    directive: event.effectiveDirective,
                    blockedURI: event.blockedURI,
                    sourceFile: event.sourceFile,
                    line: event.lineNumber,
                  });
                });
                """
            )
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            page.on("console", lambda message: refused.append(message.text)
                    if "Refused to" in message.text or "Content Security Policy" in message.text else None)

            page.goto(base + "/", wait_until="networkidle")
            page.fill('input[type="password"]', password)
            page.click('button:has-text("Log in")')
            page.wait_for_selector('text=This month', timeout=15_000)
            checks.append("login page and SPA shell load under the CSP")

            page.click('a[href="#/add"]')
            page.wait_for_selector('input[aria-label="Amount"]')
            page.fill('input[aria-label="Amount"]', "12.34")
            page.fill('input[list="shop-names"]', "CSP Smoke Shop")
            page.locator("button.chip").first.click()
            page.click('form button[type="submit"]')
            page.wait_for_selector("text=Just added", timeout=10_000)
            page.wait_for_selector("text=Added CSP Smoke Shop", timeout=10_000)
            checks.append("online expense added through the SPA")

            context.set_offline(True)
            page.wait_for_function("navigator.onLine === false", timeout=5_000)
            page.fill('input[aria-label="Amount"]', "5.67")
            page.fill('input[list="shop-names"]', "CSP Offline Shop")
            page.locator("button.chip").first.click()
            page.click('form button[type="submit"]')
            page.wait_for_selector("text=Saved offline: CSP Offline Shop", timeout=10_000)
            checks.append("expense queued in localStorage while offline")

            context.set_offline(False)
            page.wait_for_function("navigator.onLine === true", timeout=5_000)
            page.wait_for_selector("text=Synced 1 offline expense", timeout=15_000)
            checks.append("offline queue flushed on reconnect")

            page.click('a[href="#/dashboard"]')
            page.wait_for_selector("canvas", timeout=20_000)
            checks.append("ECharts canvas rendered (lazy import allowed by script-src 'self')")

            violations = page.evaluate("window.__cspViolations") or []

            if args.screenshot_dir:
                args.screenshot_dir.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(args.screenshot_dir / "csp-smoke-dashboard.png"), full_page=True)
                page.click('a[href="#/"]')
                page.wait_for_selector("text=This month", timeout=10_000)
                page.screenshot(path=str(args.screenshot_dir / "csp-smoke-home.png"), full_page=True)

            browser.close()

        if page_errors:
            raise RuntimeError("page errors:\n" + "\n".join(page_errors))
        if refused:
            raise RuntimeError("CSP/console refusals:\n" + "\n".join(refused))
        if violations:
            raise RuntimeError(f"CSP violations: {violations}")

        print("PASS: built-app CSP smoke test")
        for check in checks:
            print(f"  - {check}")
        print("  - no CSP violations, page errors or 'Refused to' console messages")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        log_handle.close()
        if page_errors or refused or violations:
            print(server_log.read_text(errors="replace")[-4000:], file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
