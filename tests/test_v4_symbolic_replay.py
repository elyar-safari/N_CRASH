from contextlib import closing
from copy import deepcopy
from dataclasses import asdict, replace
from hashlib import sha256
import json
from sqlite3 import IntegrityError

import numpy as np
import pytest

from n_crash.fitted_replay import restore_candidate
from n_crash.formula_expression import parse
from n_crash.formula_lab import Configuration, Control, experiment, synthetic_rounds
from n_crash.formula_library import COLUMNS, WINDOW, replay_matrix
from n_crash.model_provenance import state_digest
from n_crash.research import FORMULA_VERSION, read_run, save_run
from n_crash.research_data import split_indices
from n_crash.storage import connect, initialize


def test_protected_symbolic_holdouts_reconstruct(tmp_path):
    rounds = synthetic_rounds("known", 19, 700)
    starts = [rounds[0].start + index * 15_000_000 for index in range(len(rounds))]
    rounds = [replace(row, start=start, crash=start + 2_000_000, available=start + 3_000_000)
              for row, start in zip(rounds, starts, strict=True)]
    selected = split_indices(rounds)[0]["holdout"]
    guarded_offset = 10
    altered = selected[guarded_offset] - 1
    rounds[altered] = replace(rounds[altered], multiplier=1.)
    rounds[-1] = replace(rounds[-1], session=2)
    native = parse("log(lag_1)", COLUMNS)
    adapter = parse("log(lag_1)", COLUMNS, gplearn=True)
    config = Configuration(engine="Native", candidates=34, finalists=2, seconds=60, workers=1, methods=())
    generated = experiment(rounds, config, Control(config.seconds), screen_null=False,
                           resume={"trees": [native, adapter], "search": {"external_trees": [adapter]}})
    assert len(generated["candidates"]) == 2
    assert all("holdout" in candidate for candidate in generated["candidates"]), [
        (candidate["method"], candidate["reason"]) for candidate in generated["candidates"]]
    fixture = tmp_path / "symbolic.sqlite3"
    initialize(fixture)
    original = save_run(fixture, generated, asdict(config), FORMULA_VERSION)
    legacy = deepcopy(generated)
    for candidate in legacy["candidates"]:
        del candidate["holdout"]["protection_flags"]
    historical = save_run(fixture, legacy, asdict(config), FORMULA_VERSION)
    pinned = read_run(fixture, original["id"])
    older = read_run(fixture, historical["id"])
    with closing(connect(fixture)) as db, pytest.raises(IntegrityError, match="append-only"):
        db.execute("UPDATE research_runs SET digest=digest WHERE id=?", (original["id"],))
    before = sha256(fixture.read_bytes()).hexdigest()

    matrix, history, _ = replay_matrix(rounds, config.threshold, lambda: None)
    probe, past = matrix[selected], history[selected]
    ids = [rounds[index].identifier for index in selected]
    assert pinned["holdout_round_ids"] == older["holdout_round_ids"] == ids
    lag = probe[:, COLUMNS.index("lag_1")]
    assert np.flatnonzero(lag == 0).tolist() == [guarded_offset]
    assert np.flatnonzero(np.isnan(lag)).tolist() == [len(probe) - 1]
    evidence = {"fixture": "synthetic Formula Laboratory holdout", "dataset_sha256": pinned["dataset"]["sha256"],
                "archive_version": FORMULA_VERSION, "run_id": original["id"], "legacy_run_id": historical["id"],
                "holdout_round_ids": ids, "fixture_sha256_before": before, "candidates": []}
    for candidate, old in zip(pinned["candidates"], older["candidates"], strict=True):
        state, holdout = candidate["parameters"], candidate["holdout"]
        fitted = restore_candidate(fixture, original["id"], candidate["id"])
        result = fitted.evaluate(probe, past, columns=COLUMNS)
        filled = np.where(np.isnan(lag), candidate["preprocessing"]["median_fill"][COLUMNS.index("lag_1")], lag)
        if state["tree"][0] == "log":
            terms = np.log(np.maximum(filled, 1.e-8))
            expected_flags = [i == guarded_offset for i in range(len(ids))]
            assert result["raw"][guarded_offset] < 1. == result["points"][guarded_offset]
        else:
            assert state["tree"][0] == "gp_log"
            terms = np.array([np.log(value) if value > .001 else 0. for value in filled])
            expected_flags = [False] * len(ids)
            assert result["raw"][guarded_offset] == state["intercept"]
        expected = state["intercept"] + state["slope"] * terms
        assert result["indices"] == list(range(len(ids)))
        np.testing.assert_allclose(result["raw"], expected, atol=1.e-12, rtol=1.e-12)
        np.testing.assert_allclose(result["points"], np.maximum(expected, 1.), atol=1.e-12, rtol=1.e-12)
        archived = {"indices": list(range(len(ids))), "raw": holdout["raw_outputs"], "points": holdout["point_estimates"],
                    "guarded": holdout["protection_flags"]}
        assert result == archived
        assert archived["guarded"] == expected_flags
        assert sum(expected_flags) == holdout["numerical"]["protected_rows"] == old["holdout"]["numerical"]["protected_rows"]
        assert "protection_flags" not in old["holdout"]
        legacy_fit = restore_candidate(fixture, historical["id"], old["id"])
        assert legacy_fit.evaluate(probe, past, columns=COLUMNS) == result
        evidence["candidates"].append({"candidate_id": candidate["id"], "operator": state["tree"][0],
                                      "parameter_sha256": fitted.parameter_sha256, "source_record_sha256": fitted.record_sha256,
                                      "archived_trace_sha256": state_digest(archived), "reconstructed_trace_sha256": state_digest(result),
                                      "protected_round_ids": [row for row, flag in zip(ids, expected_flags, strict=True) if flag],
                                      "floored_round_ids": [row for row, value in zip(ids, result["raw"], strict=True) if value < 1.],
                                      "legacy_protected_rows": old["holdout"]["numerical"]["protected_rows"]})
    evidence["fixture_sha256_after"] = sha256(fixture.read_bytes()).hexdigest()
    assert evidence["fixture_sha256_after"] == before
    (tmp_path / "symbolic-replay.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")


