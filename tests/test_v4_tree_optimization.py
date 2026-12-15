from hashlib import file_digest
import json

import numpy as np
import pytest
from threadpoolctl import threadpool_limits

from n_crash.benchmark_replay import BOOSTERS, FORESTS, read_benchmark_optimization, restore_benchmark
from n_crash.optimizer_evidence import tree_stopping
from n_crash.research import save_run
from n_crash.research_data import Round, fingerprint, make_features, split_indices, utc_text
from n_crash.research_models import MODEL_VERSION, benchmark, factories, fit_predict
from n_crash.storage import initialize


def test_tree_optimizer_receipts_reconcile_native_settings_and_holdout(tmp_path):
    rng = np.random.default_rng(617)
    rounds = [Round(f"synthetic-tree-{i}", i * 12_000_000, i * 12_000_000 + 1,
                    i * 12_000_000 + 2, float(1. + rng.lognormal()), 1) for i in range(420)]
    with threadpool_limits(limits=2):
        result = benchmark(rounds, 2., optional=True)
    assert result["status"] == "completed", result.get("reason")
    expected = {*BOOSTERS, *FORESTS} - set(result["unavailable_optional_models"])
    assert expected <= result["fitted_models"].keys(), result["model_failures"]
    fixture = tmp_path / "tree-optimization.sqlite3"
    initialize(fixture)
    archive = save_run(fixture, {**result, "dataset": {"rounds": len(rounds), "sha256": fingerprint(rounds),
                    "cutoff": utc_text(rounds[-1].available)}}, {"threshold": 2., "seed": 42}, MODEL_VERSION)
    with fixture.open("rb") as stream:
        before = file_digest(stream, "sha256").hexdigest()
    evidence = read_benchmark_optimization(fixture, archive["id"])
    matrix = make_features(rounds, 2.)[0]
    labels = np.array([row.multiplier >= 2. for row in rounds])
    parts = split_indices(rounds)[0]
    comparisons = {}
    for name in sorted(expected):
        receipt = evidence["models"][name]
        assert receipt["status"] == "verified" and receipt["settings"]["requested_rounds"] == 48
        assert receipt["settings"]["training_rows"] == len(parts["train"])
        assert receipt["stopping"]["status"] in ("fixed_round_budget", "backend_stopped_before_budget")
        assert receipt["stopping"]["objective_history_available"] is (name == "CatBoost")
        with threadpool_limits(limits=2):
            reference = fit_predict(factories(42, True)[0][name], matrix, labels, parts["train"], parts["holdout"], impute=True)
        replay = restore_benchmark(fixture, archive["id"], name).replay_holdout(rounds)
        np.testing.assert_allclose(replay["probabilities"], reference, rtol=0, atol=1e-12)
        assert replay["archive_trace_verified"]
        comparisons[name] = replay["max_absolute_difference"]
    with fixture.open("rb") as stream:
        after = file_digest(stream, "sha256").hexdigest()
    assert before == after
    (tmp_path / "tree-optimizer-evidence.json").write_text(json.dumps({**evidence, "fixture_sha256_before": before,
        "fixture_sha256_after": after, "holdout_max_difference": comparisons}, indent=2), encoding="utf-8")


def test_tree_stop_classification_preserves_backend_unknowns():
    assert tree_stopping(48, 48, None, False, {})["status"] == "fixed_round_budget"
    assert tree_stopping(48, 3, None, False, {})["status"] == "backend_stopped_before_budget"
    assert tree_stopping(48, 3, 2, True, {})["status"] == "backend_reported_early_stop"
    with pytest.raises(ValueError, match="Invalid archived"):
        tree_stopping(48, 49, None, False, {})
