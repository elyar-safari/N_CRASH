from contextlib import closing
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from sqlite3 import IntegrityError
import subprocess
import sys

import numpy as np
import pytest
from sklearn.exceptions import ConvergenceWarning
from threadpoolctl import threadpool_limits

from n_crash import research_models, sequence_models
from n_crash.benchmark_replay import read_benchmark_optimization, restore_benchmark
from n_crash.formula_lab import synthetic_rounds
from n_crash.optimizer_evidence import hmm_stopping
from n_crash.research import read_run, save_run
from n_crash.research_data import fingerprint, make_features, split_indices, utc_text
from n_crash.sequence_models import HMM, NEURAL_MODELS, enable_optional_runtime
from n_crash.storage import connect, initialize


def synthetic_benchmark(path, *, alternating=False):
    originals = synthetic_rounds("known", 19, 420)
    rounds = []
    for index, row in enumerate(originals):
        start = originals[0].start + index * 15_000_000
        multiplier = 1.2 + 2. * (index % 2) if alternating else row.multiplier
        rounds.append(replace(row, start=start, crash=start + 2_000_000, available=start + 3_000_000,
                              session=1 + (index >= 140), multiplier=multiplier))
    initialize(path)
    return rounds


def store(path, rounds, result):
    data = {"rounds": len(rounds), "sha256": fingerprint(rounds), "cutoff": utc_text(rounds[-1].available)}
    return save_run(path, {**result, "dataset": data}, {"threshold": 2., "seed": 42}, research_models.MODEL_VERSION)


def test_verified_optimizer_and_stopping_evidence_preserves_legacy_archive(tmp_path):
    enable_optional_runtime()
    torch = pytest.importorskip("torch")
    hmm = pytest.importorskip("hmmlearn.hmm")
    path = tmp_path / "optimizer.sqlite3"
    rounds = synthetic_benchmark(path, alternating=True)
    with threadpool_limits(limits=1):
        result = research_models.benchmark(rounds, 2., sequence_device="cpu")
    assert result["status"] == "completed" and not result["sequence_models"]["unavailable"], result.get("sequence_models")
    fitted = result["fitted_models"]
    main = fitted["Logistic regression"]["logisticregression"]
    saved = store(path, rounds, result)
    old = deepcopy(result)
    del old["fitted_models"]["Logistic regression"]["logisticregression"]["optimization"]
    for name in (HMM, *NEURAL_MODELS, "Stacked logistic regression", "Platt calibration"):
        del old["fitted_models"][name]["optimization"]
    for name, key in (("Random forest", "randomforestclassifier"), ("Extra trees", "extratreesclassifier")):
        del old["fitted_models"][name][key]["optimization"]
    legacy = store(path, rounds, old)

    fabricated = []
    for name, field, bad_value in ((HMM, "status", "fabricated"), ("LSTM", "convergence_tested", True)):
        bad = deepcopy(result)
        bad["fitted_models"][name]["optimization"]["stopping"][field] = bad_value
        fabricated.append(store(path, rounds, bad))
    incomplete = deepcopy(result)
    del incomplete["fitted_models"]["Logistic regression"]["logisticregression"]["optimization"]["settings"]["fit_intercept"]
    fabricated.append(store(path, rounds, incomplete))
    with closing(connect(path)) as database, pytest.raises(IntegrityError, match="append-only"):
        database.execute("UPDATE research_runs SET digest=digest WHERE id=?", (legacy["id"],))
    before = sha256(path.read_bytes()).hexdigest()

    report = read_benchmark_optimization(path, saved["id"])
    assert len(report["models"]) == 10 and all(model["status"] == "verified" for model in report["models"].values())
    states = report["models"]
    assert states["Logistic regression"]["settings"] == research_models.logistic()[-1].get_params(deep=False)
    stopping = states["Logistic regression"]["stopping"]
    assert stopping["status"] == "completed_without_convergence_warning" and stopping["convergence_warnings"] == []
    assert stopping["iterations"] == main["iterations"]
    assert states["Platt calibration"]["settings"]["C"] == 1.
    assert states["Stacked logistic regression"]["settings"]["C"] == .3
    assert "optimization" in result["negative_control"]["fitted"]["logisticregression"]
    assert all("optimization" in fold["fitted"]["logisticregression"]
               for mode in result["walk_forward"].values() for fold in mode["fitted_folds"])

    train = split_indices(rounds)[0]["train"]
    labels = np.array([row.multiplier >= 2. for row in rounds])
    matrix = make_features(rounds, 2.)[0]
    with threadpool_limits(limits=1):
        reference = research_models.logistic().fit(matrix[train], labels[train])
        reference_hmm = hmm.CategoricalHMM(**states[HMM]["settings"]).fit(
            labels[train].astype(int).reshape(-1, 1), fitted[HMM]["segment_lengths"])
    assert stopping["iterations"] == reference[-1].n_iter_.tolist()
    assert states[HMM]["stopping"]["log_likelihood"] == list(reference_hmm.monitor_.history)
    assert states[HMM]["stopping"]["status"] == "tolerance_met"
    assert not states[HMM]["stopping"]["iteration_limit_reached"]
    assert states[HMM]["settings"]["implementation"] == "scaling"
    assert states[HMM]["settings"]["emissionprob_prior"] == 1.1

    defaults = torch.optim.AdamW([torch.nn.Parameter(torch.ones(1))], lr=sequence_models.SETTINGS["learning_rate"]).defaults
    for name in NEURAL_MODELS:
        settings, stop = (states[name][key] for key in ("settings", "stopping"))
        for key in ("lr", "eps", "weight_decay", "amsgrad", "maximize", "foreach", "fused"):
            assert settings["parameters"][key] == defaults[key]
        assert settings["parameters"]["betas"] == list(defaults["betas"])
        assert stop["status"] == "fixed_epoch_budget" and not stop["convergence_tested"]
        assert stop["optimizer_steps"] == 8 and stop["epoch_losses"] == fitted[name]["training"]["epoch_losses"]
    for item in fabricated:
        with pytest.raises(ValueError, match="conflicts"):
            read_benchmark_optimization(path, item["id"])

    previous = read_benchmark_optimization(path, legacy["id"])
    assert all(model["status"] == "legacy_partial" for model in previous["models"].values())
    assert previous["models"]["Logistic regression"]["recorded"]["solver"] == main["solver"]
    assert "convergence_warnings" not in previous["models"]["Logistic regression"]["recorded"]
    assert "optimization" not in read_run(path, legacy["id"])["fitted_models"][HMM]
    for name in ("Logistic regression", HMM, "LSTM"):
        np.testing.assert_array_equal(restore_benchmark(path, legacy["id"], name).replay_holdout(rounds)["probabilities"],
                                      restore_benchmark(path, saved["id"], name).replay_holdout(rounds)["probabilities"])
    command = subprocess.run([sys.executable, "-m", "n_crash.research", "--database", str(path),
                              "--benchmark-optimization", saved["id"]], check=True, capture_output=True, text=True, timeout=30)
    assert json.loads(command.stdout) == report
    after = sha256(path.read_bytes()).hexdigest()
    assert before == after
    evidence = {"fixture_sha256_before": before, "fixture_sha256_after": after, "legacy": previous, **report}
    (tmp_path / "optimizer-replay.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")


