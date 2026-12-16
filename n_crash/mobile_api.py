"""Same-origin FastAPI companion for a private HTTPS endpoint."""

import asyncio
from collections import deque
from contextlib import asynccontextmanager, suppress
from datetime import date, time
from pathlib import Path
from sqlite3 import Error as SQLiteError
from time import monotonic
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from typing import Annotated

from .formula_registry import definitions
from .live_times import GROUPS, WINDOWS
from .mobile_auth import COOKIE, SESSION_SECONDS, Devices
from .mobile_data import StudioData, marker
from .mobile_reports import PUBLICATIONS, listing
from .round_comparison import Query as RoundQuery, browse as browse_rounds, compare as compare_rounds, supplied_time
from .round_comparison_export import TYPES as EXCEL_TYPE, export as export_rounds
from .round_id_history import lookup as lookup_round_ids
from .round_explorer import history as explore_rounds
from .storage import connect, utc
from .v4_store import research_path

MAX_CURSOR = 2**63 - 1
LOCAL_MINUTE = r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$"
SECURITY = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'self'; connect-src 'self'; img-src 'self'; "
                               "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Strict-Transport-Security": "max-age=31536000",
}


class PairRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: Annotated[str, StringConstraints(min_length=43, max_length=43)]
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=45)]


class RoundComparisonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference_date: date
    dates: list[date] = Field(default_factory=list, max_length=3660)
    first: date | None = None
    last: date | None = None
    previous: Literal[1, 7, 14, 30, 90] | None = None
    all_dates: bool = False
    mode: Literal["score", "reference", "exact", "window", "chronological", "same-clock", "custom"] = "reference"
    at: str = Field(default="13:00", max_length=15)
    end: str | None = Field(default=None, max_length=15)
    reference_id: str = Field(default="", max_length=21)
    identifier: str = Field(default="", max_length=21)
    minimum: float | None = None
    maximum: float | None = None
    tolerance: int = Field(default=30, strict=True, ge=0, le=86400)
    order: Literal["match", "date", "newest", "difference", "id", "multiplier"] = "match"
    weekday: int | None = Field(default=None, ge=0, le=8)
    offset: int = Field(default=0, ge=0, le=10_000_000)
    limit: int = Field(default=50, ge=1, le=100)
    as_of: str | None = Field(default=None, max_length=40)

    def selection(self):
        return RoundQuery(self.reference_date, tuple(self.dates), self.first, self.last, self.previous, self.all_dates,
                          self.mode, supplied_time(self.at), supplied_time(self.end) if self.end else None,
                          self.reference_id, self.identifier, self.minimum, self.maximum, self.tolerance, self.order, self.weekday)


class Revision:
    def __init__(self):
        self.epoch = uuid4().hex
        self.sequence = 0
        self.condition = asyncio.Condition()

    @property
    def value(self):
        return f"{self.epoch}.{self.sequence}"

    async def watch(self, database, collector_path):
        db = None
        previous = None
        archive = research_path(database)
        archive_wal = archive.with_name(archive.name + "-wal")

        def stamp(path):
            try:
                return path.stat().st_mtime_ns
            except OSError:
                return None

        try:
            while True:
                try:
                    if db is None:
                        db = connect(database, read_only=True)
                        db.execute("PRAGMA busy_timeout=50")
                    capture_version = db.execute("PRAGMA data_version").fetchone()[0]
                except (OSError, SQLiteError):
                    capture_version = None
                    if db is not None:
                        db.close()
                        db = None
                current = (capture_version, marker(collector_path)["state"], stamp(archive), stamp(archive_wal),
                           stamp(collector_path.parent / PUBLICATIONS))
                if current != previous:
                    async with self.condition:
                        self.sequence += 1
                        self.condition.notify_all()
                    previous = current
                await asyncio.sleep(2)
        finally:
            if db is not None:
                db.close()

    async def wait(self, previous):
        async with self.condition:
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.condition.wait_for(lambda: self.value != previous), 5)


