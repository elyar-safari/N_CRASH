from copy import deepcopy
from hashlib import sha256
import json

import numpy as np
import pytest

from n_crash.datasets import load_dataset
from n_crash.dependence_references import DISTANCE_LIMIT, dependence_reference, kendall_reference
from n_crash.historical_diagnostics import diagnose, pair_dependence, rank_receipt, rank_score
from n_crash.leakage import canonical
from n_crash.model_provenance import state_digest
from n_crash.research_data import utc_text
from tests.test_registry_calendar import calendar_fixture


def test_tie_corrected_kendall_and_monotone_dependence():
    a, b = map(np.array, ([1., 1., 2., 3.], [1., 2., 2., 4.]))
    estimate = kendall_reference(a, b, None)
    assert estimate == {"tau_b": .8, "total_candidate_pairs": 6, "ties_left": 1, "ties_right": 1, "ties_both": 0,
                        "concordance_minus_discordance": 4}
    result = pair_dependence(a, b, rank_score(a, b))
    assert result["kendall_tau_b"] == pytest.approx(.8)
    assert result["independent_reference"]["passed"]
    x = np.arange(1., 25.)
    y = 3 * x + 18.
    positive = pair_dependence(x, y, rank_score(x, y))
    for name in ("pearson_r", "spearman_rho", "kendall_tau_b", "distance_correlation"):
        assert positive[name] == pytest.approx(1.)


def test_distance_correlation_detects_nonlinearity_and_respects_work_bound():
    a = np.linspace(-1., 1., 1025)
    b = a**2
    result = pair_dependence(a, b, rank_score(a, b))
    assert abs(result["pearson_r"]) < 1e-12 and abs(result["kendall_tau_b"]) < 1e-12
    assert result["distance_correlation"] > .45
    assert result["distance_sample_size"] == DISTANCE_LIMIT
    assert result["distance_sample_indices"][0] == 0 and result["distance_sample_indices"][-1] == len(a) - 1
    assert result["independent_reference"]["passed"]
    categories = np.arange(16, dtype=float)
    first, second = np.repeat(categories, 16), np.tile(categories, 16)
    independent = pair_dependence(first, second, rank_score(first, second))
    assert independent["distance_correlation"] < 1e-7 and independent["independent_reference"]["passed"]


def test_constant_and_near_constant_coordinates():
    unavailable = rank_receipt(np.ones(10), np.arange(10), np.random.default_rng(8), None)
    assert unavailable["status"] == "A coordinate is constant."
    a = 1e7 + np.arange(70.) * 2e-8
    b = np.arange(70.) / 10
    result = pair_dependence(a, b, rank_score(a, b))
    assert result["pearson_r"] > .9999 and result["independent_reference"]["passed"]


def test_immutable_historical_dependence_uses_existing_matched_rows(tmp_path):
    capture, research, dataset = calendar_fixture(tmp_path)
    frozen = load_dataset(research, dataset["id"])
    hashes = [sha256(path.read_bytes()).hexdigest() for path in (capture, research)]
    rows = [{"round_id": item.identifier, "session_id": item.session, "started": utc_text(item.start),
             "multiplier": item.multiplier, "date": utc_text(item.start)[:10]} for item in frozen[1]]
    result = diagnose(rows)
    assert result["rows"] == len(rows)
    assert len(result["correlations"]) == 3
    assert all(row["dependence"]["independent_reference"]["passed"] for row in result["correlations"].values())
    assert result["independent_synthetic_control"]["dependence"]["independent_reference"]["passed"]
    assert all(row["holm_p"] >= row["rotation_p"] for row in result["correlations"].values())
    assert load_dataset(research, dataset["id"]) == frozen
    assert [sha256(path.read_bytes()).hexdigest() for path in (capture, research)] == hashes


@pytest.mark.parametrize(("name", "changed"), [
    ("distance_correlation", .75), ("kendall_tau_b", .8), ("pearson_r", .72), ("distance_sample_indices", [0, 1]),
])
def test_resealed_dependence_calculations_fail_independent_reconstruction(tmp_path, name, changed):
    x = np.linspace(-1., 1., 501)
    y = x**2
    result = pair_dependence(x, y, rank_score(x, y))
    altered = deepcopy(result)
    altered[name] = changed
    packet_path = tmp_path / "resealed.json"
    packet_path.write_text(canonical({"sha256": state_digest(altered), "payload": altered}), encoding="utf-8")
    reopened = json.loads(packet_path.read_text(encoding="utf-8"))
    assert reopened["sha256"] == state_digest(reopened["payload"])
    assert reopened["payload"]["independent_reference"]["passed"]
    assert not dependence_reference(x, y, reopened["payload"])["passed"]
