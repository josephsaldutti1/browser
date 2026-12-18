"""Smoke-test the exact script bundled for WKWebView, with no accounts or model requests."""
from pathlib import Path
from playwright.sync_api import sync_playwright

JS = Path(__file__).with_name("AgentBrowser").joinpath("Page.js").read_text()
SITE = "https://store.test"


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.route("**/*", lambda r: r.fulfill(body="<title>Test shop</title>", content_type="text/html"))
        page.goto(SITE)

        def act(action=None):
            return page.evaluate("([site,action]) => {" + JS + "\n return pageAction(site,action);}", [SITE, action])

        page.set_content("""<form><input type="search" name="q" aria-label="Find" value="private">
        <button type="button" onclick="this.textContent='Added'">Add</button></form>""")
        view = act()
        assert len(view["controls"]) == 2 and "private" not in str(view)
        assert act({"id": 2, "type": "click"})["ok"]
        assert "Added" in act()["text"]
        page.locator("button").evaluate("b => b.textContent='Different action'")
        assert "error" in act({"id": 2, "type": "click"})
        page.set_content("<input type=password value='private'>")
        assert "error" in act()
        page.goto(SITE + "/ap/signin")
        assert "error" in act()
        page.goto("https://other.test/")
        assert "error" in act()
        browser.close()
        print("Passed snapshot, click, stale control, sign-in and cross-origin checks.")


if __name__ == "__main__":
    main()