def create_app(database: Path, state: Path, web: Path, origins: tuple[str, ...], port=8765, *, require_tailnet=False):
    devices = Devices(state / "devices.sqlite3")
    data = StudioData(database, state)
    revision = Revision()
    host_origins = {urlsplit(origin).netloc.lower(): origin for origin in origins}
    local_host = f"127.0.0.1:{port}"
    attempts = deque()
    sockets = set()

    @asynccontextmanager
    async def lifespan(_app):
        watcher = asyncio.create_task(revision.watch(database, data.collector_path))
        yield
        watcher.cancel()
        with suppress(asyncio.CancelledError):
            await watcher

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    @app.middleware("http")
    async def protect(request, call_next):
        host = request.headers.get("host", "").lower()
        origin = host_origins.get(host)
        if origin is None and not (host == local_host and request.url.path == "/healthz"):
            result = JSONResponse({"detail": "Unknown endpoint"}, 421)
        elif require_tailnet and origin and not request.headers.get("tailscale-user-login", "").strip():
            result = JSONResponse({"detail": "Connect this device to the private tailnet first."}, 403)
        elif request.headers.get("sec-fetch-site") == "cross-site" and request.url.path.startswith("/api/"):
            result = JSONResponse({"detail": "Same-origin access required"}, 403)
        else:
            request.state.mobile_origin = origin
            result = await call_next(request)
        for key, value in SECURITY.items():
            if key == "Content-Security-Policy" and origin:
                socket_origin = origin.replace("https://", "wss://").replace("http://", "ws://")
                value = value.replace("connect-src 'self';", f"connect-src 'self' {socket_origin};")
            result.headers[key] = value
        return result

    @app.exception_handler(SQLiteError)
    async def unavailable(_request, _exc):
        return JSONResponse({"detail": "Windows data is unavailable. On Windows, open Studio and check the configured database, then retry."}, 503)

    def device(request: Request):
        token = request.cookies.get(COOKIE)
        row = devices.lookup(token, request.state.mobile_origin, seen=True)
        if not row:
            detail = ("This device was revoked or its pairing expired. Generate a new pairing QR in Windows Settings."
                      if token else "Pair this installation from Windows Settings.")
            raise HTTPException(401, detail)
        return row

    def require_origin(request):
        if request.headers.get("origin") != request.state.mobile_origin:
            raise HTTPException(403, "Same-origin access required.")

    @app.get("/healthz")
    def health():
        return {"service": "n-crash-mobile", "utc": utc()}

    @app.post("/api/pair")
    async def pair(request: Request, response: Response):
        require_origin(request)
        now = monotonic()
        while attempts and now - attempts[0] > 60:
            attempts.popleft()
        if len(attempts) >= 24:
            raise HTTPException(429, "Try pairing again in one minute.")
        attempts.append(now)
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            raise HTTPException(415, "Send JSON.")
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 1024:
                raise HTTPException(413, "Pairing request too large.")
            body.extend(chunk)
        try:
            submitted = PairRequest.model_validate_json(bytes(body))
        except ValidationError:
            raise HTTPException(422, "Check the pairing code and device name.") from None
        token = await asyncio.to_thread(devices.claim, submitted.code, submitted.label,
                                        request.state.mobile_origin, request.cookies.get(COOKIE))
        if token is None:
            raise HTTPException(401, "Pairing code is invalid, expired or already used. Generate a new QR in Windows Settings and pair within five minutes.")
        response.set_cookie(COOKIE, token, secure=True, httponly=True, samesite="strict",
                            max_age=SESSION_SECONDS, path="/")
        return {"paired": True}

    @app.get("/api/session")
    def info(row=Depends(device)):
        return {"device": row, "revision": revision.value, "as_of_utc": utc()}

    @app.post("/api/logout")
    def logout(request: Request, response: Response, row=Depends(device)):
        require_origin(request)
        devices.revoke(row["id"])
        response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")
        return {"paired": False}

    @app.get("/api/collector", dependencies=[Depends(device)])
    def collector():
        return {"collector": marker(data.collector_path), "as_of_utc": utc()}

    @app.get("/api/overview", dependencies=[Depends(device)])
    def overview(window: int = Query(86400, ge=0), group: int = Query(0, ge=0, lt=len(GROUPS)), temporal: bool = False):
        if window and window not in WINDOWS.values():
            raise HTTPException(422, "Choose a Studio time window.")
        return {**data.overview(window, GROUPS[group], temporal), "revision": revision.value}

    @app.get("/api/rounds", dependencies=[Depends(device)])
    def rounds(limit: int = Query(30, ge=1, le=100), before: int | None = Query(None, ge=0, le=MAX_CURSOR),
               identifier: str = Query("", max_length=64, pattern=r"^(?:feed-[0-9]+)?$"),
               known: str | None = Query(None, pattern=r"^[0-9a-f]{24}$")):
        if (before is None) != (not identifier):
            raise HTTPException(422, "Both cursor fields are required.")
        return {**data.rounds(limit, before, identifier, known), "revision": revision.value, "as_of_utc": utc()}

    @app.get("/api/daily-scores", dependencies=[Depends(device)])
    def daily_scores(day: date | None = Query(None, ge=date(1970, 1, 1), le=date(9998, 12, 31)),
                     start: str | None = Query(None, pattern=LOCAL_MINUTE),
                     end: str | None = Query(None, pattern=LOCAL_MINUTE),
                     window: Literal["last_hour", "last_3_hours"] | None = None,
                     basis: Literal["completion", "start"] = "completion",
                     limit: int = Query(30, ge=1, le=100), order: Literal["newest", "oldest"] = "newest",
                     q: str = Query("", max_length=128), after: int | None = Query(None, ge=-MAX_CURSOR, le=MAX_CURSOR),
                     tie: int | None = Query(None, ge=-MAX_CURSOR, le=MAX_CURSOR)):
        if (after is None) != (tie is None):
            raise HTTPException(422, "Both Daily Scores cursor fields are required.")
        if window and any(value is not None for value in (day, start, end)):
            raise HTTPException(422, "Choose either a rolling window or an Istanbul date and time range.")
        if not window and day is None:
            raise HTTPException(422, "Select an Istanbul date or a rolling window.")
        if (start is None) != (end is None):
            raise HTTPException(422, "Enter both the start time and the end time.")
        if start is not None and start > end:
            raise HTTPException(422, "End time must be at or after start time on the selected date.")
        cursor = (after, tie) if after is not None else None
        return data.daily_scores(day, limit, order, q.strip(), cursor,
                                 start_time=time.fromisoformat(start) if start is not None else None,
                                 end_time=time.fromisoformat(end) if end is not None else None,
                                 hours={"last_hour": 1, "last_3_hours": 3}.get(window), basis=basis)

    @app.get("/api/round-explorer", dependencies=[Depends(device)])
    def round_explorer(start: str = Query("", max_length=32), end: str = Query("", max_length=32),
                       quick: str = Query("", max_length=12), identifier: str = Query("", max_length=21),
                       partial: bool = False, minimum: float | None = None, maximum: float | None = None,
                       id_state: Literal["all", "missing", "duplicate"] = "all",
                       order: Literal["id", "date", "start", "stop", "duration", "score"] = "start",
                       descending: bool = True, page: int = Query(0, ge=0, le=100_000),
                       limit: int = Query(25, ge=1, le=100), as_of: str | None = Query(None, max_length=40)):
        try:
            return explore_rounds(database, start=start, end=end, quick=quick, identifier=identifier, partial=partial,
                                  minimum=minimum, maximum=maximum, id_state=id_state, order=order, descending=descending,
                                  page=page, limit=limit, as_of=as_of)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None

    @app.get("/api/round-id-history", dependencies=[Depends(device)])
    def round_id_history(ids: str = Query(min_length=1, max_length=4000),
                         first: date | None = None, last: date | None = None,
                         order: Literal["id", "newest", "date", "time", "score"] = "id",
                         offset: int = Query(0, ge=0, le=10_000_000), limit: int = Query(50, ge=1, le=100),
                         as_of: str | None = Query(None, max_length=40)):
        try:
            return lookup_round_ids(database, ids, first, last, order, offset, limit, as_of=as_of)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None

    @app.get("/api/round-comparison/reference", dependencies=[Depends(device)])
    def comparison_reference(day: date, at: str | None = Query(None, max_length=15),
                             identifier: str = Query("", max_length=21),
                             offset: int = Query(0, ge=0, le=10_000_000),
                             limit: int = Query(50, ge=1, le=100),
                             as_of: str | None = Query(None, max_length=40)):
        try:
            return browse_rounds(database, day, at=supplied_time(at) if at else None, identifier=identifier,
                                 offset=offset, limit=limit, as_of=as_of)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None

    @app.post("/api/round-comparison", dependencies=[Depends(device)])
    def round_comparison(request: Request, comparison: RoundComparisonRequest):
        require_origin(request)
        try:
            return compare_rounds(database, comparison.selection(), comparison.offset, comparison.limit,
                                  as_of=comparison.as_of)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None

    @app.post("/api/round-comparison/export/{kind}", dependencies=[Depends(device)])
    def comparison_export(kind: Literal["csv", "xlsx"], request: Request, comparison: RoundComparisonRequest):
        require_origin(request)
        try:
            document = export_rounds(database, comparison.selection(), kind, as_of=comparison.as_of)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None

        def chunks():
            with document:
                while data := document.read(64 * 1024):
                    yield data

        media = EXCEL_TYPE if kind == "xlsx" else "text/csv"
        return StreamingResponse(chunks(), media_type=media, headers={
            "Content-Disposition": f'attachment; filename="round-comparison.{kind}"',
        })

    @app.get("/api/database", dependencies=[Depends(device)])
    def database_info():
        return data.database()

    @app.get("/api/registry", dependencies=[Depends(device)])
    def registry(view: Literal["full", "compact"] = "full"):
        items = [vars(definition) for definition in definitions().values()]
        if view == "compact":
            keys = ("key", "name", "family", "version", "description", "validation", "availability", "domain", "implementation")
            items = [{key: item[key] for key in keys} for item in items]
        return {"items": items}

    @app.get("/api/research", dependencies=[Depends(device)])
    def research(limit: int = Query(12, ge=1, le=20), before: int = Query(MAX_CURSOR, ge=1, le=MAX_CURSOR)):
        return data.research(limit, before)

    @app.get("/api/verified-studies", dependencies=[Depends(device)])
    def verified_studies(limit: int = Query(12, ge=1, le=20)):
        return {"items": data.verified_studies(limit)}

    @app.get("/api/ai-reports", dependencies=[Depends(device)])
    def ai_reports(limit: int = Query(6, ge=1, le=8), before: int = Query(MAX_CURSOR, ge=1, le=MAX_CURSOR)):
        return listing(state, limit, before)

    @app.get("/api/estimates", dependencies=[Depends(device)])
    def estimates(limit: int = Query(3, ge=1, le=15), before: int = Query(MAX_CURSOR, ge=1, le=MAX_CURSOR)):
        return data.estimates(limit, before)

    @app.get("/api/legacy", dependencies=[Depends(device)])
    def legacy(limit: int = Query(20, ge=1, le=30), offset: int = Query(0, ge=0, le=10_000_000)):
        return data.legacy(limit, offset)

    @app.get("/api/comparison", dependencies=[Depends(device)])
    def comparison(unit: Literal["absolute", "relative"] = "absolute", tolerance: float = Query(.2, ge=0, le=100),
                   formula: str | None = Query(None, max_length=120), offset: int = Query(0, ge=0, le=10_000_000),
                   size: int = Query(50, ge=1, le=100), day_from: date | None = None, day_to: date | None = None):
        if day_from and day_to and day_from > day_to:
            raise HTTPException(422, "Start date must precede end date.")
        return data.comparison(unit, tolerance, formula, offset, size, day_from, day_to)

    @app.websocket("/api/sync")
    async def sync(socket: WebSocket):
        origin = host_origins.get(socket.headers.get("host", "").lower())
        token = socket.cookies.get(COOKIE)
        if (origin is None or socket.headers.get("origin") != origin
                or require_tailnet and not socket.headers.get("tailscale-user-login", "").strip()):
            await socket.close(code=1008)
            return
        row = await asyncio.to_thread(devices.lookup, token, origin)
        if row is None or row["id"] in sockets or len(sockets) >= 16:
            await socket.close(code=1008)
            return
        sockets.add(row["id"])
        try:
            await socket.accept()
            previous = ""
            while True:
                if not await asyncio.to_thread(devices.lookup, token, origin, seen=True):
                    await socket.close(code=4001)
                    return
                current = revision.value
                await socket.send_json({"type": "revision" if current != previous else "heartbeat",
                                        "revision": current, "as_of_utc": utc()})
                previous = current
                waiting = asyncio.create_task(revision.wait(previous))
                receive = asyncio.create_task(socket.receive())
                try:
                    done, _ = await asyncio.wait({waiting, receive}, return_when=asyncio.FIRST_COMPLETED)
                    if receive in done:
                        if receive.result()["type"] != "websocket.disconnect":
                            await socket.close(code=1008)
                        return
                finally:
                    for task in (waiting, receive):
                        task.cancel()
                    await asyncio.gather(waiting, receive, return_exceptions=True)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            sockets.discard(row["id"])

    @app.get("/")
    def index():
        return FileResponse(web / "index.html")

    app.mount("/", StaticFiles(directory=web), name="mobile")
    return app
