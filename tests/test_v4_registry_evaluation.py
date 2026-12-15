from contextlib import closing
from hashlib import sha256
import json
from threading import Event, Thread

from n_crash import experiments, registry_eval
from n_crash.datasets import DEVELOPMENT_END, create_dataset, load_dataset
from n_crash.feed_rounds import LIVE
from n_crash.formula_builder import Formula, Parameter
from n_crash.formula_registry import definitions, registry_record, registry_records, save_user_formula
from n_crash.research_data import microseconds, utc_text
from n_crash.storage import connect, initialize, save_message
from n_crash.v4_verification import verify


def frozen_registry_fixture(tmp_path):
    capture = tmp_path / "capture.sqlite3"
    research = tmp_path / "research.sqlite3"
    initialize(capture)
    start = microseconds("2025-06-01T10:00:00+00:00")
    with closing(connect(capture)) as db, db:
        db.execute("INSERT INTO capture_sessions VALUES (1,'live',?,NULL,'immutable development fixture')", (utc_text(start),))
        db.execute("INSERT INTO connections VALUES (1,'registry-test',NULL,'local',?,NULL)", (utc_text(start),))
        for index in range(1, 421):
            began = start + index * 12_000_000
            crashed, observed = utc_text(began + 1_000_000), utc_text(began + 2_000_000)
            actual = 1 + (index % 17) * .19
            key = f"feed-{index}"
            db.execute("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                          VALUES (1,?,?,?,?,?,?)""", (key, utc_text(began), utc_text(began), crashed, actual, LIVE))
            body = json.dumps({"type": 1, "target": "OnCrash", "arguments": [{"l": index, "f": actual}]})
            message = save_message(db, 1, "registry-test", index, observed, "incoming", body)
            db.execute("INSERT INTO round_events VALUES (1,?,?)", (key, message))
    dataset = create_dataset(capture, research)
    formula, version = save_user_formula(research, Formula("Lag adjustment", "a+x", parameters=(
        Parameter("a", -1., 1., 0.),)))
    return capture, research, dataset, formula, version


