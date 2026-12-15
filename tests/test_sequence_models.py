from types import SimpleNamespace

import numpy as np
import pytest

from n_crash.research_data import Round
from n_crash.research_models import RANDOM_REFERENCE, benchmark
from n_crash.sequence_models import (
    HMM, NEURAL_MODELS, enable_optional_runtime, forward_hmm, hmm_predictions, sequence_starts, window_indices,
)


def test_sequence_context_and_hmm_respect_session_and_receipt_boundaries():
    rounds = [
        Round("a", 0, 1, 2, 1.5, 1),
        Round("b", 10, 11, 25, 2.5, 1),
        Round("c", 20, 21, 22, 1.5, 1),
        Round("d", 30, 31, 32, 2.5, 2),
        Round("e", 61_000_000, 61_000_001, 61_000_002, 1.5, 2),
    ]
    starts = sequence_starts(rounds)
    assert starts.tolist() == [0, 0, 0, 3, 4]
    indices, valid = window_indices(starts, np.array([2, 3, 4]), lookback=3, previous_only=True)
    assert indices[0][valid[0]].tolist() == [0, 1]
    assert not valid[1:].any()
    model = SimpleNamespace(n_components=2, startprob_=np.array([.5, .5]),
                            transmat_=np.array([[.9, .1], [.2, .8]]),
                            emissionprob_=np.array([[.8, .2], [.1, .9]]))
    score = np.array([2, 3])
    first = forward_hmm(model, rounds, np.array([0, 1, 0, 1, 0]), score, starts)
    changed = forward_hmm(model, rounds, np.array([0, 0, 1, 0, 1]), score, starts)
    assert first == pytest.approx(changed)
    visible_change = forward_hmm(model, rounds, np.array([1, 1, 0, 1, 0]), score, starts)
    assert visible_change[0] != pytest.approx(first[0])
    assert visible_change[1] == pytest.approx(first[1])


def test_hmm_fits_sessions_and_scores_forward_probabilities():
    enable_optional_runtime()
    hmm = pytest.importorskip("hmmlearn.hmm")
    rounds = [Round(str(i), i * 10, i * 10 + 1, i * 10 + 2, 1.2, i // 40) for i in range(120)]
    begins = sequence_starts(rounds)
    target = np.tile((False, True, True, False), 30)
    train, score = np.arange(80), np.arange(80, 120)
    scores = hmm_predictions(hmm.CategoricalHMM, rounds, target, train, score, begins, 42)
    assert scores.shape == score.shape
    assert np.isfinite(scores).all()
    assert np.all((0 < scores) & (scores < 1))


@pytest.mark.parametrize("device", ("cpu", "cuda"))
def test_optional_sequence_benchmark_scores_each_model_on_holdout(device):
    enable_optional_runtime()
    torch = pytest.importorskip("torch")
    pytest.importorskip("hmmlearn.hmm")
    if device == "cuda" and not torch.cuda.is_available():
        pytest.skip("CUDA device is unavailable")
    rng = np.random.default_rng(2)
    rounds = []
    for index in range(320):
        start = index * 10_000_000
        multiplier = 3.0 if rng.random() < .48 else 1.2
        rounds.append(Round(f"round-{index}", start, start + 1_000_000, start + 1_100_000, multiplier, 1))
    result = benchmark(rounds, 2., sequence_device=device)
    assert result["audit"]["passed"]
    expected = dict.fromkeys(NEURAL_MODELS, device)
    expected[HMM] = "cpu"
    assert result["sequence_models"]["models"] == expected
    assert result["sequence_models"]["unavailable"] == {}
    for name in (*expected, RANDOM_REFERENCE):
        holdout = result["models"][name]["holdout"]
        assert holdout["rounds"] == result["partitions"]["holdout"]["rounds"]
        assert 0 <= holdout["brier"] <= 1
        assert np.isfinite(holdout["log_loss"])
    assert result["selected_on_validation"] != RANDOM_REFERENCE
