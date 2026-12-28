"""Smoke test for the pytincture page: every screen, zero console errors, screenshots.

    PANTHEON_URL=http://127.0.0.1:7865 PANTHEON_USER=… PANTHEON_PASS=… \\
    CHROME=~/.cache/ms-playwright/chromium-1243/chrome-linux64/chrome \\
      uv run --with playwright python tests/smoke_web.py [shots_dir]

Writes to the library: it creates, edits, duplicates, imports and deletes NPCs, and switches
the theme to Ember and back. Run it against a scratch library (PANTHEON_DATA_DIR), never your
real one — it signs in as a real account. No model is needed.

Sign-in is jp-auth's (N2_PLAN.md S-3): run it against the fake one, `python -m tests.fake_auth_server`,
with PANTHEON_USER as its admin (FAKE_ADMIN), and the app's JP_AUTH_URL pointing at it. HUB_SOURCES names a scratch
folder "Halo", filled by `python -m tests.seed_hub DIR`. It makes an
invite, signs up a second account with it in a second window, and signs that one out.
"""
from __future__ import annotations

import base64
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

URL = os.environ.get("PANTHEON_URL", "http://127.0.0.1:7865").rstrip("/")
USER = os.environ["PANTHEON_USER"]
PASS = os.environ["PANTHEON_PASS"]
CHROME = os.path.expanduser(os.environ.get("CHROME", ""))
SHOTS = Path(sys.argv[1] if len(sys.argv) > 1 else "tests/shots")
ROUTES = ["discover", "create-ai", "portrait-style", "hub", "settings"]   # the rail's tiles


def _chunk(png: bytes, key: str) -> bytes:
    """A PNG's tEXt chunk by keyword, without PIL."""
    at = 8
    while at + 12 <= len(png):
        size = int.from_bytes(png[at:at + 4], "big")
        if png[at + 4:at + 8] == b"tEXt":
            k, _, v = png[at + 8:at + 8 + size].partition(b"\0")
            if k == key.encode():
                return v
        at += 12 + size
    raise AssertionError(f"no {key} chunk")


def _project(page) -> str:
    return page.evaluate("sessionStorage.getItem('npc_maker.project')")


def _confirm(page, label):
    page.wait_for_selector(".wapyt-msg-dialog", timeout=5_000)
    page.click(f".wapyt-msg-dialog .wapyt-msg-btn:has-text('{label}')")


