from copy import deepcopy
from hashlib import sha256

import numpy as np
import pytest

from n_crash.datasets import load_dataset
from n_crash.historical_diagnostics import diagnose
from n_crash.model_provenance import state_digest
from n_crash.research_data import utc_text
from n_crash.robust_covariance import robust_covariance, robust_reference
from tests.test_registry_calendar import calendar_fixture


def test_robust_covariance_preserves_all_pairs_and_bounds_extreme_influence():
    first = np.arange(101., dtype=float)
    second = first * .5 + 2
    second[50] = 1e7
    inputs = np.column_stack((first, second))
    before = sha256(inputs.tobytes()).hexdigest()
    result = robust_covariance(first, second)
    assert result["standardized_status"] == "available" and result["independent_reference"]["passed"]
    assert result["sample_size"] == len(second)
    quantiles = np.quantile(inputs, [.05, .25, .5, .75, .95], axis=0)
    winsorized = np.clip(inputs, quantiles[0], quantiles[-1])
    scaled = (winsorized - quantiles[2]) / (quantiles[3] - quantiles[1])
    assert np.array(result["winsorized_covariance"]) == pytest.approx(np.cov(winsorized, rowvar=False))
    assert np.array(result["robust_scaled_covariance"]) == pytest.approx(np.cov(scaled, rowvar=False))
    assert result["clipped_per_coordinate"] == [[5, 5], [5, 5]]
    changes = [np.cov(np.delete(scaled, index, axis=0), rowvar=False)[0, 1] -
               result["robust_scaled_covariance"][0][1] for index in range(len(scaled))]
    assert result["influence"]["maximum_absolute_change"] == pytest.approx(max(map(abs, changes)), abs=1e-14)
    assert abs(result["influence"]["change_in_cross_covariance"]) == pytest.approx(max(map(abs, changes)), abs=1e-14)
    assert sha256(inputs.tobytes()).hexdigest() == before and second[50] == 1e7


def test_zero_iqr_fit_preserves_raw_winsorized_covariance_and_disables_scaling():
    first = np.r_[np.ones(96), 2., 4., 5., 9.]
    result = robust_covariance(first, np.arange(100.) + 1)
    assert result["standardized_status"] == "zero_coordinate_iqr"
    assert result["influence"] is None and result["robust_scaled_covariance"] is None
    assert result["winsorized_covariance"][0][0] == 0 and result["independent_reference"]["passed"]


@pytest.mark.parametrize("changed", ("iqr", "winsorized_covariance", "influence"))
def test_robust_reference_rejects_resealed_numeric_changes(changed):
    x = np.arange(16., dtype=float)
    y = np.sin(x) + x
    altered = deepcopy(robust_covariance(x, y))
    if changed == "iqr":
        altered[changed][0] += 1.
    elif changed == "winsorized_covariance":
        altered[changed][0][1] += .5
    else:
        altered[changed]["change_in_cross_covariance"] += .2
    envelope = {"result": altered, "digest": state_digest(altered)}
    assert envelope["digest"] == state_digest(envelope["result"])
    assert envelope["result"]["independent_reference"]["passed"]
    assert not robust_reference(x, y, envelope["result"])["passed"]


def test_robust_checks_in_released_historical_workspace_preserve_dataset(tmp_path):
    capture, research, dataset = calendar_fixture(tmp_path)
    frozen = load_dataset(research, dataset["id"])
    original = [sha256(path.read_bytes()).hexdigest() for path in (capture, research)]
    rows = [{"round_id": item.identifier, "session_id": item.session, "started": utc_text(item.start),
             "multiplier": item.multiplier, "date": utc_text(item.start)[:10]} for item in frozen[1]]
    result = diagnose(rows)
    for entry in result["correlations"].values():
        assert entry["dependence"]["robust_covariance"]["independent_reference"]["passed"]
    assert load_dataset(research, dataset["id"]) == frozen
    assert [sha256(path.read_bytes()).hexdigest() for path in (capture, research)] == original
