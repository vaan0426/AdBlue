"""Изтегля картите и зарежданията от стария портал Viamons (само четене).
env: VIAMONS_USER, VIAMONS_PASS.   python viamons_export.py <out_dir> [cards|fills|probe] [от YYYY-MM-DD] [до YYYY-MM-DD]"""
import json
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

URL = "https://support.viamons.com/transpress/"
out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
what = sys.argv[2] if len(sys.argv) > 2 else "probe"
d_from = sys.argv[3] if len(sys.argv) > 3 else "2015-01-01"
d_to = sys.argv[4] if len(sys.argv) > 4 else "2026-12-31"


def grab_table(page):
    return page.evaluate("() => ({heads: Heads.slice(), formats: Formats.slice(), rows: DataTbl.map(r => r.slice())})")


with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)
    ctx = b.new_context(viewport={"width": 1400, "height": 900}, accept_downloads=True, locale="bg-BG")
    page = ctx.new_page()
    page.goto(URL, wait_until="networkidle"); page.wait_for_timeout(2000)
    page.fill("#userID", os.environ["VIAMONS_USER"]); page.fill("#passID", os.environ["VIAMONS_PASS"])
    page.click("#bEnter"); page.wait_for_timeout(4000)

    if what == "probe":
        fns = page.evaluate("() => Object.keys(window).filter(k => typeof window[k] === 'function' && /Action|Report|Nom|Export|CSV|canDo|Init/i.test(k))")
        print("функции:", fns)
        print("ActionsArray:", page.evaluate("() => ActionsArray"))
        for fn in ("SellsReport", "ViewReport", "MenuReport", "NomCards", "CardReport"):
            src = page.evaluate(f"() => typeof {fn} === 'function' ? {fn}.toString() : null")
            if src:
                print(f"--- {fn}:\n{src[:1500]}")
        for i in range(1, 6):
            el = page.locator(f"#aButton{i}")
            print(f"aButton{i}: '{el.inner_text().strip()}' onclick={el.get_attribute('onclick')} visible={el.is_visible()}")

    if what == "cards":
        page.evaluate("() => ActionItem(22)"); page.wait_for_timeout(5000)
        t = grab_table(page)
        (out / "viamons_cards.json").write_text(json.dumps(t, ensure_ascii=False, indent=1), encoding="utf-8")
        print("заглавия:", t["heads"]); print("редове:", len(t["rows"]))
        for r in t["rows"][:5]: print(r)
        page.screenshot(path=out / "cards.png")

    if what == "fills":
        from datetime import date, timedelta
        page.evaluate("() => ActionItem(11)"); page.wait_for_timeout(3000)
        start = date.fromisoformat(d_from); stop = date.fromisoformat(d_to)
        allrows, heads = [], None
        pause_s = int(os.environ.get("VIAMONS_PAUSE_S", "0"))
        months = int(os.environ.get("VIAMONS_CHUNK_MONTHS", "1"))
        cur = start.replace(day=1)
        while cur <= stop:
            nxt = cur
            for _ in range(months):
                nxt = (nxt.replace(day=28) + timedelta(days=4)).replace(day=1)
            chunk_file = out / f"fills_{cur:%Y-%m}.json"
            if chunk_file.exists():
                allrows.extend(json.loads(chunk_file.read_text(encoding="utf-8")))
                print(f"{cur:%Y-%m}: вече изтеглено", flush=True); cur = nxt; continue
            last = min(nxt - timedelta(days=1), stop)
            b_, e_ = f"{max(cur, start)} 00:00:00", f"{last} 23:59:59"
            page.evaluate("() => { DataTbl.length = 0; window.__marker = Math.random(); }")
            page.evaluate("([b, e]) => { document.getElementById('bDate').value = b; document.getElementById('eDate').value = e; }", [b_, e_])
            with page.expect_response(lambda r: "dispatch.aspx" in r.url and "p0=40" in r.url, timeout=120000) as resp:
                page.evaluate("() => ViewReport()")
            body = resp.value.text()
            page.wait_for_timeout(800)
            t = grab_table(page)
            heads = t["heads"]
            ok = body.startswith("VIM##DATA") or len(t["rows"]) > 0
            rows = [r for r in t["rows"] if len(r) >= 7 and r[0][:4].isdigit()]
            allrows.extend(rows)
            print(f"{b_[:10]} .. {e_[:10]}: {len(rows):5} зареждания  (отговор {len(body)} B)", flush=True)
            if "403 Forbidden" in body or resp.value.status == 403:
                print("СТОП: сървърът блокира (403). Пуснете отново по-късно – изтеглените периоди се пазят.", flush=True)
                break
            chunk_file.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
            cur = nxt
            if pause_s and cur <= stop:
                page.wait_for_timeout(pause_s * 1000)
        (out / "viamons_fills.json").write_text(json.dumps({"heads": heads, "rows": allrows}, ensure_ascii=False), encoding="utf-8")
        print("ОБЩО зареждания:", len(allrows))
    b.close()