def studio_steps(page) -> str:
    """Create, edit, draft restore, duplicate, export and import, delete."""
    page.evaluate("location.hash = '#/create'")
    page.wait_for_selector('[data-f="name"]', timeout=20_000)
    for gone in ("[data-starter]", '[data-act="add-beat"]', '[data-f="power_dynamic"]',
                 '[data-f="system_prompt"]', '[data-f="post_history_instructions"]', '[data-act="save-chat"]'):
        assert page.locator(gone).count() == 0, f"{gone} is a chat field and should be gone"
    page.fill('[data-f="name"]', "Smoke Tester")
    page.fill('[data-f="creator_notes"]', "Exists only to be tested")
    page.fill('[data-f="tags"]', "test, smoke")
    page.fill("[data-greet]", "*{{char}} waves.* Hello, {{user}}!")
    page.click('[data-act="add-greet"]')
    page.fill('[data-rep="greet"] >> nth=1 >> textarea', "Back again?")
    page.click('[data-act="add-person"]')
    page.fill('[data-rep="person"] input >> nth=0', "Old Tom")
    page.click('[data-act="add-lore"]')
    page.fill('[data-lore="keys"]', "smoke")
    page.fill('[data-lore="content"]', "Smoke is what the tests make.")
    page.select_option('[data-lore="visibility"]', "narrator")
    page.fill('[data-look="hair"]', "smoke-grey curls")
    page.click('[data-act="prompt-preview"]')
    page.wait_for_selector("#st-prompt:not([hidden])", timeout=10_000)
    shown = page.input_value("#st-prompt")
    assert "Smoke-grey curls." in shown and "Smoke is what the tests make" not in shown, shown
    page.wait_for_timeout(300)
    preview = page.inner_text("#st-preview")
    assert "Smoke Tester" in preview and "Hello," in preview, preview
    page.screenshot(path=str(SHOTS / "studio-new.png"))
    page.click('[data-act="save"]')
    page.wait_for_function("/^#\\/create\\/.+/.test(location.hash)", timeout=15_000)
    card_id = page.evaluate("location.hash.split('/')[2]")
    page.wait_for_selector('[data-f="name"]', timeout=20_000)
    assert page.input_value('[data-f="name"]') == "Smoke Tester"
    assert page.locator('[data-rep="greet"]').count() == 2
    assert page.input_value('[data-lore="keys"]') == "smoke"
    assert page.input_value('[data-lore="visibility"]') == "narrator"
    assert page.input_value('[data-look="hair"]') == "smoke-grey curls", "looks are saved"

    # edit + save, then the profile shows it
    page.fill('[data-f="creator_notes"]', "Edited tagline")
    page.click('[data-act="save"]')
    page.wait_for_function("document.querySelector('#st-status').textContent === 'Saved'", timeout=15_000)
    page.evaluate(f"location.hash = '#/character/{card_id}'")
    page.wait_for_selector(".pt-prof-head h2", timeout=20_000)
    assert "Edited tagline" in page.inner_text(".pt-prof-head")
    assert "Old Tom" in page.inner_text(".pt-prof-body"), "People show on the profile"
    assert page.locator(".pt-greet").count() and "2" in page.inner_text(".pt-prof-sec .pt-swipe")
    page.screenshot(path=str(SHOTS / "profile.png"))
    # S-7: the export panel leaves the narrator-only lore out unless unticked
    page.click('[data-act="export"]')
    page.wait_for_selector("#pt-export:not([hidden])", timeout=5_000)
    assert page.is_checked("#pt-export-safe") and "1 hidden lore entry" in page.inner_text("#pt-export")
    page.screenshot(path=str(SHOTS / "profile-export.png"))
    with page.expect_download() as dl:
        page.click('[data-export="3"]')
    shared = Path(dl.value.path()).read_bytes()
    assert b"Smoke is what the tests make" not in base64.b64decode(_chunk(shared, "ccv3"))
    page.uncheck("#pt-export-safe")
    with page.expect_download() as dl:
        page.click('[data-export="3"]')
    kept = Path(dl.value.path()).read_bytes()
    assert b"Smoke is what the tests make" in base64.b64decode(_chunk(kept, "ccv3"))
    page.keyboard.press("Escape")

    # draft: leave with unsaved changes, come back, restore
    page.evaluate(f"location.hash = '#/create/{card_id}'")
    page.wait_for_selector('[data-f="name"]', timeout=20_000)
    page.fill('[data-f="personality"]', "unsaved draft text")
    page.evaluate("location.hash = '#/discover'")
    page.wait_for_timeout(500)
    page.evaluate(f"location.hash = '#/create/{card_id}'")
    page.wait_for_selector('[data-act="restore"]', timeout=20_000)
    page.click('[data-act="restore"]')
    page.wait_for_timeout(300)
    assert page.input_value('[data-f="personality"]') == "unsaved draft text"
    page.click('[data-act="save"]')
    page.wait_for_function("document.querySelector('#st-status').textContent === 'Saved'", timeout=15_000)

    # duplicate: with unsaved changes it asks first
    page.fill('[data-f="personality"]', "unsaved before duplicating")
    page.click('[data-act="duplicate"]')
    _confirm(page, "Duplicate")
    page.wait_for_function(f"location.hash.startsWith('#/create/') && !location.hash.endsWith('{card_id}')",
                           timeout=15_000)
    page.wait_for_selector('[data-f="name"]', timeout=20_000)
    assert page.input_value('[data-f="name"]') == "Smoke Tester (copy)"

    # export the copy as a V2 PNG card with its secrets (a GM's own copy), then import it back
    copy_id = page.evaluate("location.hash.split('/')[2]")
    png = page.request.get(f"{URL}/pmedia/p/{_project(page)}/card/{copy_id}/export.png?version=2&secrets=1")
    assert png.ok and png.body()[:8] == b"\x89PNG\r\n\x1a\n", "export should be a PNG card"
    card_file = SHOTS / "smoke-export.png"
    card_file.write_bytes(png.body())
    page.evaluate("location.hash = '#/create'")
    page.wait_for_selector("#st-import", state="attached", timeout=20_000)
    page.set_input_files("#st-import", str(card_file))
    page.wait_for_function(f"location.hash.startsWith('#/create/') && !location.hash.endsWith('{copy_id}')",
                           timeout=20_000)
    page.wait_for_selector('[data-f="name"]', timeout=20_000)
    assert page.input_value('[data-f="name"]') == "Smoke Tester (copy)", "imported card keeps its name"
    assert page.input_value('[data-lore="visibility"]') == "narrator", "visibility round-trips through V2"

    # delete the imported one from the Studio, and the copy from its profile
    page.click('[data-act="delete"]')
    _confirm(page, "Delete")
    page.wait_for_function("location.hash === '#/discover'", timeout=15_000)
    page.evaluate(f"location.hash = '#/character/{copy_id}'")
    page.wait_for_selector(".pt-prof-head h2", timeout=20_000)
    page.click(".pt-prof-actions [data-act=delete]")
    _confirm(page, "Delete")
    page.wait_for_function("!document.querySelector('.pt-prof-head')", timeout=15_000)
    return card_id


