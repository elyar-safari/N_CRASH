from hashlib import sha256
import json
from threading import Event

import numpy as np
import pytest

from n_crash import ai_assistant, experiments, formula_lab
from n_crash.datasets import DEVELOPMENT_END
from n_crash.model_provenance import numeric_input_identity, state_digest
from n_crash.research import read_run
from n_crash.research_data import split_indices
from n_crash.storage import initialize
from n_crash.v4_diagnostics import information_repeatability, serial_dependence_check
from n_crash.v4_reports import export
from n_crash.v4_verification import verify


@pytest.mark.parametrize("cancel", (False, True))
def test_symbolic_search_receipt_archives_attempts_before_completing(tmp_path, monkeypatch, cancel):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    samples = formula_lab.synthetic_rounds("known", 19, 540)
    monkeypatch.setattr(formula_lab, "load_rounds", lambda *_: (samples, {}))
    config = formula_lab.Configuration(engine="Native", optimizer="Grid", candidates=34, seconds=60,
                                       finalists=2, workers=1, methods=("Arithmetic mean",))
    token = Event()

    def progress(message):
        if cancel and message.startswith("Searching expressions"):
            token.set()

    control = formula_lab.Control(config.seconds, progress=progress, cancel=token)
    run = formula_lab.run_formula_lab(path, config, cutoff=DEVELOPMENT_END, control=control)
    before = sha256(path.read_bytes()).hexdigest()
    reopened = read_run(path, run["id"])
    search = reopened["search"] if cancel else reopened["checkpoint"]["search"]
    assert search["adapter"]["status"] == "native_selected"
    ranking = search["ranking"]
    receipt = ranking["optimization"]
    stopping = receipt["stopping"]
    assert receipt["settings"]["candidate_limit"] == 34
    train = np.asarray(split_indices(samples)[0]["train"])
    matrix, _, _ = formula_lab.replay_matrix(samples, config.threshold, lambda: None)
    target = np.array([row.multiplier for row in samples])
    expected_inputs = []
    for fit, score in formula_lab.inner_folds(samples, train):
        fitted, scored = train[fit], train[score]
        median = formula_lab.imputation(matrix[fitted])
        expected_inputs.append({"training_design": numeric_input_identity(formula_lab.impute(matrix[fitted], median)),
                                "training_target": numeric_input_identity(target[fitted]),
                                "scoring_design": numeric_input_identity(formula_lab.impute(matrix[scored], median)),
                                "scoring_target": numeric_input_identity(target[scored])})
    assert receipt["settings"]["fold_inputs"] == expected_inputs
    assert stopping["trials_sha256"] == state_digest(ranking["trials"])
    assert stopping["attempted"] == len(ranking["trials"])
    assert stopping["objective_history_available"]
    if cancel:
        assert stopping["status"] == "cancelled"
        assert 0 < stopping["attempted"] < 34
        assert reopened["fit_provenance"]["fitted_state"]["location"] == "search"
        assert not reopened["candidates"]
    else:
        assert stopping["status"] == "candidate_limit" and stopping["attempted"] == 34
        assert all(train < (train + score) for train, score in receipt["settings"]["fold_sizes"])
    assert sha256(path.read_bytes()).hexdigest() == before
    (tmp_path / "symbolic-fold-evidence.json").write_text(json.dumps({"immutable_archive_sha256": before,
        "run": run["id"], "optimizer": receipt}, indent=2), encoding="utf-8")


def test_local_assistant_summary_uses_only_selected_sources(tmp_path, monkeypatch):
    def network(*args, **kwargs):
        raise AssertionError("The local evidence renderer attempted a provider connection.")

    monkeypatch.setattr(ai_assistant, "build_opener", network)
    context = ai_assistant.research_context(tmp_path / "no_database.sqlite3", formula="model:Quantile regression",
                                            diagnostics=[{"detail": "token=fixture-secret-value"}])
    context["quality"] = {"citation": "quality:active-audit", "cutoff": DEVELOPMENT_END,
                          "counts": {"verified": 25, "quarantined": 1}}
    summary = ai_assistant.evidence_summary(context)
    assert context["formula"]["citation"] in summary
    assert "pinball loss" in summary
    assert "25 verified, 1 quarantined" in summary and "quality:active-audit" in summary
    assert "diagnostic:recent-1" in summary and "fixture-secret-value" not in summary
    assert not (tmp_path / "no_database.sqlite3").exists()
    with pytest.raises(ValueError, match="Select a formula"):
        ai_assistant.evidence_summary({})


