"""Exercise the packaged popup against a fake HTTPS site and model in Chromium."""
import json
from pathlib import Path
import shutil
import tempfile
from playwright.sync_api import sync_playwright, expect


def main():
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        root = Path(tmp)
        ext = root / "fixture"
        shutil.copytree(Path(__file__).parent / "extension", ext)
        # Grant the fixture host in place of the user's physical toolbar click.
        manifest = json.loads((ext / "manifest.json").read_text())
        manifest["host_permissions"].append("https://shop.test/*")
        manifest["background"] = {"service_worker": "test.js"}
        (ext / "test.js").write_text("chrome.runtime.onInstalled.addListener(() => {});")
        (ext / "manifest.json").write_text(json.dumps(manifest))
        ctx = pw.chromium.launch_persistent_context(
            str(root / "profile"), channel="chromium", headless=True,
            args=[f"--disable-extensions-except={ext}", f"--load-extension={ext}"])
        try:
            worker = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker", timeout=8000)
            uid = worker.url.split("/")[2]
            site = ctx.pages[0]
            site.route("**/*", lambda r:r.fulfill(content_type="text/html",body="""
                <title>Groceries</title>
                <input value="fake-private-value">
                <button onclick="this.textContent='Three avocados'">Show produce</button>"""))
            site.goto("https://shop.test/?private=query")
            panel = ctx.new_page()
            panel.set_viewport_size({"width":390, "height":800})
            calls = []
            def model(route):
                request = route.request
                assert request.headers.get("authorization") == "Bearer hf_fixture"
                assert not any(s in request.post_data for s in ["fake-private-value", "hf_fixture", "private=query"])
                calls.append(request.post_data)
                action = {"type":"click","id":1} if len(calls)==1 else {"type":"done","text":"Found three."}
                route.fulfill(json={"choices":[{"message":{"content":json.dumps(action)}}]})
            panel.route("https://router.huggingface.co/**", model)
            panel.goto(f"chrome-extension://{uid}/panel.html")
            site.bring_to_front()
            def tap(selector):
                panel.locator(selector).evaluate("e=>e.click()")
            tap("#check")
            expect(panel.locator("#status")).to_contain_text("1 controls")
            assert panel.evaluate("document.body.scrollWidth <= innerWidth")
            panel.evaluate("""() => {
                document.querySelector('#task').value='Show produce';
                document.querySelector('#token').value='hf_fixture';
            }""")
            tap("#run")
            expect(panel.locator("#proposal")).to_contain_text("Show produce")
            expect(site.locator("button")).to_have_text("Show produce")
            tap("#allow")
            expect(panel.locator("#status")).to_contain_text("Found three.",timeout=9000)
            expect(site.locator("button")).to_have_text("Three avocados")
            assert "Three avocados" in calls[-1]
            site.goto("https://shop.test/ap/signin")
            tap("#run")
            expect(panel.locator("#status")).to_contain_text("Finish sign-in")
            assert len(calls)==2
            tap("#clear")
            expect(panel.locator("#token")).to_have_value("")
            print("Passed tab access, mobile width, request filtering, approval, click, refresh, login stop, token clear.")
        finally:
            ctx.close()


if __name__ == "__main__":
    main()