def stale_steps(page, browser, card_id: str) -> None:
    """D-5: two tabs open the same NPC; the second save is refused and keeps its edits."""
    other = page.context.new_page()
    other.goto(f"{URL}/pantheon/#/create/{card_id}")
    other.wait_for_selector('[data-f="name"]', timeout=60_000)
    page.bring_to_front()
    page.evaluate(f"location.hash = '#/create/{card_id}'")
    page.wait_for_selector('[data-f="name"]', timeout=20_000)
    page.fill('[data-f="scenario"]', "saved first")
    page.click('[data-act="save"]')
    page.wait_for_function("document.querySelector('#st-status').textContent === 'Saved'", timeout=15_000, polling=250)
    other.bring_to_front()          # a background tab's animations never settle, and clicks wait
    other.fill('[data-f="scenario"]', "saved second")
    other.click('[data-act="save"]')
    other.wait_for_selector("#st-stale", timeout=15_000)
    assert other.input_value('[data-f="scenario"]') == "saved second", "the edits stay"
    other.screenshot(path=str(SHOTS / "studio-stale.png"))
    other.click('[data-act="reload"]')
    other.wait_for_function("document.querySelector('[data-f=scenario]') && "
                            "document.querySelector('[data-f=scenario]').value === 'saved first'", timeout=20_000, polling=250)
    other.close()
    page.bring_to_front()


def _png_bytes(colour=(180, 40, 40)) -> bytes:
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (48, 64), colour).save(buf, "PNG")
    return buf.getvalue()


def portrait_steps(page, card_id: str) -> None:
    """S-6: upload, a 9 MiB file and a fake picture refused with a message, the served picture, remove."""
    page.evaluate(f"location.hash = '#/create/{card_id}'")
    page.wait_for_selector('[data-f="name"]', timeout=20_000)
    page.set_input_files("#st-portrait-file", files=[{"name": "big.png", "mimeType": "image/png",
                                                      "buffer": _png_bytes() + bytes(9 * 1024 * 1024)}])
    page.wait_for_selector(".wapyt-toasts :text('a portrait can be at most 8 MiB')", timeout=10_000)
    page.set_input_files("#st-portrait-file", files=[{"name": "fake.png", "mimeType": "image/png",
                                                      "buffer": b"%PDF-1.7 not a picture"}])
    page.click('[data-act="save"]')
    page.wait_for_selector(".wapyt-toasts :text(\"isn't a PNG, JPEG or WebP\")", timeout=10_000)
    page.set_input_files("#st-portrait-file", files=[{"name": "me.png", "mimeType": "image/png",
                                                      "buffer": _png_bytes()}])
    page.click('[data-act="save"]')
    page.wait_for_function("document.querySelector('#st-status').textContent === 'Saved'", timeout=15_000, polling=250)
    url = f"{URL}/pmedia/p/{_project(page)}/card/{card_id}.png"
    r = page.request.get(url)
    assert r.status == 200 and r.headers["content-type"] == "image/png" and r.body() == _png_bytes(), r.status
    etag = r.headers["etag"]
    assert page.request.get(url, headers={"If-None-Match": etag}).status == 304
    page.screenshot(path=str(SHOTS / "studio-portrait.png"))
    page.click('[data-act="remove-portrait"]')
    page.click('[data-act="save"]')
    page.wait_for_function("document.querySelector('#st-status').textContent === 'Saved'", timeout=15_000, polling=250)
    assert page.request.get(url).status == 404


def project_steps(page) -> None:
    """The picker: a new project starts empty, renames, and deletes naming its NPC count."""
    first = _project(page)
    page.click('[data-pact="new"]')
    page.wait_for_selector(".wapyt-msg-dialog input", timeout=5_000)
    page.fill(".wapyt-msg-dialog input", "Smoke Project")
    page.click(".wapyt-msg-dialog .wapyt-msg-btn:has-text('OK')")
    page.wait_for_function(f"sessionStorage.getItem('npc_maker.project') !== '{first}'", timeout=15_000, polling=250)
    page.wait_for_selector(".pt-hero:has-text('This cast is empty')", timeout=15_000)
    page.screenshot(path=str(SHOTS / "project-new.png"))
    page.click('[data-pact="rename"]')
    page.wait_for_selector(".wapyt-msg-dialog input", timeout=5_000)
    page.fill(".wapyt-msg-dialog input", "Smoke Renamed")
    page.click(".wapyt-msg-dialog .wapyt-msg-btn:has-text('OK')")
    page.wait_for_function("(() => { const s = document.querySelector('#pt-project');"
                           " return s && s.options[s.selectedIndex].text.startsWith('Smoke Renamed'); })()",
                           timeout=10_000, polling=250)
    made = _project(page)
    page.click('[data-pact="delete"]')
    page.wait_for_selector(".wapyt-msg-dialog:has-text('it has no NPCs')", timeout=5_000)
    page.click(".wapyt-msg-dialog .wapyt-msg-btn:has-text('Delete')")
    # Gone from the picker; the page shows the account's first project (by name) instead.
    page.wait_for_function(f"sessionStorage.getItem('npc_maker.project') !== '{made}' && "
                           f"![...document.querySelectorAll('#pt-project option')].some(o => o.value === '{made}')",
                           timeout=15_000, polling=250)
    page.select_option("#pt-project", first)          # back to the cast the later steps use
    page.wait_for_function(f"sessionStorage.getItem('npc_maker.project') === '{first}'", timeout=15_000, polling=250)
    page.wait_for_selector(".pt-card", timeout=15_000)