def test_experiment_persists_objective_and_enforces_thread_ceiling(tmp_path, monkeypatch):
    from threadpoolctl import threadpool_info

    path = tmp_path / "research.sqlite3"
    objective = "Estimate [sampling error] < fixture bound"
    config = experiments.Configuration(objective=objective, numerical_threads=6, draws=20, size=24)
    identifier = experiments.create(path, "Thread ceiling fixture", "simulation", config=config)
    experiments.request(path, identifier, "queued")
    real_calculate = experiments.calculate
    observations = []

    def calculate(*args, **kwargs):
        observations.extend(pool["num_threads"] for pool in threadpool_info())
        return real_calculate(*args, **kwargs)

    monkeypatch.setattr(experiments, "calculate", calculate)
    assert experiments.run_one(path, thread_ceiling=1) == identifier
    recorded = experiments.read(path, identifier)
    progress = [item["fraction"] for item in recorded["progress_history"]]
    assert progress[0] == 0 and progress[-1] == 1 and len(progress) >= 3
    assert progress == sorted(progress)
    assert [item["new_state"] for item in recorded["events"]] == ["draft", "queued", "preparing", "running", "completed"]
    assert observations and max(observations) <= 1
    assert recorded["result"]["resource_allocation"] == {"numerical_thread_ceiling": 1,
                                                         "requested_numerical_threads": 6,
                                                         "worker_profile_thread_ceiling": 1}
    requested = experiments.create(path, "Request ceiling fixture", "simulation",
                                   config=experiments.Configuration(numerical_threads=1, draws=20, size=24))
    experiments.request(path, requested, "queued")
    observations.clear()
    assert experiments.run_one(path, thread_ceiling=2) == requested
    assert observations and max(observations) <= 1
    assert experiments.read(path, requested)["result"]["resource_allocation"] == {
        "numerical_thread_ceiling": 1, "requested_numerical_threads": 1, "worker_profile_thread_ceiling": 2}
    outcome = verify(path, identifier)
    assert outcome["checks"]["configuration_identity"]
    for suffix in ("json", "md", "html"):
        target = tmp_path / f"report.{suffix}"
        export(path, identifier, target)
        body = target.read_text(encoding="utf-8")
        if suffix == "json":
            assert json.loads(body)["summary"]["objective"] == objective
        elif suffix == "md":
            assert "Estimate \\[sampling error\\] \\< fixture bound" in body
        else:
            assert "Estimate [sampling error] &lt; fixture bound" in body


def test_independent_distribution_fits_and_serial_assumptions_on_archive(tmp_path):
    from statsmodels.stats.diagnostic import acorr_ljungbox
    import numpy as np

    series = [1., 2.] * 80
    dependence = serial_dependence_check(series)
    lags = dependence["lags"]
    expected = acorr_ljungbox(np.log(series), lags=lags)
    assert dependence["status"] == "dependence_detected"
    assert dependence["statistic"] == pytest.approx(expected.iloc[-1]["lb_stat"], rel=1e-12)
    assert serial_dependence_check([2.] * 40)["status"] == "unavailable"
    path = tmp_path / "research.sqlite3"
    identifier = experiments.create(path, "Distribution reference fixture", "distribution",
                                    config=experiments.Configuration(seed=7, draws=20, synthetic_count=80))
    experiments.request(path, identifier, "queued")
    assert experiments.run_one(path) == identifier
    archived = experiments.read(path, identifier)
    checked = verify(path, identifier)
    assert checked["checks"]["distribution_fit_references"]
    fits = checked["distribution_fit_checks"]
    assert set(fits) == {"lognormal", "exponential", "pareto"}
    for key, entry in fits.items():
        assert entry["training_rows"] == 80 and entry["parameters_match"]
        assert entry["state_sha256"] == state_digest(archived["result"]["calculation"]["findings"]["fits"][key]["parameters"])
        assert .01 <= entry["goodness_of_fit"]["p_value"] <= 1
    assert experiments.read(path, identifier)["result_sha256"] == archived["result_sha256"]


def test_information_uncertainty_and_repeatability_controls():
    import numpy as np

    data = np.array([1., 2.] * 200)
    repeated = information_repeatability(data, 19)
    assert repeated["status"] == "repeated_on_two_development_blocks"
    assert [item["requested_bins"] for item in repeated["binning_sensitivity"]] == [3, 5, 8]
    for definition in repeated["binning_sensitivity"]:
        for part in ("first_development_block", "second_development_block"):
            observed = definition[part]
            assert observed["pairs"] == 199
            assert observed["mutual_information_bits"] == pytest.approx(1., abs=.001)
            assert 0 < observed["block_bootstrap_95_bits"][0] <= observed["block_bootstrap_95_bits"][1] <= 1.
    data[200:] = np.random.default_rng(181).permutation(data[200:])
    assert information_repeatability(data, 19)["status"] == "repetition_not_demonstrated"
    assert information_repeatability([2.] * 150, 19)["status"] == "insufficient_variation_or_pairs"
