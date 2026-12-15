"""Разглеждане на стария портал Viamons (само четене). Данните за вход се подават през env:
VIAMONS_USER, VIAMONS_PASS. Пише екранни снимки и текст в OUT_DIR."""
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

URL = "https://support.viamons.com/transpress/"
out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
step = sys.argv[2] if len(sys.argv) > 2 else "login"

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)
    ctx = b.new_context(viewport={"width": 1400, "height": 900}, accept_downloads=True, locale="bg-BG")
    page = ctx.new_page()
    log = []
    page.on("request", lambda r: log.append(f"> {r.method} {r.url}") if "dispatch" in r.url or "export" in r.url.lower() else None)
    page.goto(URL, wait_until="networkidle")
    page.wait_for_timeout(2500)
    page.screenshot(path=out / "01_start.png")
    (out / "01_start.html").write_text(page.content(), encoding="utf-8")
    inputs = page.eval_on_selector_all("input,select,button,a", "els => els.map(e => `${e.tagName} id=${e.id} name=${e.name||''} type=${e.type||''} text=${(e.innerText||e.value||'').trim().slice(0,40)} onclick=${(e.getAttribute('onclick')||'').slice(0,60)}`)")
    print("\n".join(inputs))

    if step == "login":
        user, pw = os.environ["VIAMONS_USER"], os.environ["VIAMONS_PASS"]
        page.fill("#userID", user); page.fill("#passID", pw)
        page.click("#bEnter")
        page.wait_for_timeout(5000)
        page.screenshot(path=out / "02_after_login.png", full_page=True)
        (out / "02_after_login.html").write_text(page.content(), encoding="utf-8")
        print("--- меню:")
        print(page.locator("#menubar").inner_text() if page.locator("#menubar").count() else "(няма меню)")
        print("--- заглавие:", page.locator("#desktopTitle").inner_text() if page.locator("#desktopTitle").count() else "")
        print("--- линкове в менюто:")
        print("\n".join(page.eval_on_selector_all("#menubar a, #menubar li, #menubar div", "els => els.map(e => `${(e.innerText||'').trim()} | ${e.getAttribute('onclick')||''}`).filter(s=>s.length>3)")))
    print("--- заявки:"); print("\n".join(log[:40]))
    b.close()
