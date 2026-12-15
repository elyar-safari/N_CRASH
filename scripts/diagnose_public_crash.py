"""Read aggregate Chrome/CDP diagnostics without saving account or frame contents."""

import argparse
from collections import Counter
import json
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error, sync_playwright


def observe(browser, locale, duration):
    context = browser.new_context(locale="tr-TR" if locale == "tr" else "en-CA")
    page = context.new_page()
    sockets, documents, errors = Counter(), Counter(), Counter()
    page.on("websocket", lambda ws: (
        sockets.update(["playwright_created"]),
        ws.on("framereceived", lambda _: sockets.update(["playwright_received"])),
    ))
    context.on("response", lambda response: (
        documents.update([str(response.status)]) if response.request.resource_type == "document" else None
    ))
    context.on("requestfailed", lambda request: errors.update([request.resource_type]))
    cdp = context.new_cdp_session(page)
    cdp.send("Network.enable")
    for suffix in ("webSocketCreated", "webSocketFrameReceived", "webSocketFrameSent",
                   "webSocketClosed", "webSocketFrameError"):
        cdp.on("Network." + suffix, lambda _, key=suffix: sockets.update([key]))
    response = None
    reason = None
    try:
        response = page.goto(f"https://ca.1xbet.com/{locale}/games/crash", wait_until="domcontentloaded", timeout=20_000)
    except Error as exc:
        reason = type(exc).__name__
    page.wait_for_timeout(duration * 1000)
    states = []
    for frame in page.frames:
        try:
            body = frame.locator("body").inner_text(timeout=1500).casefold()
        except Error:
            body = ""
        states.append({
            "host": urlsplit(frame.url).hostname,
            "not_found_text": any(phrase in body for phrase in
                                  ("aradığınız sayfa bulunamadı", "page not found", "404 hata", "404 error")),
            "bet_history_empty_text": "henüz bahis yapmadınız" in body or "you haven't placed any bets" in body,
            "connecting_text": "bağlanıyor..." in body or "connecting..." in body,
        })
    result = {"locale": locale, "http_status": response.status if response else None,
              "navigation_error": reason, "observation_seconds_after_navigation": duration,
              "document_status_counts": dict(documents), "failed_resource_types": dict(errors),
              "frames": states, "socket_events": {key: sockets[key] for key in
                  ("webSocketCreated", "webSocketFrameReceived", "webSocketFrameSent", "webSocketClosed",
                   "webSocketFrameError", "playwright_created", "playwright_received")}}
    context.close()
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--seconds", type=int, default=15)
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=args.headless,
                                             args=["--window-position=-2000,-2000"] if not args.headless else [])
        result = {"chrome": browser.version, "headless": args.headless,
                  "routes": [observe(browser, locale, args.seconds) for locale in ("tr", "en")]}
        browser.close()
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
