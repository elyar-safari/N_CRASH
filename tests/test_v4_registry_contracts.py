from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import json
import sqlite3

import numpy as np
import pytest

from n_crash.authored_formula_evidence import archive_evaluation
from n_crash.datasets import DEVELOPMENT_END, create_dataset
from n_crash.feed_rounds import LIVE
from n_crash.formula_builder import Formula
from n_crash.formula_registry import definitions, registry_archive_evidence, registry_record, save_user_formula
from n_crash.model_provenance import state_digest
from n_crash.research import CATALOG_VERSION, save_run
from n_crash.research_data import microseconds, utc_text
from n_crash.storage import connect, initialize, save_message


def test_point_contracts_expose_typed_settings_and_input_order():
    methods = definitions()
    contract = registry_record(methods["model:Huber regression"])
    params = {row["name"]: row for row in contract["parameter_definitions"]}
    assert params["epsilon"]["type"] == "float64" and params["epsilon"]["default"] == 1.35
    assert params["coefficients"]["type"] == "float64[]" and "archived order" in params["coefficients"]["meaning"]
    assert [row["position"] for row in contract["input_definitions"]] == list(range(len(contract["features"])))
    assert contract["input_definitions"][0]["unit"] == "natural log of multiplier"
    assert contract["output_types"] == ["point_multiplier"] and contract["implementation_version"] == "1"
    assert "training medians" in contract["missing"]
    gp = registry_record(methods["model:Calendar Gaussian process"])
    gp_params = {row["name"]: row for row in gp["parameter_definitions"]}
    assert gp_params["length_scale"]["default"] == 1. and gp_params["noise_level"]["default"] == .8
    legacy = registry_record(methods["stat:historical-median"])
    assert legacy["fitted_state_availability"] == "archive_required"


def test_benchmark_contracts_expose_actual_settings_and_distinguish_input_families():
    from n_crash.research_models import MINIMUM_PARTITION, MINIMUM_ROUNDS, OPTIONAL_SETTINGS, TREE_SETTINGS, logistic
    from n_crash.sequence_models import HMM_OPTIONS, SETTINGS

    contracts = {item.name: registry_record(item) for item in definitions().values()
                 if item.family == "Threshold probability" and item.key.startswith("probability:")
                 and item.implementation in ("n_crash.research_models:benchmark", "n_crash.sequence_models:sequence_predictions")}
    assert len(contracts) == 19
    for record in contracts.values():
        inputs = record["input_definitions"]
        criteria = record["observation_requirements"]
        assert criteria["minimum_verified_rounds"] == MINIMUM_ROUNDS
        assert criteria["minimum_after_purging_per_partition"] == MINIMUM_PARTITION
        assert criteria["partitions"] == ["train", "validation", "calibration", "holdout"]
        assert inputs and all(item["type"] and item["unit"] for item in inputs)
        assert record["optional_inputs"] == [item["name"] for item in inputs if not item["required"]]
        assert all(item["type"] and item["unit"] for item in record["parameter_definitions"])
        assert record["complexity"]["units"] and record["missing_policy"]["kind"]

    def defaults(name):
        return {item["name"]: item["default"] for item in contracts[name]["parameter_definitions"]}

    model = logistic().steps[-1][1]
    assert all(defaults("Logistic regression")[name] == model.get_params()[name] for name in ("C", "max_iter"))
    for name, settings in {"Random forest": TREE_SETTINGS, "Extra trees": TREE_SETTINGS, **OPTIONAL_SETTINGS}.items():
        assert all(defaults(name)[key] == value for key, value in settings.items())
        assert contracts[name]["complexity"]["tree_budget"] == settings.get("n_estimators", settings.get("iterations"))
    assert all(defaults("Hidden Markov Model")[key] == value for key, value in HMM_OPTIONS.items())
    assert all(defaults("LSTM")[key] == value for key, value in SETTINGS.items() if not key.startswith("hmm_"))
    assert contracts["Hidden Markov Model"]["features"] == ["released threshold sequence"]
    assert contracts["Hidden Markov Model"]["complexity"]["states"] == HMM_OPTIONS["n_components"]
    assert contracts["Platt calibration"]["features"] == ["selected model probability"]
    assert contracts["Weighted average"]["features"] == ["component probabilities"]
    local = contracts["Logistic regression"]
    assert local["missing_policy"]["kind"] == "zero imputation with fitted feature indicators"
    imputer = logistic().steps[0][1]
    probe = imputer.fit_transform([[np.nan, 2.], [1., 3.]])
    np.testing.assert_array_equal(probe, [[0., 2., 1.], [1., 3., 0.]])
    assert local["features"] == local["optional_inputs"]
    assert local["input_definitions"][0]["type"] == "float32"
    assert local["input_definitions"][0]["unit"] == "natural log of multiplier"
    limit = next(item for item in local["parameter_definitions"] if item["name"] == "threshold")
    assert limit["default"] == 2. and limit["lower"] == 1. and limit["upper"] == 1000.
    assert limit["user_editable"] and not limit["lower_inclusive"]


