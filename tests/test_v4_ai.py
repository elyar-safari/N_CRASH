from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from threading import Event, Thread
from uuid import uuid4

import pytest

from n_crash import experiments
from n_crash.ai_assistant import AnswerCancelled, Endpoint, ask, delete_key, load_key, research_context, save_key


def test_injected_inference_transport_keeps_authorization_and_sanitizes_unavailable_provider():
    from contextlib import contextmanager
    from urllib.error import URLError

    from n_crash.ai_assistant import InferenceFailure, discover_models

    calls = []

    @contextmanager
    def unavailable(request, *, timeout):
        calls.append((request.get_method(), timeout, bool(request.get_header("Authorization"))))
        raise URLError("Bearer test-private-key, URL https://private.example/not-for-logs")
        yield

    endpoint = Endpoint(url="https://example.invalid/v1", model="fixture", timeout=2, enabled=True)
    with pytest.raises(ValueError, match="Authorize"):
        ask(endpoint, "", key="test-private-key", test=True, transport=unavailable)
    assert not calls
    with pytest.raises(InferenceFailure) as failure:
        ask(endpoint, "", key="test-private-key", test=True, external_authorized=True, transport=unavailable)
    assert failure.value.code == "inference-unavailable"
    assert "private" not in str(failure.value)
    with pytest.raises(InferenceFailure) as failure:
        discover_models(endpoint, key="test-private-key", external_authorized=True, transport=unavailable)
    assert failure.value.code == "inference-model-list"
    assert "private" not in str(failure.value)
    assert calls == [("POST", 2, True), ("GET", 2, True)]