def test_solver_iteration_limits_are_distinguished_from_convergence(tmp_path, monkeypatch):
    enable_optional_runtime()
    pytest.importorskip("hmmlearn")
    path = tmp_path / "optimizer.sqlite3"
    rounds = synthetic_benchmark(path)
    monkeypatch.setitem(sequence_models.SETTINGS, "hmm_iterations", 1)
    monkeypatch.setattr(sequence_models, "NEURAL_MODELS", ())
    monkeypatch.setattr(research_models, "factories", lambda *_: ({"Logistic regression": lambda:
        research_models.logistic().set_params(logisticregression__max_iter=1)}, []))
    with pytest.warns(ConvergenceWarning), threadpool_limits(limits=1):
        result = research_models.benchmark(rounds, 2., sequence_device="cpu")
    saved = store(path, rounds, result)
    before = sha256(path.read_bytes()).hexdigest()
    report = read_benchmark_optimization(path, saved["id"])
    log = report["models"]["Logistic regression"]["stopping"]
    hmm = report["models"][HMM]["stopping"]
    assert log["status"] == hmm["status"] == "iteration_limit"
    assert log["iteration_limit_reached"] and log["convergence_warnings"]
    assert hmm["iteration_limit_reached"] and not hmm["tolerance_met"]
    assert result["fitted_models"][HMM]["convergence"]["converged"]
    assert report["models"]["LSTM"]["status"] == "unavailable"
    assert hmm_stopping({"n_iter": 30, "tol": .001}, 2, [-10., -9.9999])["status"] == "tolerance_met"
    assert hmm_stopping({"n_iter": 30, "tol": .001}, 2, [-10., -11.])["status"] == "objective_decrease"
    after = sha256(path.read_bytes()).hexdigest()
    assert before == after
    evidence = {"fixture_sha256_before": before, "fixture_sha256_after": after, **report}
    (tmp_path / "iteration-limits.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