def test_native_point_contracts_cover_registered_inputs_and_fixed_history_limits():
    from n_crash.adaptive_time import GAUSSIAN_PROCESS_MAX_ROWS, SWITCHING_MAX_ITERATIONS, SWITCHING_MIN_ROWS
    from n_crash.formula_catalog import QUICK_KEYS
    from n_crash.formula_forecast import CLOCK_MIN_DATES, CLOCK_WINDOWS
    from n_crash.formula_lab import MINIMUM_PARTITION, MINIMUM_ROUNDS, imputation
    from n_crash.formula_library import LIBRARY, POINT_HMM_OPTIONS, WINDOW, fit_method
    from n_crash.registry_eval import capability
    from n_crash.round_context import BOOSTING_SETTINGS, MIN_CONTEXT_ROUNDS, STAGE_WINDOW_US

    records = {key: registry_record(item) for key, item in definitions().items()}
    point = {key: row for key, row in records.items() if capability(row) == "point"}
    announcements = ("model:Round ID AI", "model:Istanbul calendar AI", "model:Time, date and round ID AI",
                     "model:Time, date and round ID regression")
    assert len(point) == 50
    for key, row in point.items():
        assert row["description"] and row["missing"]
        assert row["missing_policy"]["kind"] and row["complexity"]["units"]
        assert all(item["type"] and item["unit"] for item in row["parameter_definitions"])
        assert all(item["type"] and item["unit"] for item in row["input_definitions"])
        if key not in announcements:
            assert row["observation_requirements"]["minimum_verified_rounds"] == MINIMUM_ROUNDS
            assert row["observation_requirements"]["minimum_after_purging_per_partition"] == MINIMUM_PARTITION

    def defaults(key):
        return {row["name"]: row["default"] for row in point[key]["parameter_definitions"] if "default" in row}

    assert set(QUICK_KEYS) <= point.keys()
    for key in announcements:
        record = point[key]
        assert record["missing_policy"]["kind"] == "verified pre-start local receipt"
        assert record["observation_requirements"]["minimum_verified_training_receipts"] == MIN_CONTEXT_ROUNDS
        assert record["observation_requirements"]["minimum_verified_holdout_receipts"] == 2
        assert record["observation_requirements"]["maximum_announcement_lead_microseconds"] == STAGE_WINDOW_US
        assert not record["optional_inputs"]
    assert defaults(announcements[0])["max_iter"] == BOOSTING_SETTINGS["max_iter"]
    assert defaults(announcements[-1])["quantile"] == .5
    assert defaults("clock")["clock_windows"] == list(CLOCK_WINDOWS)
    assert defaults("clock")["minimum_dates"] == CLOCK_MIN_DATES
    assert point["clock"]["observation_requirements"]["requires_earlier_istanbul_dates"]
    assert point["model:Lognormal distribution fit"]["features"] == ["training multipliers"]
    assert point["model:Huber regression"]["optional_inputs"] == point["model:Huber regression"]["features"]
    assert defaults("model:Hidden Markov model")["n_iter"] == POINT_HMM_OPTIONS["n_iter"]
    assert defaults("model:Markov switching regression")["maxiter"] == SWITCHING_MAX_ITERATIONS
    assert defaults("model:Markov switching regression")["min_training_rows"] == SWITCHING_MIN_ROWS
    assert point["model:Calendar Gaussian process"]["complexity"]["fixed_sizes_or_budgets"]["centers"] == GAUSSIAN_PROCESS_MAX_ROWS
    trimmed = point["model:Trimmed moving average"]
    actual_method = next(row for row in LIBRARY if row.name == trimmed["name"])
    assert trimmed["complexity"]["fixed_sizes_or_budgets"]["window"] == actual_method.settings[1]
    assert trimmed["missing_policy"]["kind"] == "finite trailing outcomes"
    history = np.full((2, WINDOW), np.nan)
    history[1, -actual_method.settings[2]:] = np.log(2.)
    fit = fit_method(actual_method, np.empty((2, 0)), history, np.ones(2), 42)
    predicted, flags = fit.predict(np.empty((2, 0)), history)
    assert np.isnan(predicted[0]) and predicted[1] == 2. and not flags.any()
    np.testing.assert_array_equal(imputation(np.array([[np.nan, 1.], [np.nan, np.nan], [np.nan, 3.]])), [0., 2.])


