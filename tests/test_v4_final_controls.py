from dataclasses import replace
from contextlib import closing
from hashlib import file_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from math import comb, prod
from threading import Thread
from time import sleep

import numpy as np
import pytest
from sqlite3 import OperationalError

from n_crash import experiments, reliability, v4_store
from n_crash.ai_assistant import Endpoint, ask, research_context
from n_crash.v4_diagnostics import observed_assumptions, predictive_count_checks, spectral_leakage
from n_crash.v4_math import compute
from n_crash.v4_verification import verify
from n_crash.storage import connect, initialize


def test_exact_bayesian_predictive_check_matches_integer_reference():
    calc = compute("bayesian", [1., 1., 3., 4.], threshold=2., prior=(1., 2.), draws=20)
    check = predictive_count_checks(calc)[0]
    dist = [comb(4, i) * prod(range(3, 3 + i)) * prod(range(4, 8 - i)) / prod(range(7, 11)) for i in range(5)]
    mean = sum(i * q for i, q in enumerate(dist))
    assert sum(dist) == pytest.approx(1.)
    assert check["mean_count"] == pytest.approx(mean)
    assert check["variance_count"] == pytest.approx(sum((i - mean)**2 * q for i, q in enumerate(dist)))
    assert check["observed_count_percentile"] == pytest.approx(sum(dist[:3]))
    assert check["predictive_count_95"] == [0, 4]


def test_spectral_leakage_and_assumptions_match_independent_controls():
    index = np.arange(128)
    values = 1. + .25 * np.sin(2 * np.pi * index * 7.4 / len(index))
    observed = spectral_leakage(values)
    peak = round(observed["peak_frequency"] * len(index))
    for name, weights in (("hann", (1. - np.cos(2 * np.pi * index / len(index))) / 2),
                          ("rectangular", np.ones_like(index))):
        dft = np.fft.rfft((values - values.mean()) * weights)
        sums = 2 * np.abs(dft[1:])**2
        sums[-1] /= 2
        outside = np.abs(np.arange(1, len(dft)) - peak) > 2
        assert observed[f"{name}_outside_power_fraction"] == pytest.approx(sums[outside].sum() / sums.sum(), abs=1e-14)
    assert observed["hann_outside_power_fraction"] < observed["rectangular_outside_power_fraction"]
    assert spectral_leakage(np.ones(32)) is None
    assumptions = observed_assumptions([1., 2., 1., 2., 1.], [0, 1_000_000, 2_000_000, 3_000_000, 8_000_000])
    assert assumptions["lag_one_log_correlation"] == pytest.approx(-1.)
    assert assumptions["maximum_start_gap_seconds"] == 5.


def test_ai_fixture_citation_context_timeout_and_recovery(tmp_path):
    fixture = tmp_path / "v4.sqlite3"
    ids = []
    for method in ("bayesian", "simulation"):
        identifier = experiments.create(fixture, f"Synthetic {method}", method, config=experiments.Configuration(draws=20))
        experiments.request(fixture, identifier, "queued")
        experiments.run_one(fixture)
        outcome = verify(fixture, identifier)
        assert outcome["passed"]
        if method == "bayesian":
            assert outcome["posterior_predictive_checks"]
        ids.append(identifier)
    with fixture.open("rb") as stream:
        before = file_digest(stream, "sha256").hexdigest()
    context = research_context(fixture, ids)
    assert [record["citation"] for record in context["archived_experiments"]] == [f"experiment:{item}" for item in ids]
    assert context["archived_experiments"][0]["verified_uncertainty"][0]["meaning"] == "95% posterior credible interval"
    assert context["archived_experiments"][1]["verified_uncertainty"][0]["meaning"].startswith("95% Wilson")
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            if self.path.startswith("/slow"):
                sleep(2.2)
                return
            if self.path.startswith("/unavailable"):
                self.send_response(503)
                self.end_headers()
                return
            text = "experiment:invented" if self.path.startswith("/incorrect") else " ".join(f"experiment:{item}" for item in ids)
            body = json.dumps({"choices": [{"message": {"content": text}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            root = f"http://127.0.0.1:{server.server_port}"
            endpoint = Endpoint(url=root, model="fixture", enabled=True, timeout=2)
            with pytest.raises(ValueError, match="context limit"):
                ask(replace(endpoint, context_chars=1000), "Compare the two archives", context=context)
            assert not received
            for path, error in (("/incorrect", "outside the approved context"), ("/slow", "timed out"),
                                ("/unavailable", "HTTP 503")):
                with pytest.raises(ValueError, match=error):
                    ask(replace(endpoint, url=root + path), "Compare the two archives", context=context)
            answer = ask(endpoint, "Compare the two archives", context=context)
            assert all(item in answer for item in ids)
            assert all(item in json.dumps(received[-1]) for item in ids)
        finally:
            server.shutdown()
            thread.join(timeout=5)
    with fixture.open("rb") as stream:
        assert before == file_digest(stream, "sha256").hexdigest()


def test_migration_rollback_leaves_existing_sidecar_intact(tmp_path, monkeypatch):
    fixture = tmp_path / "research.sqlite3"
    v4_store.initialize(fixture)
    latest = len(v4_store.MIGRATIONS)
    monkeypatch.setattr(v4_store, "MIGRATIONS", (*v4_store.MIGRATIONS,
                        ("CREATE TABLE rollback_evidence(id INTEGER)", "SELECT from invalid syntax")))
    with pytest.raises(OperationalError):
        v4_store.initialize(fixture)
    with closing(connect(fixture, read_only=True)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == latest
        assert db.execute("SELECT name FROM sqlite_schema WHERE name='rollback_evidence'").fetchone() is None
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("PRAGMA foreign_key_check").fetchone() is None


def test_observation_uptime_and_recovery_exclude_deliberate_idle(tmp_path, monkeypatch):
    import psutil

    capture = tmp_path / "capture.sqlite3"
    initialize(capture)
    now = [0.]
    monkeypatch.setattr(reliability, "monotonic", lambda: now[0])
    recorder = reliability.ReliabilityRecorder(capture, tmp_path)
    recorder.connection("connected")
    now[0] = 4.
    recorder.connection("reconnecting")
    now[0] = 9.
    recorder.connection("connected")
    now[0] = 12.
    recorder.connection("idle")
    now[0] = 20.
    recorder.connection("connected")
    now[0] = 22.
    snapshot = recorder.sample(psutil.Process())
    assert snapshot["collector_connected_seconds_this_process"] == 9.
    assert snapshot["collector_recoveries_this_process"] == 1
    assert snapshot["collector_last_recovery_seconds"] == 5.
    assert snapshot["collector_open_interruption_seconds"] is None