def cast_io_steps(page) -> None:
    """N3 S-6: export two NPCs, import them into a new project, both there; then that project goes."""
    first = _project(page)
    page.evaluate("location.hash = '#/discover'")
    page.wait_for_selector(".pt-card", timeout=15_000)
    page.click("[data-act=export-cast]")
    page.click("[data-act=exp-none]")
    boxes = page.locator("[data-exp]")
    picked = min(2, boxes.count())
    assert picked >= 1, "the smoke cast should have an NPC by now"
    for i in range(picked):
        boxes.nth(i).check()
    with page.expect_download(timeout=30_000) as dl:
        page.click("[data-act=exp-go]")
    zipped = SHOTS / "cast.zip"
    dl.value.save_as(str(zipped))
    import zipfile
    with zipfile.ZipFile(zipped) as zf:
        assert len([n for n in zf.namelist() if n.endswith(".png")]) == picked, zf.namelist()
    page.click('[data-pact="new"]')
    page.wait_for_selector(".wapyt-msg-dialog input", timeout=5_000)
    page.fill(".wapyt-msg-dialog input", "Smoke Import")
    page.click(".wapyt-msg-dialog .wapyt-msg-btn:has-text('OK')")
    page.wait_for_function(f"sessionStorage.getItem('npc_maker.project') !== '{first}'", timeout=15_000, polling=250)
    page.wait_for_selector(".pt-hero:has-text('This cast is empty')", timeout=15_000)
    page.set_input_files("#dc-import", str(zipped))
    page.wait_for_function(f"document.querySelectorAll('.pt-card').length === {picked}", timeout=30_000, polling=250)
    page.screenshot(path=str(SHOTS / "cast-imported.png"))
    page.click('[data-pact="delete"]')
    page.wait_for_selector(".wapyt-msg-dialog:has-text('NPC')", timeout=5_000)
    page.click(".wapyt-msg-dialog .wapyt-msg-btn:has-text('Delete')")
    page.wait_for_function(f"sessionStorage.getItem('npc_maker.project') === '{first}'", timeout=15_000, polling=250)
    page.wait_for_selector(".pt-card", timeout=15_000)


def cast_steps(page) -> None:
    """The Cast screen: search filters the grid, a tag narrows it, Edit → opens the Studio."""
    page.evaluate("location.hash = '#/discover'")
    page.wait_for_selector(".pt-card", timeout=15_000)
    page.screenshot(path=str(SHOTS / "cast-grid.png"), full_page=True)
    cards = page.locator(".pt-card").count()
    page.fill("#pt-q", "zzzz-no-such-npc")
    page.wait_for_timeout(300)
    assert page.locator(".pt-card").count() == 0, "search should filter the grid"
    page.fill("#pt-q", "")
    page.dispatch_event("#pt-q", "input")
    page.wait_for_timeout(300)
    assert page.locator(".pt-card").count() == cards
    page.click("[data-tag=smoke]")
    page.wait_for_timeout(300)
    assert page.locator(".pt-card").count() >= 1
    page.click(".pt-card:has-text('Smoke Tester') .pt-card-pill")
    page.wait_for_function("location.hash.startsWith('#/create/')", timeout=10_000)
    page.wait_for_selector('[data-f="name"]', timeout=20_000)


def switchover_steps(page) -> None:
    """One server: the redirects and the health probe."""
    r = page.request.get(f"{URL}/", max_redirects=0)
    assert r.status in (302, 307) and r.headers["location"].rstrip("/").endswith("/pantheon"), (r.status, r.headers)
    assert page.request.get(f"{URL}/api/health").json() == {"ok": True}
    local = URL.replace("127.0.0.1", "localhost")
    r = page.request.get(f"{local}/pantheon/?x=1", max_redirects=0)
    assert r.status == 307 and r.headers["location"] == f"{URL}/pantheon/?x=1", (r.status, r.headers)


