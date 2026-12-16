"""Windows service launcher and local-only device administration."""

import argparse
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import re
from shutil import which
import sqlite3
import subprocess
import sys
from time import monotonic, sleep, time
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener, urlopen
from uuid import uuid4

from .mobile_auth import PAIR_SECONDS, Devices
from .storage import DATA, ROOT

LOOPBACK = 8765
LAN_PORT = 8766
TAILNET = re.compile(r"https://[a-z0-9][a-z0-9.-]*\.ts\.net(?::8443)?")


def read_json(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json(path, value):
    temporary = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=True), encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def is_up():
    try:
        with urlopen(f"http://127.0.0.1:{LOOPBACK}/healthz", timeout=1) as response:
            return json.load(response).get("service") == "n-crash-mobile"
    except (URLError, OSError, ValueError):
        return False


def capture_path(config):
    return (ROOT / config.get("database", "")).resolve()


@contextmanager
def control(state):
    import msvcrt

    state.mkdir(parents=True, exist_ok=True)
    with (state / "control.lock").open("a+b") as handle:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def status(state):
    config = read_json(state / "config.json")
    service = read_json(state / "service.json")
    running = service.get("state") == "ready" and is_up()
    client_rows = Devices(state / "devices.sqlite3").list() if config else []
    for client in client_rows:
        client["recent"] = time() - client["last_seen"] < 35
    local = None if config.get("tailnet_only") else config.get("local")
    return {"running": running, "local": local, "remote": config.get("remote"),
            "tailnet_only": bool(config.get("tailnet_only")),
            "security": ("Set the capture path with Setup_N_CRASH_Mobile.ps1 and open Windows Studio to check it."
                         if config and not capture_path(config).is_file() else
                         "HTTPS only on configured addresses · pairing required" if running else
                         "Select Start server in Windows Settings to make the private endpoint available."
                         if config.get("local") or config.get("remote") else
                         "Configure a LAN certificate or a Tailscale Serve address in Setup"),
            "devices": client_rows}


def configure(args):
    state = args.state
    old = read_json(state / "config.json")
    remote = args.remote.lower().rstrip("/") if args.remote else old.get("remote")
    if remote and not TAILNET.fullmatch(remote):
        raise ValueError("Use the HTTPS .ts.net origin printed by Tailscale Serve (443 or 8443).")
    tailnet_only = args.tailnet_only or bool(old.get("tailnet_only"))
    if tailnet_only and (not remote or args.lan_ip):
        raise ValueError("Tailnet-only mode needs a Tailscale HTTPS address and disables the direct LAN listener.")
    database = args.database or (capture_path(old) if old.get("database") else DATA / "databases" / "capture.sqlite3")
    config = {"source": str(ROOT), "database": str(Path(database).resolve()), "remote": remote,
              "local": old.get("local"), "lan_ip": old.get("lan_ip"), "tailnet_only": tailnet_only}
    result = {}
    with control(state):
        if is_up():
            raise ValueError("Stop the mobile service before changing its configuration.")
        if args.lan_ip:
            from .mobile_tls import issue, private_ipv4

            address = private_ipv4(args.lan_ip)
            config.update(lan_ip=str(address), local=f"https://{address}:{LAN_PORT}")
            if (config["lan_ip"] != old.get("lan_ip") or args.rotate_lan or
                    not all((state / file).exists() for file in ("lan.pem", "lan.key", "N_CRASH_LAN_Root.cer"))):
                result["lan_certificate_sha256"] = issue(state, address)
            result["lan_root"] = str(state / "N_CRASH_LAN_Root.cer")
        write_json(state / "config.json", config)
    return {**result, **status(state)}


def start(state):
    with control(state):
        if is_up():
            if read_json(state / "service.json").get("state") == "ready":
                return status(state)
            raise ValueError("Port 8765 is in use by another companion instance.")
        config = read_json(state / "config.json")
        if config.get("tailnet_only") and (check := diagnose_remote(state, probe_https=False))["status"] != "ready":
            raise ValueError(check["detail"])
        if not config.get("local") and not config.get("remote"):
            raise ValueError("Configure a private HTTPS endpoint with Setup first.")
        if not capture_available(config):
            raise ValueError("The capture database is unavailable. Open Windows Studio and check its database, then run Setup with the correct -Database path.")
        if not (ROOT / "mobile" / "dist" / "index.html").is_file():
            raise ValueError("Build the PWA with Setup first.")
        run = uuid4().hex
        service = state / "service.json"
        write_json(service, {"run": run, "state": "starting"})
        command = [sys.executable, "-m", "n_crash.mobile_runtime", "--state", str(state), "serve", run]
        with (state / "server.log").open("wb") as log:
            process = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
        deadline = monotonic() + 15
        while process.poll() is None and monotonic() < deadline:
            if read_json(service).get("state") == "ready" and is_up():
                return status(state)
            sleep(.15)
        (state / f"stop-{run}").touch()
        raise ValueError(f"Mobile Companion startup failed. Check {state / 'server.log'}.")


