"""Optional Chromium integration check using generated data and private browser storage."""
import base64
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from fixture import make_iso

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "http://127.0.0.1:18740"
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+tmS8AAAAASUVORK5CYII="


def main():
    with tempfile.TemporaryDirectory() as tmp:
        temp = Path(tmp)
        library = temp / "library"
        library.mkdir()
        state = temp / "server"
        state.mkdir()
        original = make_iso(temp / "image.iso")
        (state / "references.json").write_text(json.dumps({
            "Tekken 5": {"serial": "SLUS_123.45", "sha256": hashlib.sha256(original.read_bytes()).hexdigest()},
        }))
        with zipfile.ZipFile(library / "Tekken 5.zip", "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(original, "game.iso")
        with zipfile.ZipFile(library / "Tekken 4.zip", "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("bad.iso", b"not a game")
        (temp / "SLUS_123.45.png").write_bytes(base64.b64decode(PNG))
        selector = temp / "selector.html"
        selector.write_text("const games = " + (ROOT / "catalog.seed.json").read_text())
        env = dict(os.environ, GP_PRIMARY=str(library), GP_DATA=str(state),
                   GP_CATALOG_URL=selector.as_uri(), GP_COVER_TEMPLATE=temp.as_uri() + "/{id}.{ext}")
        server = subprocess.Popen([sys.executable, "server.py", "--demo", "--port", "18740"], cwd=ROOT, env=env)
        try:
            for _ in range(40):
                try:
                    urllib.request.urlopen(ORIGIN, timeout=1).close()
                    break
                except OSError:
                    time.sleep(.15)
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=os.environ.get("GP_CHROMIUM"), args=["--no-sandbox"])
                page = browser.new_page(viewport={"width": 412, "height": 890})
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.add_init_script("window.showDirectoryPicker = () => navigator.storage.getDirectory()")
                page.goto(ORIGIN)
                page.get_by_text("776 titles", exact=False).wait_for()
                page.get_by_role("button", name="Select USB").click()
                page.locator("#installed").get_by_text("0", exact=True).wait_for()
                page.locator("#search").fill("Tekken 5")
                page.locator("#games .row").get_by_role("checkbox").check()
                page.get_by_role("button", name="Start copying").click()
                page.locator("#progress-label").get_by_text("1 copied · 1 new covers", exact=True).wait_for()
                assert page.evaluate("""async () => {
                    const d = await navigator.storage.getDirectory();
                    const cfg = await (await d.getFileHandle("ul.cfg")).getFile();
                    const art = await d.getDirectoryHandle("ART");
                    const cover = await (await art.getFileHandle("SLUS_123.45_COV.png")).getFile();
                    const part = await (await d.getFileHandle("ul.2C8780C3.SLUS_123.45.00")).getFile();
                    return cfg.size === 64 && cover.size > 0 && part.size === 49152;
                }""")
                page.locator("#usb-list .row").get_by_role("checkbox").check()
                page.get_by_role("button", name="Verify checked games").click()
                page.get_by_text("Matches trusted SHA-256", exact=False).wait_for()
                page.get_by_role("button", name="Sync covers").click()
                page.get_by_text("0 new covers saved").wait_for()
                page.locator("#usb-list .row").get_by_role("checkbox").check()
                page.once("dialog", lambda dialog: dialog.accept())
                page.get_by_role("button", name="Remove checked games").click()
                page.locator("#installed").get_by_text("0", exact=True).wait_for()
                page.locator("#search").fill("Tekken 4")
                page.locator("#games .row").get_by_role("checkbox").check()
                page.get_by_role("button", name="Start copying").click()
                page.locator("#progress-label").get_by_text("1 failed", exact=False).wait_for()
                assert not errors, errors
                browser.close()
                print("Chromium verified catalog, ZIP transfer, USBExtreme layout, cover skip, SHA-256, removal and damaged-image handling.")
        finally:
            server.terminate()
            server.wait(timeout=5)


if __name__ == "__main__":
    main()