def main() -> int:
    SHOTS.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME or None)
        # One context, so a second tab (stale_steps) shares the sign-in.
        page = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True).new_page()
        def note(text: str) -> None:            # printed at once too, so a hang still shows it
            errors.append(text)
            print("page:", text[:400], file=sys.stderr, flush=True)
        page.on("console", lambda m: note(m.text) if m.type == "error" else None)
        if os.environ.get("SMOKE_CONSOLE"):        # every console line, for a hang
            page.on("console", lambda m: print("console:", m.type, m.text[:300], file=sys.stderr, flush=True))
        page.on("pageerror", lambda e: note(f"pageerror {e}"))
        try:
            run_steps(page, browser)
        except Exception:
            import traceback

            traceback.print_exc()
            page.screenshot(path=str(SHOTS / "failure.png"))
            for e in errors:
                print("CONSOLE", e[:2000])
            print(f"FAILED; screenshot {SHOTS / 'failure.png'}")
            return 1
        browser.close()

    real = [e for e in errors if "favicon" not in e]
    for e in real:
        print("ERROR", e)
    print(f"{len(real)} console error(s); screenshots in {SHOTS}")
    return 1 if real else 0


def account_steps(page, browser) -> None:
    """S-3: an invite from Settings, an account made with it, that account signed in and out."""
    page.evaluate("location.hash = '#/settings'")
    page.wait_for_selector("[data-act=invite]", timeout=10_000)
    page.wait_for_selector("#set-users-list .pt-urow", timeout=10_000)
    page.click("[data-act=invite]")
    page.wait_for_selector("#set-invite .pt-code", timeout=10_000)
    code = page.inner_text("#set-invite .pt-code").strip()
    assert len(code) > 10, code
    page.screenshot(path=str(SHOTS / "settings-invite.png"))

    other = browser.new_context(viewport={"width": 1280, "height": 860})
    p2 = other.new_page()
    p2.goto(f"{URL}/pantheon/login")
    p2.click("text=Have an invite code?")
    p2.wait_for_selector("input[name=code]", timeout=10_000)
    p2.fill("input[name=code]", code)
    p2.fill("input[name=name]", "Smoke Player")
    p2.fill("input[name=password]", "a smoke password")
    p2.fill("input[name=again]", "a smoke password")
    p2.screenshot(path=str(SHOTS / "signup.png"))
    p2.click("input[type=submit]")
    p2.wait_for_selector(".login-notice", timeout=10_000)
    assert "ready" in p2.inner_text(".login-notice")
    p2.fill("input[name=email]", "Smoke Player")
    p2.fill("input[name=password]", "a smoke password")
    p2.keyboard.press("Enter")
    p2.wait_for_selector(".pt-tile", timeout=60_000)
    # S-4: no project yet and not allowed to make one: the Cast says so, and no write controls show.
    p2.wait_for_selector("text=aren't in any project yet", timeout=20_000)
    assert p2.locator("[data-pact=new]").count() == 0
    assert not p2.locator("a.pt-write[href='#/create']").first.is_visible()
    p2.screenshot(path=str(SHOTS / "no-project.png"))
    p2.evaluate("location.hash = '#/settings'")
    p2.wait_for_selector("#set-account", timeout=10_000)
    assert p2.locator("[data-act=invite]").count() == 0, "a non-admin sees no Accounts"
    p2.click("#pt-signout")
    p2.wait_for_selector("input[name=email]", timeout=10_000)
    other.close()

    page.bring_to_front()
    page.evaluate("location.hash = '#/settings'")
    page.wait_for_timeout(300)
    page.evaluate("location.reload()")
    page.wait_for_selector("#set-users-list .pt-urow:has-text('Smoke Player')", timeout=20_000)