def stop(state):
    with control(state):
        record = read_json(state / "service.json")
        if record.get("run") and record.get("state") in ("starting", "ready"):
            (state / f"stop-{record['run']}").touch()
            for _ in range(65):
                if read_json(state / "service.json").get("state") == "stopped":
                    break
                sleep(.15)
            else:
                raise ValueError("Mobile Companion has not acknowledged shutdown. Check its server log.")
        return status(state)


async def serve(state, run):
    import asyncio

    import uvicorn

    from .mobile_api import create_app

    config = read_json(state / "config.json")
    web = ROOT / "mobile" / "dist"
    servers = []
    for address, port, origin, ssl in [
        ("127.0.0.1", LOOPBACK, config.get("remote"), {}),
        (config.get("lan_ip"), LAN_PORT, config.get("local"),
         {"ssl_certfile": str(state / "lan.pem"), "ssl_keyfile": str(state / "lan.key")}),
    ]:
        if address is None or (port == LAN_PORT and config.get("tailnet_only")):
            continue
        app = create_app(capture_path(config), state, web, (origin,) if origin else (), port,
                         require_tailnet=bool(config.get("tailnet_only")))
        server = uvicorn.Server(uvicorn.Config(app, host=address, port=port, proxy_headers=False, access_log=False,
                                             server_header=False, ws="websockets-sansio",
                                             ws_max_size=2048, timeout_graceful_shutdown=4, **ssl))
        servers.append(server)
    workers = [asyncio.create_task(server.serve()) for server in servers]
    flag = state / f"stop-{run}"
    record = state / "service.json"
    try:
        while not any(worker.done() for worker in workers) and not flag.exists():
            if all(server.started for server in servers):
                write_json(record, {"run": run, "state": "ready"})
                break
            await asyncio.sleep(.1)
        while not any(worker.done() for worker in workers) and not flag.exists():
            await asyncio.sleep(.35)
    finally:
        for server in servers:
            server.should_exit = True
        await asyncio.gather(*workers, return_exceptions=True)
        flag.unlink(missing_ok=True)
        if read_json(record).get("run") == run:
            write_json(record, {"run": run, "state": "stopped"})


def pair(state, route):
    from qrcode import make
    from qrcode.image.svg import SvgPathFillImage

    info = status(state)
    if not info["running"] or not info.get(route):
        raise ValueError("Select Start server in Windows Settings and choose a configured private HTTPS endpoint before generating a QR code.")
    origin = info[route]
    code = Devices(state / "devices.sqlite3").ticket(origin)
    link = f"{origin}/#pair={code}"
    qr = make(link, image_factory=SvgPathFillImage)
    return {"code": code, "svg": qr.to_string(encoding="unicode"), "expires": int(time()) + PAIR_SECONDS}


def check_serve_route(origin, settings):
    parsed = urlsplit(origin)
    endpoint = f"{parsed.hostname}:{parsed.port or 443}"
    if settings.get("AllowFunnel", {}).get(endpoint):
        return {"status": "public_route", "detail": "This endpoint is public. Configure private Tailscale Serve before starting the companion."}
    listener = settings.get("TCP", {}).get(str(parsed.port or 443), {})
    route = settings.get("Web", {}).get(endpoint, {}).get("Handlers", {}).get("/", {}).get("Proxy", "")
    if listener.get("HTTPS") is True and route.rstrip("/") == f"http://127.0.0.1:{LOOPBACK}":
        return {"status": "ready", "detail": "Private Tailscale HTTPS forwards to the Windows loopback service."}
    return {"status": "missing_route",
            "detail": f"The private Serve route is missing or points to the wrong target. In Administrator PowerShell run: tailscale serve --bg --https={parsed.port or 443} http://127.0.0.1:{LOOPBACK}"}


def capture_available(config):
    path = capture_path(config)
    if not path.is_file():
        return False
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.25)) as database:
            database.execute("SELECT 1 FROM rounds LIMIT 1").fetchone()
    except (OSError, sqlite3.Error):
        return False
    return True