def test_registry_uses_immutable_dataset_and_worker_verification_for_matched_formulas(tmp_path):
    capture, research, dataset, formula, version = frozen_registry_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
    declared = next(row for row in registry_records(research) if row["key"] == formula)
    coefficient, = declared["parameter_settings"]
    assert (coefficient["type"], coefficient["lower"], coefficient["upper"], coefficient["default"]) == ("float64", -1., 1., 0.)
    config = registry_eval.Configuration((
        ("model:Logarithmic regression", "1"), (formula, version),
        ("probability:logistic-regression", "offline-research-2"), ("legacy:streak-median", "1"),
        ("probability:independent-random-reference", "offline-research-2"),
        ("model:Trimmed moving average", "1"), ("model:Rolling state-space level", "1")),
        threshold=2.2, authored_parameters={f"{formula}@{version}": {"a": .125}})
    job = experiments.create(research, "Registry matched evaluation", registry_eval.METHOD,
                             dataset=dataset["id"], config=config)
    assert experiments.read(research, job)["experiment"]["state"] == "draft"
    experiments.request(research, job, "queued")
    assert experiments.run_one(research, thread_ceiling=2) == job
    archive = experiments.read(research, job)
    assert archive["experiment"]["state"] == "completed", archive["experiment"]["detail"]
    calculation = archive["result"]["calculation"]
    groups = calculation["findings"]["comparisons"]
    fit = groups["multiplier"]
    assert fit["dataset"]["id"] == dataset["id"] and fit["dataset"]["cutoff"] == DEVELOPMENT_END
    assert fit["holdout_round_ids"] == groups["probability"]["holdout_round_ids"]
    fitted = [row for row in fit["candidates"] if "training_inputs" in row]
    assert len(fitted) == 3
    for row in fitted:
        inputs = row["training_inputs"]
        assert inputs["columns"] == row["preprocessing"]["columns"]
        assert inputs["imputed_design"]["shape"] == [row["counts"]["train"], len(inputs["columns"])]
        assert inputs["imputed_design"]["missing_count"] == 0
        assert inputs["target"]["shape"] == [row["counts"]["train"]]
    logarithmic = next(row for row in fitted if row["live_key"] == "model:Logarithmic regression")
    optimizer = logarithmic["convergence"]["optimization"]["settings"]["transformed_fit_inputs"]
    assert optimizer["design"]["shape"] == [logarithmic["counts"]["train"], 1]
    point = registry_eval.comparison(fit, "multiplier", "absolute", .3)
    relative = registry_eval.comparison(fit, "multiplier", "relative", 5.)
    assert point["matched_rounds"] > 30 and len(point["profiles"]) == 4
    assert point["matched_rounds"] == relative["matched_rounds"]
    row = point["rows"][0]
    assert row["absolute_error"] == abs(row["actual"] - row["estimate"])
    assert row["relative_error_pct"] == 100 * row["absolute_error"] / row["actual"]
    authored = next(row for row in fit["candidates"] if row["live_key"] == formula)
    assert authored["parameters"] == {"a": .125}
    for key, expected in {"model:Trimmed moving average": ("window", "min_history"),
                          "model:Rolling state-space level": ("process_ratio",)}.items():
        candidate = next(row for row in fit["candidates"] if row["live_key"] == key)
        contract = registry_record(definitions()[key])
        defaults = {row["name"]: row["default"] for row in contract["parameter_definitions"] if "default" in row}
        assert all(defaults[name] == candidate["parameters"][name] for name in expected)
    from math import exp, isclose, log
    from statistics import mean

    _, observations = load_dataset(research, dataset["id"])
    fitted_by_key = {row["live_key"]: row for row in fitted}
    trimmed = fitted_by_key["model:Trimmed moving average"]
    level = fitted_by_key["model:Rolling state-space level"]
    source = {row.identifier: row for row in observations}
    for index, identifier in enumerate(fit["holdout_round_ids"]):
        round_ = source[identifier]
        eligible = [row.multiplier for row in observations if row.session == round_.session and row.available < round_.start]
        ordered = sorted(eligible[-32:])
        cut = len(ordered) // 10
        expected_trimmed = mean(ordered[cut:len(ordered)-cut])
        state = level["parameters"]
        average, uncertainty = log(state["prior"]), state["noise"]
        for value in eligible[-64:]:
            uncertainty += state["noise"] * state["process_ratio"]
            gain = uncertainty / (uncertainty + state["noise"])
            average += gain * (log(value) - average)
            uncertainty *= 1 - gain
        assert isclose(trimmed["holdout"]["point_estimates"][index], expected_trimmed, abs_tol=1e-12)
        assert isclose(level["holdout"]["point_estimates"][index], exp(average), abs_tol=1e-12)
    assert next(row for row in fit["candidates"] if row["live_key"] == "legacy:streak-median")["status"] == "Unavailable"
    probability = registry_eval.comparison(groups["probability"], "probability", "relative", 5.)
    random = next(row for row in groups["probability"]["candidates"] if row.get("negative_control"))
    assert random["parameters"]["seed_sequence"] == [42, 105]
    assert set(random["holdout"]["point_estimates"]) == {0., 1.}
    assert any(row["actual"] == 0 and row["relative_error_pct"] is None and row["within_tolerance"] is None
               for row in probability["rows"])
    receipt = verify(research, job)
    assert receipt["passed"], receipt
    assert receipt["checks"]["exclusive_observation_cutoff"] and receipt["checks"]["reproduced_calculation"]
    assert receipt["checks"]["fitted_input_receipts"]
    assert receipt["result_sha256"] == archive["result_sha256"]
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_registry_running_job_cancellation_uses_existing_worker_state(tmp_path, monkeypatch):
    _, research, dataset, formula, version = frozen_registry_fixture(tmp_path)
    config = registry_eval.Configuration(((formula, version),))
    job = experiments.create(research, "Registry cancellation", registry_eval.METHOD,
                             dataset=dataset["id"], config=config)
    experiments.request(research, job, "queued")
    reached, resume = Event(), Event()

    def next_checkpoint(*args, callback, **kwargs):
        reached.set()
        assert resume.wait(10)
        callback(.25)

    monkeypatch.setattr(registry_eval, "evaluate", next_checkpoint)
    worker = Thread(target=experiments.run_one, args=(research,), daemon=True)
    worker.start()
    assert reached.wait(10) and experiments.read(research, job)["experiment"]["state"] == "running"
    experiments.request(research, job, "cancelling")
    resume.set()
    worker.join(10)
    assert not worker.is_alive()
    archive = experiments.read(research, job)
    assert archive["experiment"]["state"] == "cancelled" and archive["result"] is None


