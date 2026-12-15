from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from n_crash.storage import TARGET, safe_url

with sync_playwright() as playwright:
    with playwright.chromium.launch(channel="chrome", headless=True, timeout=15000) as chrome:
        page = chrome.new_page()
        failures = set()
        resources = set()
        sockets = set()
        page.on("requestfailed", lambda request: failures.add(
            (request.resource_type, urlsplit(request.url).hostname or "", request.failure)))
        page.on("request", lambda request: resources.add(
            (request.resource_type, urlsplit(request.url).hostname or "")))
        page.on("websocket", lambda socket: sockets.add(safe_url(socket.url)))
        response = page.goto(TARGET, timeout=20000, wait_until="domcontentloaded")
        page.wait_for_timeout(12000)
        print("HTTP", response.status, "Title", page.title())
        print("Frame tree:")
        for frame in page.frames:
            print(safe_url(frame.url), "parent", safe_url(frame.parent_frame.url) if frame.parent_frame else None)
        print("Resource classes and hosts:", sorted(resources))
        print("Failures:", sorted(failures))
        print("Playwright page socket URLs:", sorted(sockets))
        print("Visible text excerpt:", " ".join(page.locator("body").inner_text().split())[:650])