class PrivateProbe(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def remote_health(origin):
    opener = build_opener(ProxyHandler({}), PrivateProbe())
    with opener.open(origin + "/healthz", timeout=3) as response:
        return json.loads(response.read(1024)).get("service") == "n-crash-mobile"


def diagnose_remote(state, *, probe_https=True):
    config = read_json(state / "config.json")
    origin = config.get("remote")
    if not origin or not TAILNET.fullmatch(origin):
        return {"status": "not_configured", "detail": "Configure the private Tailscale HTTPS address first."}
    installed = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Tailscale" / "tailscale.exe"
    executable = which("tailscale") or (str(installed) if installed.is_file() else None)
    if executable is None:
        return {"status": "tailscale_unavailable", "detail": "Install Tailscale on Windows and sign in to your private tailnet."}
    try:
        result = subprocess.run([executable, "status", "--json"], timeout=4, check=True,
                                capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        network = json.loads(result.stdout)
        if network.get("BackendState") != "Running" or (network.get("Self") or {}).get("Online") is False:
            return {"status": "tailscale_disconnected",
                    "detail": "Open Tailscale on Windows, sign in or reconnect to your tailnet, then run tailscale status."}
        result = subprocess.run([executable, "serve", "status", "--json"], timeout=6, check=True,
                                capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        route = check_serve_route(origin, json.loads(result.stdout) or {})
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return {"status": "diagnostics_unavailable",
                "detail": "Windows could not read Tailscale status. Open Tailscale, then run tailscale status and tailscale serve status."}
    if route["status"] != "ready" or not probe_https:
        return route
    if not capture_available(config):
        return {"status": "database_unavailable",
                "detail": "The capture database is unavailable. Check it in Windows Studio and rerun Setup with the correct -Database path."}
    if not is_up():
        return {"status": "service_stopped",
                "detail": "Private Serve is configured. Select Start server in Windows Settings, then check the remote connection again."}
    try:
        if remote_health(origin):
            return {"status": "ready", "detail": "The private companion URL responded over verified HTTPS from this Windows PC."}
    except (OSError, ValueError, AttributeError):
        pass
    return {"status": "https_unavailable",
            "detail": "The companion is running locally but its private HTTPS URL is unreachable. Check Tailscale MagicDNS, HTTPS and the exact Serve URL, then retry."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=DATA / "mobile")
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("configure")
    setup.add_argument("--database", type=Path)
    setup.add_argument("--remote")
    setup.add_argument("--lan-ip")
    setup.add_argument("--rotate-lan", action="store_true")
    setup.add_argument("--tailnet-only", action="store_true")
    commands.add_parser("start")
    commands.add_parser("stop")
    commands.add_parser("status")
    commands.add_parser("diagnose-remote")
    commands.add_parser("serve").add_argument("run")
    commands.add_parser("pair").add_argument("route", choices=("local", "remote"))
    commands.add_parser("revoke").add_argument("device")
    commands.add_parser("preview-ai-report").add_argument("export", type=Path)
    publish = commands.add_parser("publish-ai-report")
    publish.add_argument("export", type=Path)
    publish.add_argument("--approve", required=True)
    commands.add_parser("unpublish-ai-report").add_argument("id")
    args = parser.parse_args()
    try:
        if args.command == "serve":
            import asyncio
            asyncio.run(serve(args.state, args.run))
            return
        if args.command == "configure":
            value = configure(args)
        elif args.command == "pair":
            value = pair(args.state, args.route)
        elif args.command == "revoke":
            value = {"revoked": Devices(args.state / "devices.sqlite3").revoke(args.device)}
        elif args.command in ("preview-ai-report", "publish-ai-report", "unpublish-ai-report"):
            from .mobile_reports import receipt, unpublish

            value = ({"unpublished": unpublish(args.state, args.id)} if args.command == "unpublish-ai-report"
                     else receipt(args.state, args.export, getattr(args, "approve", None)))
        else:
            value = {"status": status, "diagnose-remote": diagnose_remote, "start": start, "stop": stop}[args.command](args.state)
        print(json.dumps(value, ensure_ascii=True))
    except (OSError, ValueError) as error:
        print(json.dumps({"error": str(error)}), file=sys.stderr)
        raise SystemExit(1) from None
    except sqlite3.Error:
        print(json.dumps({"error": "The local mobile publication store is unavailable. Check its folder and retry."}), file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