def portrait_job_steps(page, card_id: str) -> None:
    """N3 S-4: Generate on the fake ComfyUI shows two candidates; Approve puts one on the profile."""
    page.evaluate(f"location.hash = '#/create/{card_id}'")
    page.wait_for_selector('[data-act="draw"]', timeout=20_000)
    page.click('[data-act="draw"]')
    page.wait_for_selector(".pt-cand", timeout=30_000)
    page.wait_for_function("document.querySelectorAll('.pt-cand img').length === 2 && "
                           "[...document.querySelectorAll('.pt-cand img')].every(i => i.naturalWidth > 0)",
                           timeout=15_000)
    page.screenshot(path=str(SHOTS / "portrait-candidates.png"))
    page.click('.pt-cand [data-act="cand-approve"] >> nth=0')
    page.wait_for_selector(".pt-cand.on", timeout=10_000)
    page.wait_for_function("document.querySelector('#st-portrait img') !== null", timeout=10_000)
    # Another style for the next ones: the prompt follows it, an edited prompt stays, and each picture says its style.
    first = "Cinematic Aristocratic Fantasy"
    page.wait_for_selector(f"#st-gen-style option[value='']:text-is('{first} (the default)')", state="attached", timeout=10_000)
    assert first in page.inner_text(".pt-cand-style >> nth=0")
    other = page.locator("#st-gen-style optgroup[label=Presets] option").first
    name, value = other.inner_text(), other.get_attribute("value")
    page.click('[data-act="prompt-preview"]')
    page.wait_for_function("!document.querySelector('#st-prompt').hidden", timeout=10_000)
    before = page.input_value("#st-prompt")
    page.select_option("#st-gen-style", value)
    page.wait_for_function("t => document.querySelector('#st-prompt').value !== t", arg=before, timeout=10_000)
    page.fill("#st-prompt", "my own words")
    page.select_option("#st-gen-style", "")
    page.wait_for_selector(".wapyt-toasts:has-text('Your own prompt is kept')", timeout=5_000)
    assert page.input_value("#st-prompt") == "my own words"
    page.select_option("#st-gen-style", value)
    assert page.inner_text("#st-status") == "", "choosing how to draw doesn't change the NPC"
    page.select_option("#st-gen-count", "1")
    page.click('[data-act="draw"]')
    page.wait_for_selector(f".pt-cand-style:text-is('{name}')", timeout=30_000)
    assert page.input_value("#st-gen-style") == value, "the choice stays"
    page.wait_for_timeout(400)
    page.locator(".pt-gen").scroll_into_view_if_needed()
    page.screenshot(path=str(SHOTS / "portrait-in-a-style.png"))


def portrait_style_steps(page) -> None:
    """N3 S-1: the built-in style is the default; a copy is saved, edited and made the default."""
    page.evaluate("location.hash = '#/portrait-style'")
    page.wait_for_selector(".pt-tpl.on:has-text('Cinematic Aristocratic Fantasy')", timeout=20_000)
    assert "default" in page.inner_text(".pt-tpl.on")
    page.click('[data-act="copy"]')
    page.fill('[data-tf="name"]', "Smoke noir")
    page.select_option('[data-tf="model.family"]', "zimage")
    assert page.input_value('[data-tf="model.steps"]') == "8", "a family brings its own settings"
    page.click('[data-act="save"]')
    page.wait_for_selector(".pt-tpl.on:has-text('Smoke noir')", timeout=15_000)
    page.click('[data-act="default"]')
    page.wait_for_selector(".pt-tpl.on:has-text('default')", timeout=15_000)
    page.screenshot(path=str(SHOTS / "portrait-style.png"))
    page.click('[data-act="edit"]')
    page.fill('[data-tf="model.width"]', "900")
    page.click('[data-act="save"]')
    page.wait_for_timeout(1500)
    assert page.locator('[data-act="save"]').count() == 1, "a bad width keeps the editor open"
    page.click('[data-act="cancel"]')
    # PRESETS_PLAN.md S-4: both presets listed and marked; the library, from Settings, for an admin
    assert "SDXL" in page.inner_text(".pt-tpl-list") and "preset" in page.inner_text(".pt-tpl-list")
    page.evaluate("location.hash = '#/settings'")
    page.click('#set-presets a')
    page.wait_for_selector("h1:has-text('Portrait presets')", timeout=20_000)
    page.click('[data-act="copy"]')
    page.fill('[data-tf="name"]', "Smoke abbey")
    page.click('[data-act="save"]')
    page.wait_for_selector(".pt-tpl.on:has-text('Smoke abbey')", timeout=15_000)
    page.screenshot(path=str(SHOTS / "portrait-presets.png"))
    page.click('[data-act="delete"]')
    _confirm(page, "Delete")
    page.wait_for_function("!document.querySelector('.pt-tpl-list').innerText.includes('Smoke abbey')",
                           timeout=15_000)