def candidate_archive(tmp_path, tree, **changes):
    fixture = tmp_path / "symbolic.sqlite3"
    initialize(fixture)
    parameters = {"tree": tree, "intercept": -.5, "slope": 2.}
    entry = {"id": "fixture", "live_key": f"symbol:{state_digest(tree)[:16]}", "formula_version": "symbolic-1",
             "parameters": parameters, "parameter_sha256": state_digest(parameters),
             "expression": "A stale display label", "preprocessing": {"columns": ["x", "z"], "median_fill": [4., 1.]}}
    archive = save_run(fixture, {"dataset": {"sha256": state_digest("synthetic symbolic probes"),
                                             "cutoff": "2025-01-08T00:00:00+00:00"},
                                 "candidates": [{**entry, **changes}]}, {}, FORMULA_VERSION)
    return fixture, archive["id"]


def test_native_protection_budget_and_missing_input_fill(tmp_path):
    fixture, run_id = candidate_archive(tmp_path, ("div", ("var", "x"), ("var", "z")))
    fit = restore_candidate(fixture, run_id, "fixture")
    probes = np.repeat([[4., 2.]], 100, axis=0)
    probes[:3] = [[np.nan, 4.], [3., 0.], [1., 4.]]
    history = np.full((len(probes), WINDOW), np.nan)
    result = fit.evaluate(probes, history, columns=("x", "z"))
    assert result["raw"][:3] == [1.5, 1.5, 0.]
    assert result["points"][:3] == [1.5, 1.5, 1.]
    assert result["guarded"][:3] == [False, True, False]
    assert sum(result["guarded"]) == 1
    with pytest.raises(ValueError, match="over 1%"):
        fit.evaluate(probes[:-1], history[:-1], columns=("x", "z"))


@pytest.mark.parametrize(("tree", "changes", "error"), [
    (("var", "x"), {"formula_version": "symbolic-2"}, "no verified restorer"),
    (("var", "x"), {"live_key": "symbol:0000000000000000"}, "formula identity"),
    (("var", "x"), {"parameter_sha256": "0" * 64}, "fail their checksum"),
    (("var", "outcome"), {}, "unrecorded feature"),
    (("var", "x", "z"), {}, "operator or arity"),
    (("tan", ("var", "x")), {}, "operator or arity"),
    (("const", True), {}, "invalid constant"),
    (json.loads('["abs", ' * 49 + '["var", "x"]' + ']' * 49), {}, "complexity budget"),
])
def test_reject_incompatible_symbolic_archives(tmp_path, tree, changes, error):
    fixture, run_id = candidate_archive(tmp_path, tree, **changes)
    with pytest.raises(ValueError, match=error):
        restore_candidate(fixture, run_id, "fixture")
