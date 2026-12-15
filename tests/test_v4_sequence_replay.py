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
from threadpoolctl import threadpool_limits

from n_crash import sequence_models
from n_crash.benchmark_replay import PROBABILITY_TOLERANCE, restore_benchmark
from n_crash.formula_lab import synthetic_rounds
from n_crash.research import run_research, save_run
from n_crash.research_data import FEATURES, fingerprint, make_features, split_indices, utc_text
from n_crash.research_models import MODEL_VERSION, benchmark
from n_crash.sequence_models import HMM, NEURAL_MODELS, enable_optional_runtime
from n_crash.storage import connect, initialize


def causal_rounds():
    seed = synthetic_rounds("known", 19, 420)
    rounds = []
    for index, row in enumerate(seed):
        start = seed[0].start + (12 * index + 75 * (index >= 356)) * 1_000_000
        rounds.append(replace(row, start=start, crash=start + 1_000_000, available=start + 2_000_000,
                              session=1 + (index >= 370)))
    rounds[386] = replace(rounds[386], available=rounds[387].start)
    return rounds


def save_benchmark(path, rounds, result):
    cutoff = utc_text(rounds[-1].available)
    return save_run(path, {**result, "dataset": {"rounds": len(rounds), "sha256": fingerprint(rounds), "cutoff": cutoff}},
                    {"threshold": 2., "seed": 42}, MODEL_VERSION)


def reference_hmm(state, rounds, holdout):
    initial, transition, emissions = (np.asarray(state[key]) for key in ("initial", "transitions", "emissions"))
    scores = []
    for index in holdout:
        start = index
        while start > max(0, index - 16):
            prior, current = rounds[start - 1:start + 1]
            if prior.session != current.session or current.start - prior.crash > 60_000_000:
                break
            start -= 1
        posterior = initial.copy()
        for past in rounds[start:index]:
            if past.available < rounds[index].start:
                posterior *= emissions[:, int(past.multiplier >= 2.)]
                posterior /= np.sum(posterior)
            posterior = posterior @ transition
        scores.append(posterior @ emissions[:, 1])
    return scores


def test_archived_benchmark_hmm_replays_exact_causal_holdout(tmp_path, monkeypatch):
    enable_optional_runtime()
    pytest.importorskip("hmmlearn")
    monkeypatch.setattr(sequence_models, "NEURAL_MODELS", ())
    rounds = causal_rounds()
    with threadpool_limits(limits=1):
        result = benchmark(rounds, 2., sequence_device="cpu")
    assert result["status"] == "completed" and HMM in result["fitted_models"]
    fixture = tmp_path / "sequence.sqlite3"
    initialize(fixture)
    archive = save_benchmark(fixture, rounds, result)
    older = save_benchmark(fixture, rounds, {key: value for key, value in result.items() if key != "holdout_replay"})
    changed = deepcopy(result)
    changed["fitted_models"][HMM]["transitions"][0] = [1., 1.]
    corrupt = save_benchmark(fixture, rounds, changed)
    with closing(connect(fixture)) as db, pytest.raises(IntegrityError, match="append-only"):
        db.execute("UPDATE research_runs SET digest=digest WHERE id=?", (archive["id"],))
    before = sha256(fixture.read_bytes()).hexdigest()

    fitted = restore_benchmark(fixture, archive["id"], HMM)
    replay = fitted.replay_holdout(rounds)
    holdout = split_indices(rounds)[0]["holdout"]
    assert replay["archive_trace_verified"] and replay["max_absolute_difference"] == 0.
    np.testing.assert_array_equal(replay["probabilities"], result["holdout_replay"]["probabilities"][HMM])
    state = result["fitted_models"][HMM]
    independent = reference_hmm(state, rounds, holdout)
    np.testing.assert_allclose(replay["probabilities"], independent, rtol=0., atol=1e-15)
    initial = np.asarray(state["initial"]) @ np.asarray(state["emissions"])[:, 1]
    assert replay["probabilities"][holdout.index(356)] == pytest.approx(initial, abs=1e-15)
    assert replay["probabilities"][holdout.index(370)] == pytest.approx(initial, abs=1e-15)
    late_change = list(rounds)
    late_change[386] = replace(rounds[386], multiplier=3. if rounds[386].multiplier < 2. else 1.2)
    assert reference_hmm(state, late_change, [387]) == reference_hmm(state, rounds, [387])
    assert reference_hmm(state, late_change, [388]) != reference_hmm(state, rounds, [388])
    with pytest.raises(ValueError, match="probe cohort"):
        fitted.replay_holdout(late_change)
    with pytest.raises(ValueError, match="original chronological cohort"):
        fitted.evaluate(make_features(rounds, 2.)[0][holdout], columns=FEATURES)
    with pytest.raises(ValueError, match="sum to one"):
        restore_benchmark(fixture, corrupt["id"], HMM)
    legacy = restore_benchmark(fixture, older["id"], HMM).replay_holdout(rounds)
    assert not legacy["archive_trace_verified"] and legacy["max_absolute_difference"] is None
    np.testing.assert_array_equal(legacy["probabilities"], replay["probabilities"])
    after = sha256(fixture.read_bytes()).hexdigest()
    assert before == after
    evidence = {"run_id": archive["id"], "record_sha256": fitted.record_sha256, "state_sha256": fitted.state_sha256,
                "model": HMM, "device": "cpu", "fixture_sha256_before": before, "fixture_sha256_after": after,
                "legacy_trace_available": legacy["archive_trace_verified"],
                "reset_round_ids": [rounds[index].identifier for index in (356, 370)],
                "delayed_outcome_verified_at": rounds[387].identifier, **replay}
    (tmp_path / "hmm-replay.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")