def hub_steps(page) -> None:
    """Content hub S-6: an admin publishes a style, adds it in a second project whose default stays, and a character."""
    first = _project(page)
    page.evaluate("location.hash = '#/hub'")
    page.wait_for_selector("h1:has-text('Hub')", timeout=20_000)
    page.click('[data-act="publish"]')
    page.fill('[data-hub="by"]', "Smoke")
    page.fill('[data-hub="licence"]', "CC0")
    page.click('[data-hub-act="preview"]')
    page.wait_for_selector(".pt-hub-texts li:has-text('CC0')", timeout=15_000)
    name = page.locator('[data-hub="style"] option').first.inner_text()
    assert name in page.inner_text(".pt-hub-texts")
    page.screenshot(path=str(SHOTS / "hub-publish.png"))
    page.click('[data-hub-act="send"]')
    page.wait_for_selector(f".pt-hub-item:has-text('{name}')", timeout=15_000)

    page.click('[data-pact="new"]')
    page.wait_for_selector(".wapyt-msg-dialog input", timeout=5_000)
    page.fill(".wapyt-msg-dialog input", "Smoke Second")
    page.click(".wapyt-msg-dialog .wapyt-msg-btn:has-text('OK')")
    page.wait_for_function(f"sessionStorage.getItem('npc_maker.project') !== '{first}'", timeout=15_000, polling=250)
    page.wait_for_selector(".pt-hero:has-text('This cast is empty')", timeout=15_000)
    second = _project(page)
    page.evaluate("location.hash = '#/hub'")
    page.click(f".pt-hub-item:has-text('{name}') [data-act=add]")
    page.wait_for_selector(".pt-hub-item:has-text('You have it as')", timeout=15_000)
    page.evaluate("location.hash = '#/portrait-style'")
    page.wait_for_selector(f".pt-tpl:has-text('{name}')", timeout=15_000)
    assert "Cinematic Aristocratic Fantasy" in page.inner_text(".pt-tpl:has-text('· default')")
    page.screenshot(path=str(SHOTS / "hub-style-added.png"))

    page.select_option("#pt-project", first)
    page.wait_for_function(f"sessionStorage.getItem('npc_maker.project') === '{first}'", timeout=15_000, polling=250)
    page.wait_for_selector(".pt-card", timeout=15_000)
    page.evaluate("location.hash = '#/hub/character'")
    page.wait_for_selector(".pt-hub-item:has-text('Smoke Stranger')", timeout=15_000)
    assert "<b>unescaped</b>" in page.inner_text(".pt-hub-list"), "a hub's text is text"
    page.click(".pt-hub-item:has-text('Smoke Tester') [data-act=add]")
    page.wait_for_selector("h2:has-text('is here already')", timeout=5_000)
    page.wait_for_timeout(400)                        # it fades in
    page.screenshot(path=str(SHOTS / "hub-taken.png"))
    page.click("[data-close]")
    page.click(".pt-hub-item:has-text('Smoke Stranger') [data-act=add]")
    page.wait_for_selector(".pt-hub-item:has-text('You have it as Smoke Stranger')", timeout=15_000)
    page.screenshot(path=str(SHOTS / "hub.png"))
    page.evaluate("location.hash = '#/discover'")
    page.wait_for_selector(".pt-card:has-text('Smoke Stranger')", timeout=15_000)

    page.select_option("#pt-project", second)
    page.wait_for_function(f"sessionStorage.getItem('npc_maker.project') === '{second}'", timeout=15_000, polling=250)
    page.click('[data-pact="delete"]')
    page.click(".wapyt-msg-dialog .wapyt-msg-btn:has-text('Delete')")
    page.wait_for_function(f"sessionStorage.getItem('npc_maker.project') !== '{second}'", timeout=15_000, polling=250)
    page.select_option("#pt-project", first)
    page.wait_for_function(f"sessionStorage.getItem('npc_maker.project') === '{first}'", timeout=15_000, polling=250)
    page.wait_for_selector(".pt-card", timeout=15_000)


def console_steps(page, card_id: str) -> None:
    """S-9: Test opens from the profile, a reply streams in, and closing it keeps nothing. Run with
    KOBOLD_URL on tests/fake_kobold_server.py, which answers "Evening, stranger." (no model, no GPU)."""
    page.evaluate(f"location.hash = '#/character/{card_id}'")
    page.wait_for_selector(".pt-prof-head h2", timeout=20_000)
    page.click('[data-act="test"]')
    page.wait_for_selector(".pt-console #con-text", timeout=10_000)
    page.fill("#con-text", "Hello there")
    page.keyboard.press("Enter")
    page.wait_for_selector(".pt-con-msg.them:not(.live):has-text('Evening, stranger.')", timeout=20_000)
    assert page.locator(".pt-con-msg.me").count() == 1
    page.screenshot(path=str(SHOTS / "console.png"))
    page.click("[data-con-close]")
    assert page.locator(".pt-console").count() == 0
    page.evaluate(f"location.hash = '#/character/{card_id}'")
    page.wait_for_selector('[data-act="test"]', timeout=20_000)
    page.click('[data-act="test"]')
    page.wait_for_selector(".pt-console", timeout=10_000)
    assert page.locator(".pt-con-msg.me").count() == 0, "a closed console keeps nothing"
    page.click("[data-con-close]")


def cast_document_steps(page) -> None:
    """N3 S-5: a document lists its people; two picked become two generated interviews in Create with AI."""
    page.evaluate("location.hash = '#/create-ai'")
    page.wait_for_selector("#cr-cast-file", state="attached", timeout=15_000)
    doc = SHOTS / "salt.md"
    doc.write_text("Smoke Alpha keeps the smokehouse. Her brother Smoke Beta mends nets. Ember barks.\n")
    page.set_input_files("#cr-cast-file", str(doc))
    page.wait_for_selector("[data-cast-name='Smoke Alpha']", timeout=30_000)
    assert page.is_checked("[data-cast-name='Smoke Beta']") and not page.is_checked("[data-cast-name='Ember']")
    page.screenshot(path=str(SHOTS / "cast-people.png"))
    page.click("[data-cast-make]")
    page.wait_for_function("[...document.querySelectorAll('.pt-crow-name')].filter(e => "
                           "/^Smoke (Alpha|Beta), from salt.md$/.test(e.textContent)).length === 2",
                           timeout=90_000, polling=500)
    page.wait_for_selector(".pt-cast:has-text('Done: 2')", timeout=30_000)
    page.screenshot(path=str(SHOTS / "cast-made.png"))


