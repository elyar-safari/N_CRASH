import base64
from contextlib import closing
from hashlib import sha256
from importlib import util
import json
import os
from pathlib import Path
from statistics import quantiles
import sys
from threading import Event, Thread
from time import perf_counter, sleep, time


def run(output):
    from PySide6 import QtCore, QtWidgets
    from playwright.sync_api import sync_playwright
    from websockets.sync.server import serve

    from n_crash import gui
    from n_crash.storage import ROOT, TARGET, connect
    from n_crash.v4_health import verify_database

    spec = util.spec_from_file_location('chrome_fixture', Path('tests/test_chrome_extension.py'))
    fixture = util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    count, pace = 720, .08
    base_identifier = 670000
    expected = [(f'feed-{base_identifier + index}', (125 + index % 250) / 100) for index in range(count)]
    sent = Event()
    destination = output / 'capture-receipt.json'

    def send_fixture(socket):
        for index, (_, multiplier) in enumerate(expected):
            started = int(time() * 1000) - 1
            messages = [
                {'type': 1, 'target': 'OnStart', 'arguments': [{'l': base_identifier + index, 'ts': started}]},
                {'type': 1, 'target': 'OnCrash', 'arguments': [{'l': base_identifier + index, 'f': multiplier, 'ts': started + 1}]},
            ]
            socket.send(''.join(json.dumps(event) + '\x1e' for event in messages))
            sleep(pace)
        sent.set()
        sleep(5)

    app = QtWidgets.QApplication([])
    window = gui.Window(v4=True)
    window.show()
    samples, activity = [], []
    timer = QtCore.QTimer(interval=20, timerType=QtCore.Qt.TimerType.PreciseTimer)
    before = perf_counter()

    def beat():
        nonlocal before
        now = perf_counter()
        samples.append((now - before) * 1000)
        before = now

    def until(check, timeout=15):
        end = perf_counter() + timeout
        while perf_counter() < end:
            app.processEvents()
            if result := check():
                return result
            sleep(.01)
        raise AssertionError('Timed out while observing the disposable Chrome benchmark')

    def snapshot():
        with closing(connect(gui.DATABASE, read_only=True)) as db:
            rows = [tuple(row) for row in db.execute('''SELECT round_id, multiplier FROM rounds
                WHERE round_id LIKE 'feed-%' AND multiplier IS NOT NULL ORDER BY round_id''')]
            counts = dict(db.execute('SELECT target, count(*) FROM parsed_events GROUP BY target'))
            messages = db.execute('SELECT count(*) FROM raw_messages').fetchone()[0]
            errors = db.execute('SELECT count(*) FROM application_errors').fetchone()[0]
        return rows, counts, messages, errors

    try:
        until(lambda: window.v4.ready)
        window.open_page('Built-in Browser')
        window.start_existing_tab()
        code = until(window.pairing_code.text)
        with serve(send_fixture, '127.0.0.1', 0) as socket, sync_playwright() as p, p.chromium.launch(
                channel='chrome', headless=True, ignore_default_args=['--disable-extensions'],
                args=['--enable-unsafe-extension-debugging', '--disable-background-networking']) as browser:
            Thread(target=socket.serve_forever, daemon=True).start()
            port = socket.socket.getsockname()[1]
            html = f'<button id="emit" onclick="window.socket=new WebSocket(\'ws://127.0.0.1:{port}/fixture\')">Emit fixture</button>'
            control = browser.new_browser_cdp_session()
            extension = control.send('Extensions.loadUnpacked', {'path': str(ROOT / 'chrome_extension')})['id']
            control.send('Browser.grantPermissions', {'origin': 'https://ca.1xbet.com', 'permissions': ['loopbackNetwork']})
            page_key = control.send('Target.createTarget', {'url': 'about:blank'})['targetId']
            page = fixture.TargetSession(control, page_key)
            page.events['Fetch.requestPaused'] = lambda request: page.send('Fetch.fulfillRequest', {
                'requestId': request['requestId'], 'responseCode': 200,
                'responseHeaders': [{'name': 'Content-Type', 'value': 'text/html'}],
                'body': base64.b64encode(html.encode()).decode(),
            })
            page.send('Fetch.enable', {'patterns': [{'urlPattern': TARGET}]})
            page.send('Page.navigate', {'url': TARGET})
            until(lambda: page.evaluate("Boolean(document.querySelector('#emit'))"))
            tab = control.send('Target.getTargets', {'filter': [{'type': 'tab'}]})['targetInfos'][0]
            control.send('Extensions.triggerAction', {'id': extension, 'targetId': tab['targetId']})

            def popup_target():
                targets = control.send('Target.getTargets', {'filter': [{'exclude': False}]})['targetInfos']
                return next((target['targetId'] for target in targets
                             if target['url'] == f'chrome-extension://{extension}/popup.html'), None)

            popup = fixture.TargetSession(control, until(popup_target))
            until(lambda: popup.evaluate("Boolean(document.querySelector('#code'))"))
            popup.evaluate(f"document.querySelector('#code').value={json.dumps(code)};document.querySelector('#start').click();")
            until(lambda: window.chrome_controls.snapshot()[0] == 'connected')
            window.open_page('Live Monitor')
            previous_count = 0
            started = before = perf_counter()
            timer.timeout.connect(beat)
            timer.start()
            page.evaluate("document.querySelector('#emit').click();")

            def delivered():
                nonlocal previous_count
                if not activity or perf_counter() - started > activity[-1]['elapsed_seconds'] + 1:
                    rows, _, _, _ = snapshot()
                    if len(rows) > previous_count:
                        previous_count = len(rows)
                    activity.append({'elapsed_seconds': perf_counter() - started, 'completed_rounds': len(rows),
                                     'state': window.chrome_controls.snapshot()[1]})
                return sent.is_set() and previous_count == count

            until(delivered, 85)
            timer.stop()
            elapsed = perf_counter() - started
            chrome_version = control.send('Browser.getVersion')['product']
            final_chrome_state = window.chrome_controls.snapshot()[:2]
        window.stop_capture()
        until(lambda: not window.capture_worker.running)
        rows, counts, messages, errors = snapshot()
        assert expected == rows
        assert counts.get('OnStart') == counts.get('OnCrash') == count, counts
        assert errors == 0 and any(point['state'] == 'receiving' for point in activity)
        p95 = quantiles(samples, n=100, method='inclusive')[94]
        assert len(samples) > 1000 and p95 < 100
        receipt = {'scope': 'Actual Windows source desktop, installed Chrome and unchanged extension with an intercepted fixture page and loopback WebSocket',
                   'chrome': chrome_version, 'extension': json.loads((ROOT/'chrome_extension/manifest.json').read_bytes())['version'],
                   'synthetic_rounds': count, 'synthetic_messages_expected': count * 2,
                   'parsed_events': counts, 'raw_messages': messages, 'application_errors': errors,
                   'capture_integrity_schema': verify_database(gui.DATABASE),
                   'completed_rounds_sha256': sha256(json.dumps(rows).encode()).hexdigest(), 'exact_round_match': expected == rows,
                   'elapsed_seconds': elapsed, 'committed_rounds_per_second': count / elapsed,
                   'gui_heartbeat_samples': len(samples), 'gui_heartbeat_p95_ms': p95,
                   'activity': activity, 'final_chrome_state': final_chrome_state}
        destination.write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    finally:
        timer.stop()
        if window.capture_worker.running:
            window.stop_capture()
            until(lambda: not window.capture_worker.running)
        window.close()
        app.processEvents()


if __name__ == '__main__':
    output = Path(sys.argv[1]).resolve()
    output.mkdir(parents=True, exist_ok=False)
    os.environ['N_CRASH_DATA_DIR'] = str(output)
    run(output)