@pytest.mark.parametrize("device", ("cpu", "cuda"))
def test_archived_neural_benchmark_replays_exact_holdout(tmp_path, device):
    enable_optional_runtime()
    torch = pytest.importorskip("torch")
    pytest.importorskip("hmmlearn")
    if device == "cuda" and not torch.cuda.is_available():
        pytest.skip("CUDA device is unavailable")
    rounds = causal_rounds()
    with threadpool_limits(limits=1):
        result = benchmark(rounds, 2., sequence_device=device)
    assert result["status"] == "completed" and not result["sequence_models"]["unavailable"], result.get("sequence_models")
    training = result["fitted_models"]["Temporal Convolutional Network"]["training"]
    if device == "cuda":
        assert training["cudnn_tf32"] is False
        measured = result["sequence_models"]["cuda_allocator"]
        assert measured["peak_reserved_bytes"] >= measured["peak_allocated_bytes"] > 0
        assert measured["memory_limit_enforced"] is False
    else:
        assert "cudnn_tf32" not in training
        assert "cuda_allocator" not in result["sequence_models"]
    fixture = tmp_path / "sequence.sqlite3"
    initialize(fixture)
    archive = save_benchmark(fixture, rounds, result)
    bad_mask = deepcopy(result)
    bad_mask["fitted_models"]["Temporal Transformer"]["network"]["causal_mask"][0][1] = False
    mismatched = save_benchmark(fixture, rounds, bad_mask)
    before = sha256(fixture.read_bytes()).hexdigest()
    rng_before = torch.get_rng_state().clone()
    evidence = {"run_id": archive["id"], "device": device, "fixture_sha256_before": before, "models": {}}
    derived = ("Simple average", "Weighted average", "Stacked logistic regression", "Platt calibration", "Isotonic calibration")
    with threadpool_limits(limits=1):
        for name in (*NEURAL_MODELS, HMM, *derived):
            fitted = restore_benchmark(fixture, archive["id"], name)
            replayed = fitted.replay_holdout(rounds)
            original = result["holdout_replay"]["probabilities"][name]
            assert replayed["archive_trace_verified"] and len(original) == 76
            if name in (*NEURAL_MODELS, HMM):
                np.testing.assert_array_equal(replayed["probabilities"], original)
                assert replayed["max_absolute_difference"] == 0.
            else:
                np.testing.assert_allclose(replayed["probabilities"], original, rtol=0., atol=PROBABILITY_TOLERANCE)
            evidence["record_sha256"] = fitted.record_sha256
            evidence["models"][name] = {"state_sha256": fitted.state_sha256, **replayed}
    assert torch.equal(torch.get_rng_state(), rng_before)
    with pytest.raises(ValueError, match="causal mask differs"):
        restore_benchmark(fixture, mismatched["id"], "Temporal Transformer")
    after = sha256(fixture.read_bytes()).hexdigest()
    assert after == before
    evidence["fixture_sha256_after"] = after
    (tmp_path / f"neural-{device}-replay.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")


def test_sequence_benchmark_replay_cli_uses_archived_capture(tmp_path):
    enable_optional_runtime()
    pytest.importorskip("torch")
    pytest.importorskip("hmmlearn")
    fixture = tmp_path / "sequence.sqlite3"
    initialize(fixture)
    rounds = causal_rounds()
    first, last = utc_text(rounds[0].start), utc_text(rounds[-1].available)
    with closing(connect(fixture)) as db, db:
        db.execute("INSERT INTO capture_sessions VALUES (1,'recorded',?,?,'synthetic sequence benchmark')", (first, last))
        db.executemany("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                          VALUES (1,?,?,?,?,?,0)""",
                       ((row.identifier, utc_text(row.start), utc_text(row.start), utc_text(row.crash), row.multiplier)
                        for row in rounds))
    with threadpool_limits(limits=1):
        saved = run_research(fixture, 2., cutoff=last, since=first, recorded_session=1, sequence_device="cpu")
    assert saved["status"] == "completed"
    before = sha256(fixture.read_bytes()).hexdigest()
    command = subprocess.run([sys.executable, "-m", "n_crash.research", "--database", str(fixture),
                              "--replay-benchmark", saved["id"], "Temporal Transformer"],
                             check=True, capture_output=True, text=True, timeout=60)
    replayed = json.loads(command.stdout)
    assert replayed["archive_trace_verified"] and replayed["max_absolute_difference"] == 0.
    assert replayed["round_ids"] == saved["holdout_replay"]["round_ids"]
    after = sha256(fixture.read_bytes()).hexdigest()
    assert after == before
    evidence = {"fixture_sha256_before": before, "fixture_sha256_after": after, "device": "cpu", **replayed}
    (tmp_path / "capture-sequence-replay.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