def test_registry_verifies_calendar_inputs_and_preserves_earlier_receipt_scope(tmp_path, monkeypatch):
    from n_crash import adaptive_time

    capture, research, dataset, _, _ = frozen_registry_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
    config = registry_eval.Configuration((("model:Additive calendar splines", "1"),))
    smoothed = adaptive_time.smoothed
    evidence = []

    for case in ("earlier_receipt", "incorrect_digest", "current_receipt"):
        def recorded(*args, **kwargs):
            fit = smoothed(*args, **kwargs)
            settings = fit.convergence["optimization"]["settings"]
            if case == "earlier_receipt":
                del settings["transformed_fit_inputs"]
            elif case == "incorrect_digest":
                settings["transformed_fit_inputs"]["design"]["values_sha256"] = "0" * 64
            return fit

        job = experiments.create(research, case, registry_eval.METHOD, dataset=dataset["id"], config=config)
        experiments.request(research, job, "queued")
        with monkeypatch.context() as installed:
            installed.setattr(adaptive_time, "smoothed", recorded)
            assert experiments.run_one(research, thread_ceiling=1) == job
        frozen = experiments.read(research, job)
        assert frozen["experiment"]["state"] == "completed", frozen["experiment"]["detail"]
        report = verify(research, job)
        assert report["checks"]["reproduced_calculation"], report
        assert report["checks"]["fitted_input_receipts"] == (case != "incorrect_digest")
        assert report["passed"] == (case != "incorrect_digest"), report
        assert experiments.read(research, job)["result_sha256"] == frozen["result_sha256"]
        evidence.append({"case": case, "result_sha256": frozen["result_sha256"], "checks": report["checks"],
                         "passed": report["passed"]})
    assert sha256(capture.read_bytes()).hexdigest() == before
    (tmp_path / "calendar-input-evidence.json").write_text(json.dumps({"dataset": dataset["id"],
        "immutable_capture_sha256": before, "cases": evidence}, indent=2), encoding="utf-8")


def test_authored_registry_uses_exact_prior_and_replays_legacy_coordinates(tmp_path):
    from dataclasses import asdict

    _, research, dataset, _, _ = frozen_registry_fixture(tmp_path)
    formula, version = save_user_formula(research, Formula("Prior multiplier pole", "1/(x-3.66)", mode="protected"))
    options = asdict(registry_eval.Configuration(((formula, version),)))
    row = {"method": registry_eval.METHOD, "dataset": dataset["id"], "config": json.dumps(options)}
    current = experiments.calculate(research, row)["calculation"]
    assert current["version"] == registry_eval.VERSION
    del options["evaluation_version"]
    legacy = experiments.calculate(research, dict(row, config=json.dumps(options)))["calculation"]
    assert legacy["version"] == registry_eval.LEGACY_VERSION

    current_group = current["findings"]["comparisons"]["multiplier"]
    legacy_group = legacy["findings"]["comparisons"]["multiplier"]
    assert current_group["holdout_round_ids"] == legacy_group["holdout_round_ids"]
    expected = [((int(identifier.split("-")[1]) - 1) % 17 == 14)
                for identifier in current_group["holdout_round_ids"]]
    current_holdout = current_group["candidates"][0]["holdout"]
    assert current_holdout["protection_flags"] == expected and any(expected)
    assert all(estimate is None for estimate, flag in zip(current_holdout["point_estimates"], expected) if flag)
    assert not any(legacy_group["candidates"][0]["holdout"]["protection_flags"])