def test_mixed_development_archive_links_exact_registry_versions_read_only(tmp_path):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    key = "model:Logarithmic regression"
    parameters = {"intercept": 2., "coefficients": [.5], "variables": ["lag_1"], "response": "raw"}
    base = {"id": "known", "live_key": key, "method": "Logarithmic regression", "formula_version": "1",
            "parameters": parameters, "parameter_sha256": state_digest(parameters),
            "preprocessing": {"columns": ["lag_1"], "median_fill": [0.]}, "status": "Rejected"}
    candidates = [base, dict(deepcopy(base), id="bad-state", parameter_sha256="0" * 64),
                  dict(base, id="missing", parameters=None, parameter_sha256=None, status="Unavailable"),
                  dict(base, id="old-state", parameter_sha256=None),
                  dict(base, id="old-key", live_key=None, formula_version=None),
                  dict(base, id="old-version", formula_version="unrecorded")]
    data = {"candidates": candidates, "dataset": {"sha256": state_digest("fixture"), "cutoff": DEVELOPMENT_END}}
    run = save_run(path, data, {}, CATALOG_VERSION)
    sealed = save_run(path, dict(data, dataset=dict(data["dataset"], cutoff="2026-11-28T00:00:00+00:00")), {}, CATALOG_VERSION)
    before = sha256(path.read_bytes()).hexdigest()
    evidence = registry_archive_evidence(path, run["id"])
    assert evidence["dataset_sha256"] == data["dataset"]["sha256"]
    links = {row["candidate_id"]: row for row in evidence["links"]}
    assert links["known"]["identity"] == "exact" and links["known"]["version"] == "1"
    assert links["known"]["fitted_state"] == "reconstruction_verified"
    assert links["known"]["development_verdict"] == "Rejected"
    assert links["bad-state"]["fitted_state"] == "reconstruction_rejected"
    assert links["missing"]["fitted_state"] == "missing"
    assert links["old-state"]["fitted_state"] == "legacy_unverified"
    for identifier in ("old-key", "old-version"):
        assert links[identifier]["identity"] == "unverified_legacy_or_version"
        assert "development_verdict" not in links[identifier]
    with pytest.raises(ValueError, match="preregistered"):
        registry_archive_evidence(path, sealed["id"])
    assert sha256(path.read_bytes()).hexdigest() == before


def test_authored_evaluation_reopens_exact_version_and_checks_domain_on_frozen_dataset(tmp_path):
    capture = tmp_path / "capture.sqlite3"
    sidecar = tmp_path / "development.sqlite3"
    initialize(capture)
    origin = microseconds("2025-01-01T00:00:00+00:00")
    with closing(connect(capture)) as db, db:
        db.execute("INSERT INTO capture_sessions VALUES (1,'live',?,NULL,'fixture')", (utc_text(origin),))
        db.execute("INSERT INTO connections VALUES (1,'fixture',NULL,'local',?,NULL)", (utc_text(origin),))
        for index in range(1, 5):
            start = origin + index * 3_000_000
            key = f"feed-{index}"
            db.execute("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                           VALUES (1,?,?,?,?,?,?)""", (key, utc_text(start), utc_text(start),
                                                       utc_text(start + 1), float(index), LIVE))
            body = json.dumps({"type": 1, "target": "OnCrash", "arguments": [{"l": index, "f": index}]})
            message = save_message(db, 1, "fixture", index, utc_text(start + 2), "incoming", body)
            db.execute("INSERT INTO round_events VALUES (1,?,?)", (key, message))
    dataset = create_dataset(capture, sidecar)
    formula, first = save_user_formula(sidecar, Formula("Ordinary fraction", "x/(x-2)"))
    ordinary_id, ordinary = archive_evaluation(sidecar, formula, first, dataset["id"])
    _, second = save_user_formula(sidecar, Formula("Protected fraction", "log(x-1)+1/(x-2)", mode="protected"), formula)
    protected_id, protected = archive_evaluation(sidecar, formula, second, dataset["id"])
    assert ordinary["guarded"] == 1 and ordinary["agreement_unguarded_finite"] == 3
    assert protected["guarded"] == 2 and protected["agreement_unguarded_finite"] == 2
    assert all(row["verdict"] == "sampled_evaluation_verified" and not row["mismatches"] for row in (ordinary, protected))
    with closing(connect(sidecar)) as db, db:
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            db.execute("UPDATE authored_formula_evaluations SET digest=digest WHERE id=?", (ordinary_id,))
        row = db.execute("SELECT created,payload FROM authored_formula_evaluations WHERE id=?", (ordinary_id,)).fetchone()
        inconsistent = json.loads(row["payload"])
        inconsistent["formula_version"] = second
        bad_id = "a" * 32
        db.execute("INSERT INTO authored_formula_evaluations VALUES (?,?,?,?)",
                   (bad_id, row["created"], json.dumps(inconsistent), state_digest([bad_id, row["created"], inconsistent])))
    before = [sha256(path.read_bytes()).hexdigest() for path in (capture, sidecar)]
    first_evidence = registry_archive_evidence(capture, ordinary_id, research=sidecar)
    second_evidence = registry_archive_evidence(capture, protected_id, research=sidecar)
    for accepted, evaluation, version in ((first_evidence, ordinary, first), (second_evidence, protected, second)):
        assert accepted["dataset_sha256"] == dataset["fingerprint"]
        [link] = accepted["links"]
        assert link["key"] == formula and link["version"] == version and link["identity"] == "exact"
        assert link["independent_evaluation"] == evaluation and link["fitted_state"] == "not_applicable_declared_parameters"
    assert first_evidence["links"][0]["formula_sha256"] != second_evidence["links"][0]["formula_sha256"]
    with pytest.raises(ValueError, match="differs from its frozen version"):
        registry_archive_evidence(capture, bad_id, research=sidecar)
    assert [sha256(path.read_bytes()).hexdigest() for path in (capture, sidecar)] == before