def creator_steps(page) -> None:
    """S-7: an interview starts in the page's project and is listed there (KOBOLD_URL on the fake KoboldCPP,
    whose answer isn't JSON: the interview falls back to a plain question; no GPU)."""
    page.wait_for_timeout(1000)                       # the project switch before this one settles
    page.click(".pt-tile[data-tile=create-ai]")
    page.wait_for_selector(".pt-tile.on[data-tile=create-ai]", timeout=10_000)
    page.wait_for_selector("[data-start=character]", timeout=15_000)
    page.click("[data-start=character]")
    page.wait_for_selector(".wapyt-msg-dialog input", timeout=5_000)
    page.fill(".wapyt-msg-dialog input", "Smoke Interview")
    page.click(".wapyt-msg-dialog .wapyt-msg-btn:has-text('OK')")
    page.wait_for_selector("#cr-msgs", timeout=15_000)
    # What they are based on (CHARACTER_BASIS_PLAN.md S-4): no start without the work's name, then saved.
    page.check("#cr-basis input[value=established]")
    page.click("[data-begin]")
    page.wait_for_timeout(500)
    assert page.locator("[data-skip]").count() == 0, "it started without knowing which work"
    page.fill("#cr-b-work", "The Smoke Saga")
    page.keyboard.press("Tab")
    page.wait_for_selector("[data-basis-edit]:has-text('The Smoke Saga')", timeout=10_000)
    if page.locator("[data-begin]").count():
        page.click("[data-begin]")
        page.wait_for_timeout(3000)
    page.screenshot(path=str(SHOTS / "create-ai-interview.png"))
    page.evaluate("location.hash = '#/create-ai'")
    page.wait_for_selector(".pt-crow-name:has-text('Smoke Interview')", timeout=15_000)
    page.screenshot(path=str(SHOTS / "create-ai-list.png"))


def run_steps(page, browser) -> None:
    page.goto(f"{URL}/pantheon/")
    page.wait_for_selector("input[name=email]", timeout=30_000)
    page.screenshot(path=str(SHOTS / "login.png"))
    page.fill("input[name=email]", USER)
    page.fill("input[name=password]", "certainly not the password")
    page.keyboard.press("Enter")
    page.wait_for_selector(".login-error", timeout=10_000)
    assert "don't match" in page.inner_text(".login-error"), page.inner_text(".login-error")
    page.screenshot(path=str(SHOTS / "login-wrong.png"))
    page.fill("input[name=email]", USER)
    page.fill("input[name=password]", PASS)
    page.keyboard.press("Enter")
    page.wait_for_selector(".pt-tile", timeout=120_000)
    page.wait_for_timeout(1500)
    assert page.title() == "npc_maker", page.title()
    assert [t.get_attribute("data-tile") for t in page.locator(".pt-tile").all()] == ROUTES
    original = page.evaluate("document.documentElement.getAttribute('data-ptheme')")

    for route in ROUTES:
        page.evaluate(f"location.hash = '#/{route}'")
        page.wait_for_timeout(700)
        assert page.locator(f".pt-tile.on[data-tile={route}]").count() == 1, route
        page.screenshot(path=str(SHOTS / f"{route}.png"))
    page.evaluate("location.hash = '#/help'")
    page.wait_for_selector("#help-body h2", timeout=10_000)
    assert "npc_maker" in page.inner_text("#help-body")

    account_steps(page, browser)
    card_id = studio_steps(page)
    stale_steps(page, browser, card_id)
    portrait_steps(page, card_id)
    console_steps(page, card_id)
    portrait_job_steps(page, card_id)
    portrait_style_steps(page)
    hub_steps(page)
    cast_steps(page)
    project_steps(page)
    cast_io_steps(page)
    creator_steps(page)
    cast_document_steps(page)
    switchover_steps(page)

    page.click("[data-theme=ember]")
    page.wait_for_timeout(500)
    assert page.evaluate("document.documentElement.getAttribute('data-ptheme')") == "ember"
    page.screenshot(path=str(SHOTS / "theme-ember.png"))
    page.click(f"[data-theme={original}]")
    page.wait_for_timeout(500)


if __name__ == "__main__":
    raise SystemExit(main())
