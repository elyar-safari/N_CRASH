from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Thread
from types import SimpleNamespace

import numpy as np
import pytest

from n_crash.ai_assistant import Endpoint, ask, discover_models, research_context
from n_crash.fitted_replay import restore_candidate
from n_crash.formula_library import LIBRARY, WINDOW, arima_fit, fit_method
from n_crash.formula_registry import definitions, registry_counts, registry_records
from n_crash.model_provenance import numeric_input_identity, state_digest
from n_crash.optimizer_evidence import OptimizerStopped
from n_crash.research import CATALOG_VERSION, save_run
from n_crash.storage import connect, initialize


@pytest.mark.parametrize("period", [0, 8])
def test_conditional_arima_receipts_and_immutable_replay(tmp_path, period):
    rng = np.random.default_rng(65)
    history = rng.normal(1., .15, (80, WINDOW))
    target = np.exp(history[:, -1] + .4 * (history[:, -1] - history[:, -2]))
    history[10, :-12] = np.nan
    history[20, :-11] = np.nan
    method = next(item for item in LIBRARY if item.kind == "arima" and item.settings[-1] == period)
    fit = fit_method(method, np.empty((80, 0)), history, target, 65)
    evidence = fit.convergence["optimization"]
    assert evidence["settings"]["initial"] == [0.] * (3 if period else 2)
    assert evidence["settings"]["seasonal_period"] == period
    assert evidence["stopping"]["converged"]
    indices = np.array([index for index in range(80) if index != 20])
    windows = np.column_stack((history[indices, -32:], np.log(target[indices])))
    starts = np.array([20 if index == 10 else 0 for index in indices])
    observed_inputs = {"conditional_windows": numeric_input_identity(windows),
                       "source_rows": numeric_input_identity(indices), "first_finite_positions": numeric_input_identity(starts)}
    assert evidence["settings"]["transformed_fit_inputs"] == observed_inputs
    independent = (np.log(target[indices]) - history[indices, -1]) ** 2
    assert evidence["stopping"]["initial_cost"] == pytest.approx(sum(independent) / 2.)
    with pytest.raises(OptimizerStopped) as stopped:
        arima_fit(history, target, period, max_evaluations=1)
    assert stopped.value.evidence["stopping"]["status"] == "evaluation_limit"
    assert not stopped.value.evidence["stopping"]["converged"]
    assert stopped.value.evidence["settings"]["transformed_fit_inputs"] == observed_inputs
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    key = f"model:{method.name}"
    candidate = {"id": "fit", "live_key": key, "formula_version": definitions()[key].version,
                 "parameters": fit.parameters, "parameter_sha256": state_digest(fit.parameters),
                 "convergence": fit.convergence, "preprocessing": {"columns": ["probe"], "median_fill": [1.]}}

    def save(item):
        return save_run(path, {"dataset": {"sha256": state_digest("synthetic ARIMA probes"),
                                          "cutoff": "2025-01-02T00:00:00+00:00"},
                               "candidates": [item]}, {}, CATALOG_VERSION)["id"]

    accepted = save(candidate)
    wrong = dict(evidence, stopping=dict(evidence["stopping"], final_coefficients=[.95] * len(fit.parameters["coefficients"])))
    rejected = save(dict(candidate, convergence={"optimization": wrong}))
    earlier_settings = {key: value for key, value in evidence["settings"].items() if key != "transformed_fit_inputs"}
    earlier = save(dict(candidate, convergence={"optimization": dict(evidence, settings=earlier_settings)}))
    checksum = sha256(path.read_bytes()).hexdigest()
    probe = np.ones((3, 1))
    expected, _ = fit.predict(probe, history[:3])
    for archive in (accepted, earlier):
        replay = restore_candidate(path, archive, "fit")
        assert replay.evaluate(probe, history[:3], columns=("probe",))["raw"] == expected.tolist()
    with pytest.raises(ValueError, match="receipt conflicts"):
        restore_candidate(path, rejected, "fit")
    assert sha256(path.read_bytes()).hexdigest() == checksum
    (tmp_path / "arima-fit-evidence.json").write_text(json.dumps({"period": period, "archive_sha256": checksum,
        "older_fit_reproduced": True, "normal_fit": evidence, "budget_limited_fit": stopped.value.evidence},
        indent=2), encoding="utf-8")


