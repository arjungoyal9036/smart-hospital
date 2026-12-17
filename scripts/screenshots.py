"""Capture screenshots of every workspace and of the six monitoring dashboards (submission evidence).

    pip install playwright            # uses the installed Chrome (channel="chrome"); no browser download
    python scripts/screenshots.py     # -> docs/screenshots/*.png, prints any browser console errors

Requires the platform to be running (python scripts/run_local.py)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = os.getenv("SH_GATEWAY", "http://127.0.0.1:8000")
OUT = Path(__file__).resolve().parents[1] / "docs" / "screenshots"
SHOTS = {
    "patient": ["assistant", "appointments", "results", "bills", "inbox", "prefs"],
    "reception": ["desk"],
    "nurse": ["triage", "beds", "encounters"],
    "doctor": ["worklist", "critical", "approvals", "inpatients"],
    "lab": ["orders"],
    "pharmacist": ["queue", "stock"],
    "billing": ["billing", "claims"],
    "admin": ["brief", "clinical", "agents"],
}
SRE_TABS = ["overview", "d1", "d2", "d3", "d4", "d5", "d6", "traces", "map", "logs", "alerts", "slo", "chaos"]


def main(only: str | None = None) -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.getenv("PW_CHANNEL", "chrome"))
        for user, views in list(SHOTS.items()) + [("sre", ["mission"])]:
            if only and user != only:
                continue
            page = browser.new_page(viewport={"width": 1440, "height": 960})
            page.on("console", lambda m, u=user: m.type == "error" and errors.append(f"{u}: {m.text}"))
            page.on("pageerror", lambda e, u=user: errors.append(f"{u}: {e}"))
            page.goto(BASE + "/")
            if user == "patient" and not only:
                page.wait_for_selector("button.band")
                page.screenshot(path=str(OUT / "login.png"), full_page=True)
            page.click(f'button.band[data-u="{user}"]')
            page.wait_for_selector("nav.menu")
            if user == "sre":
                for t in SRE_TABS:
                    page.click(f'#mct button[data-t="{t}"]')
                    page.wait_for_timeout(1400)
                    if t == "traces":
                        page.wait_for_selector("[data-tr]", timeout=60000)
                        page.click("[data-tr]")
                        page.wait_for_timeout(900)
                        page.screenshot(path=str(OUT / "sre-trace-waterfall.png"), full_page=True)
                        page.click("#back")
                        page.wait_for_timeout(700)
                    page.screenshot(path=str(OUT / f"sre-{t}.png"), full_page=True)
            else:
                for v in views:
                    page.goto(f"{BASE}/#/{v}")
                    page.wait_for_timeout(1500 if v not in ("brief",) else 3000)
                    if user == "patient" and v == "assistant":  # a real exchange: slot options, then a guardrail redirect
                        for msg in ("I need a skin doctor tomorrow morning", "Do I have diabetes?"):
                            page.fill("#ct", msg)
                            page.press("#ct", "Enter")
                            page.wait_for_timeout(2500)
                    page.screenshot(path=str(OUT / f"{user}-{v}.png"), full_page=True)
            page.close()
        browser.close()
    print(f"screenshots in {OUT}")
    for e in errors:
        print("CONSOLE ERROR", e)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else None))