def test_endpoint_opt_in_and_sanitized_loopback(tmp_path):
    seen = []
    canary = "synthetic-token-canary"

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append((self.path, self.headers.get("Authorization"),
                         self.rfile.read(int(self.headers["Content-Length"])).decode()))
            if self.path.startswith("/redirect/"):
                self.send_response(307)
                self.send_header("Location", "/v1/chat/completions")
                self.end_headers()
                return
            body = json.dumps({"choices": [{"message": {"content": f"method:bayesian {canary}"}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            endpoint = Endpoint(url=base + "/v1", model="fixture", enabled=True)
            with pytest.raises(ValueError, match="disabled"):
                ask(replace(endpoint, enabled=False), "Test")
            with pytest.raises(ValueError, match="Authorize"):
                ask(replace(endpoint, url="https://example.invalid/v1"), "Test")
            with pytest.raises(ValueError, match="HTTPS"):
                replace(endpoint, url="http://example.invalid/v1").validate()
            with pytest.raises(ValueError, match="without user"):
                replace(endpoint, url=base + "/v1?password=secret").validate()
            path = tmp_path / "research.sqlite3"
            identifier = experiments.create(path, "password=research-title-does-not-leave", "bayesian",
                                             config=experiments.Configuration(draws=20))
            experiments.request(path, identifier, "queued")
            experiments.run_one(path)
            context = research_context(path, [identifier])
            answer = ask(endpoint, f"Explain Bayesian inference. api_key={canary}", context=context, key=canary)
            assert canary not in answer and "method:bayesian" in answer
            route, auth, message = seen[0]
            assert route == "/v1/chat/completions" and auth == "Bearer " + canary
            assert canary not in message and "research-title-does-not-leave" not in message
            assert f"experiment:{identifier}" in message
            with pytest.raises(ValueError, match="HTTP 307"):
                ask(replace(endpoint, url=base + "/redirect"), "Test", key=canary)
            assert len(seen) == 2
        finally:
            server.shutdown()
            thread.join(timeout=5)


@pytest.mark.skipif(os.name != "nt", reason="Windows Credential Manager fixture")
def test_windows_credential_manager_round_trip():
    target = f"N_CRASH V4 isolated test {uuid4().hex}"
    try:
        assert load_key(target) is None
        save_key(target, "synthetic-fixture-credential")
        assert load_key(target) == "synthetic-fixture-credential"
    finally:
        delete_key(target)
    assert load_key(target) is None


def test_streaming_redacts_split_keys_and_cancels_on_loopback():
    seen = []
    key = "test-credential-split-at-chunks"

    class Stream(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            try:
                for text in ("method:bayesian\n", "Authorization: " + key[:17], key[17:] + "\n", "Done."):
                    packet = {"choices": [{"delta": {"content": text}}]}
                    self.wfile.write(("data: " + json.dumps(packet) + "\n\n").encode())
                    self.wfile.flush()
                if not self.path.startswith("/truncated"):
                    self.wfile.write(b"data: [DONE]\n\n")
            except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
                pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Stream) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            root = f"http://127.0.0.1:{server.server_port}"
            endpoint = Endpoint(url=root + "/v1", model="fixture", enabled=True)
            received = []
            answer = ask(endpoint, "Explain this control.", stream=True, key=key, on_preview=received.append)
            assert received and "method:bayesian" in answer and answer.endswith("Done.")
            assert all(key[:17] not in text for text in [*received, answer])
            assert seen[0]["stream"] is True and key not in json.dumps(seen[0])
            cancel = Event()
            with pytest.raises(AnswerCancelled, match="cancelled"):
                ask(endpoint, "Explain this control.", stream=True, cancel=cancel, on_preview=lambda _: cancel.set())
            with pytest.raises(ValueError, match="completion marker"):
                ask(replace(endpoint, url=root + "/truncated"), "Explain this control.", stream=True, key=key)
        finally:
            server.shutdown()
            thread.join(timeout=5)


def test_failed_reproduction_explanation_cites_checked_archived_differences(tmp_path):
    from n_crash.ai_assistant import evidence_summary
    from n_crash.leakage import canonical
    from n_crash.model_provenance import runtime_versions, state_digest
    from n_crash.storage import utc
    from n_crash.v4_store import transaction
    from n_crash.v4_verification import verify

    path = tmp_path / "research.sqlite3"
    canary = "private-documentation-fixture-canary"
    identifier = experiments.create(path, canary, "bayesian", config=experiments.Configuration(seed=42, draws=20))
    experiments.request(path, identifier, "queued")
    row = experiments.read(path, identifier)["experiment"]
    archived = experiments.calculate(path, row)
    archived["configuration"] = dict(json.loads(row["config"]), seed=43, objective=canary)
    archived["dataset"]["fingerprint"] = "0" * 64
    runtime = runtime_versions()
    archived["runtime"] = dict(runtime, packages=dict(runtime["packages"], numpy="0.0.1"))
    created = utc()
    digest = state_digest([created, archived])
    with transaction(path) as db:
        for state in ("preparing", "running"):
            experiments._transition(db, experiments._lookup(db, identifier), state, "Disposable inconsistency fixture.")
        db.execute("INSERT INTO v4_experiment_results VALUES (?,?,?,?)", (identifier, created, canonical(archived), digest))
        experiments._transition(db, experiments._lookup(db, identifier), "completed", "Disposable inconsistency fixture.")

    report = verify(path, identifier)
    assert not report["passed"] and not report["same_runtime_packages"]
    assert not report["checks"]["configuration_identity"] and not report["checks"]["dataset_identity"]
    assert report["checks"]["reproduced_calculation"]
    changes = report["reproduction_differences"]
    assert changes["configuration"]["changed_fields"] == ["objective", "seed"]
    assert changes["dataset"]["changed_fields"] == ["fingerprint"]
    assert changes["packages"]["changed_names"] == ["numpy"]
    context = research_context(path, [identifier])
    answer = evidence_summary(context)
    assert canary not in json.dumps(context) and canary not in answer
    assert all(f"Checked {kind} difference" in answer for kind in ("configuration", "dataset", "packages"))
    assert all(entry["archived_sha256"] in answer and entry["replayed_sha256"] in answer for entry in changes.values())
    assert f"experiment:{identifier}" in answer
    assert experiments.read(path, identifier)["result_sha256"] == digest
    (tmp_path / "checked-differences.json").write_text(json.dumps({"result_sha256": digest,
        "checks": report["checks"], "reproduction_differences": changes, "explanation": answer}, indent=2), encoding="utf-8")


def test_assistant_exposes_exact_discrepancy_for_matched_archives(tmp_path):
    from n_crash.ai_assistant import evidence_summary
    from n_crash.leakage import canonical
    from n_crash.model_provenance import runtime_versions, state_digest
    from n_crash.storage import utc
    from n_crash.v4_store import transaction
    from n_crash.v4_verification import verify

    path = tmp_path / "research.sqlite3"
    config = experiments.Configuration(seed=42, draws=20)
    before = experiments.create(path, "Disposable reference", "bayesian", config=config)
    experiments.request(path, before, "queued")
    assert experiments.run_one(path, thread_ceiling=1) == before
    archived = experiments.read(path, before)
    baseline_hits = archived["result"]["calculation"]["findings"]["hits"]
    modified = experiments.create(path, "Disposable discrepancy", "bayesian", config=config)
    experiments.request(path, modified, "queued")
    row = experiments.read(path, modified)["experiment"]
    revised = experiments.calculate(path, row)
    revised["calculation"]["findings"]["hits"] += 1
    revised.update(configuration=json.loads(row["config"]), runtime=runtime_versions())
    created = utc()
    digest = state_digest([created, revised])
    with transaction(path) as db:
        for state in ("preparing", "running"):
            experiments._transition(db, experiments._lookup(db, modified), state, "Disposable discrepancy fixture.")
        db.execute("INSERT INTO v4_experiment_results VALUES (?,?,?,?)", (modified, created, canonical(revised), digest))
        experiments._transition(db, experiments._lookup(db, modified), "completed", "Disposable discrepancy fixture.")
    assert not verify(path, modified)["checks"]["reproduced_calculation"]

    other = experiments.create(path, "Different synthetic cohort", "bayesian",
                               config=experiments.Configuration(seed=43, draws=20))
    experiments.request(path, other, "queued")
    assert experiments.run_one(path, thread_ceiling=1) == other
    context = research_context(path, [before, modified, other])
    expected = {"citations": [f"experiment:{before}", f"experiment:{modified}"],
                "numeric_differences": {"hits": [baseline_hits, baseline_hits+1]}, "same_configuration": True}
    assert context["matched_archive_differences"] == [expected]
    summary = evidence_summary(context)
    assert "Configurations match." in summary and f"hits = {baseline_hits} (experiment:{before})" in summary
    assert "Disposable discrepancy" not in summary and "Different synthetic cohort" not in summary
    assert experiments.read(path, before)["result_sha256"] == archived["result_sha256"]
    assert experiments.read(path, modified)["result_sha256"] == digest
    (tmp_path / "matched-archive-difference.json").write_text(json.dumps(expected, indent=2), encoding="utf-8")