def test_model_discovery_and_selected_evidence_remain_local(tmp_path):
    seen = []

    class Fixture(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def respond(self, data):
            body = json.dumps(data).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            assert self.path == "/v1/models"
            seen.append("discovery")
            self.respond({"data": [{"id": "test-model"}, {"id": "test-model"}, {"id": "invalid model"}, {}]})

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            context = json.loads(request["messages"][1]["content"].split("\n", 1)[1])
            seen.append(context)
            references = context["formula"]["citation"], context["diagnostics"][0]["citation"]
            self.respond({"choices": [{"message": {"content": " ".join(references)}}]})

    with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            endpoint = Endpoint(url=f"http://127.0.0.1:{server.server_port}/v1", enabled=True)
            with pytest.raises(ValueError, match="Authorize"):
                discover_models(replace(endpoint, url="https://example.invalid/v1"))
            assert not seen
            assert discover_models(endpoint) == ("test-model",)
            context = research_context(tmp_path / "read-only.sqlite3", formula="stat:historical-median",
                                       diagnostics=[{"detail": "private-token-marker"}])
            endpoint = replace(endpoint, model="test-model")
            with pytest.raises(ValueError, match="context limit"):
                ask(replace(endpoint, context_chars=1000), "x" * 2000, context=context)
            reply = ask(endpoint, "Cite the selected formula and explain the diagnostic.", context=context)
            assert "formula:" in reply and "diagnostic:recent-1" in reply
            assert "private-token-marker" not in json.dumps(seen)
            assert all(not file.is_file() for file in tmp_path.iterdir())
        finally:
            server.shutdown()
            worker.join(5)


def test_registry_count_reads_all_authored_versions_without_modifying_storage(tmp_path):
    from n_crash.formula_builder import Formula
    from n_crash.formula_registry import save_user_formula

    path = tmp_path / "research.sqlite3"
    assert registry_counts(path) == {"built_in": len(definitions()), "authored": 0, "versions": 0}
    assert not path.exists()
    formula = Formula("Fixture", "x + 1")
    key, _ = save_user_formula(path, formula)
    save_user_formula(path, formula, key)
    checksum = sha256(path.read_bytes()).hexdigest()
    assert registry_counts(path) == {"built_in": len(definitions()), "authored": 1, "versions": 2}
    records = registry_records(path)
    assert all(row["implementation"] and row["input_definitions"] for row in records if row["key"] in definitions())
    assert sum(row["key"] == key for row in records) == 2
    for row in records:
        assert (row["description"] and row["domain"] and row["precision"] and row["complexity"]
                and row["implementation"] and row["input_definitions"] and row["missing"]
                and row["validation_status"] and row["reproducibility_status"])
    authored = [row for row in records if row["key"] == key]
    assert all(row["validation_status"] == "user_authored_unvalidated" for row in authored)
    assert all(row["reproducibility_status"] == "exact_definition_available" for row in authored)
    arima = next(row for row in records if row["key"].startswith("model:") and row["complexity"].get("training_windows"))
    assert arima["parameter_definitions"][0]["lower"] == -.95
    assert sha256(path.read_bytes()).hexdigest() == checksum


def test_storage_diagnostics_exclude_future_payloads_and_report_corruption(tmp_path):
    from n_crash.datasets import DEVELOPMENT_END, storage_evidence

    path = tmp_path / "capture.sqlite3"
    initialize(path)
    before = "2025-01-01T00:00:00.000000+00:00"
    with closing(connect(path)) as database, database:
        database.execute("INSERT INTO capture_sessions VALUES (1,'live',?,NULL,'fixture')", (before,))
        database.execute("INSERT INTO connections VALUES (1,'fixture',NULL,'(local)',?,NULL)", (before,))
        for identifier, date in ((1, before), (2, DEVELOPMENT_END)):
            database.execute("INSERT INTO raw_messages VALUES (?,1,'fixture',?,?,'in','text',NULL)",
                             (identifier, identifier, date))
            database.execute("INSERT INTO parsed_events VALUES (?,0,'fixture','fixture','invalid JSON')", (identifier,))
        database.execute("DROP INDEX parsed_target")
        database.execute("DROP INDEX raw_observed")
        database.execute("CREATE INDEX raw_observed ON raw_messages(session_id)")
        database.execute("PRAGMA user_version=12")
    signature = sha256(path.read_bytes()).hexdigest()
    audit = storage_evidence(path, DEVELOPMENT_END)
    assert audit["integrity"] == "ok" and audit["observed_schema"] == 12
    assert audit["missing_indexes"] == ["parsed_target"] and audit["foreign_key_valid"]
    assert audit["normalization"] == {"parsed_before_cutoff": 1, "malformed": 1}
    assert audit["parsed_issues"] == [{"message_id": 1, "ordinal": 0, "observed": before,
                                       "classification": "quarantined", "reason": "malformed_parsed_payload"}]
    assert audit["inconsistent_indexes"]["raw_observed"] == {"expected": ["observed"], "observed": ["session_id"]}
    assert sha256(path.read_bytes()).hexdigest() == signature
    invalid = tmp_path / "corrupt.sqlite3"
    invalid.write_bytes(b"not SQLite" * 32)
    assert storage_evidence(invalid)["integrity"] == "failed"


def test_cuda_allocation_refusal_retries_on_cpu_with_actual_device_recorded(monkeypatch):
    from n_crash import sequence_models

    sequence_models.enable_optional_runtime()
    torch = pytest.importorskip("torch")
    monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
    monkeypatch.setattr(torch.cuda, "get_device_name", lambda: "Disposable CUDA refusal fixture")
    monkeypatch.setattr(sequence_models, "NEURAL_MODELS", ("probe",))
    monkeypatch.setattr(sequence_models, "sequence_starts", lambda rows: np.arange(len(rows)))
    monkeypatch.setattr(sequence_models, "hmm_predictions", lambda *args, **kwargs: np.array([.5]))
    calls = []

    def fake_fit(_torch, name, features, target, train, score, begins, actual, seed, cancel, *, receipt, diagnostics):
        calls.append(actual)
        if actual == "cuda":
            raise torch.cuda.OutOfMemoryError("injected refusal")
        receipt["device"] = actual
        diagnostics["optimization"] = {"fixture": True}
        return np.array([.25])

    monkeypatch.setattr(sequence_models, "neural_predictions", fake_fit)
    probabilities, unavailable, runtime = sequence_models.sequence_predictions(
        [None] * 4, np.ones((4, 2)), np.array([0, 1, 0, 1]), np.array([0, 1, 2]), np.array([3]), "cuda", 69, None)
    assert calls == ["cuda", "cpu"]
    assert not unavailable and probabilities["probe"].tolist() == [.25]
    assert runtime["models"]["probe"] == runtime["fitted_models"]["probe"]["training"]["device"] == "cpu"
    assert runtime["fallbacks"]["probe"] == {"from": "cuda", "to": "cpu", "reason": "cuda_out_of_memory"}


def test_queued_jobs_remain_unclaimed_under_pressure_and_cache_is_scoped(tmp_path, monkeypatch):
    from n_crash import experiments, v4_health
    from n_crash.storage import connection_cache

    capture = tmp_path / "capture.sqlite3"
    initialize(capture)
    profile = v4_health.resources("Low resource")
    balanced = v4_health.resources("Balanced")
    assert balanced.idle_poll_seconds == 2
    monkeypatch.setattr(v4_health.psutil, "virtual_memory",
                        lambda: SimpleNamespace(available=32 * 2**20, total=8192 * 2**20))
    assert not profile.ready() and profile.idle_poll_seconds == 5
    research = tmp_path / "research.sqlite3"
    item = experiments.create(research, "Synthetic queue fixture", "simulation")
    experiments.request(research, item, "queued")
    waits = []
    monkeypatch.setattr(experiments, "sys", SimpleNamespace(platform="fixture"))
    monkeypatch.setattr(v4_health, "load_resource_profile", lambda _: profile)
    experiments.worker_loop(research, tmp_path / "unused.json",
                            SimpleNamespace(is_set=lambda: bool(waits), wait=waits.append))
    assert waits == [5]
    assert experiments.read(research, item)["experiment"]["state"] == "queued"
    with closing(connect(capture, read_only=True)) as database:
        ordinary = database.execute("PRAGMA cache_size").fetchone()[0]
    with connection_cache(profile.cache_mib * 1024), closing(connect(capture, read_only=True)) as database:
        assert database.execute("PRAGMA cache_size").fetchone()[0] == -profile.cache_mib * 1024
    with closing(connect(capture, read_only=True)) as database:
        assert database.execute("PRAGMA cache_size").fetchone()[0] == ordinary
    assert experiments.claim(research, "first-worker") == item
    assert experiments.claim(research, "second-worker") is None
