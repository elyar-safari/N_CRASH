from copy import deepcopy
from hashlib import sha256
import json

import numpy as np
import pytest

from n_crash.datasets import create_dataset, load_dataset
from n_crash.leakage import canonical
from n_crash.model_provenance import state_digest
from n_crash.stationarity_references import kpss_probability, mackinnon_probability, stationarity_references
from n_crash.v4_diagnostics import chronological_diagnostics
from tests.test_registry_calendar import calendar_fixture


def make_archive(tmp_path, kind):
    shocks = np.random.default_rng(3 if kind == "interior" else 1).normal(size=80)
    if kind == "stationary":
        for index in range(1, len(shocks)):
            shocks[index] += .35 * shocks[index - 1]
        logged = shocks
    elif kind == "constant":
        logged = np.zeros_like(shocks)
    else:
        logged = np.cumsum(shocks)
    multipliers = np.exp(.7 + .06 * logged)
    capture, research, _ = calendar_fixture(tmp_path, multiplier_at=lambda index: float(multipliers[index]))
    manifest = create_dataset(capture, research, "2025-06-02T06:00:00+00:00")
    frozen = load_dataset(research, manifest["id"])
    values = np.array([item.multiplier for item in frozen[1]])
    values.setflags(write=False)
    report = chronological_diagnostics(values, 20, 10)
    payload = {"dataset": manifest["id"], "cohort_sha256": manifest["fingerprint"], "diagnostics": report}
    return capture, research, frozen, payload


def read_report(path, frozen, payload):
    path.write_text(canonical({"payload": payload, "report_sha256": state_digest(payload)}), encoding="utf-8")
    sealed = json.loads(path.read_text(encoding="utf-8"))
    assert state_digest(sealed["payload"]) == sealed["report_sha256"]
    assert sealed["payload"]["cohort_sha256"] == frozen[0]["fingerprint"]
    values = np.array([item.multiplier for item in frozen[1]])
    values.setflags(write=False)
    return stationarity_references(values, sealed["payload"]["diagnostics"]["stationarity"], lambda: None)


@pytest.mark.parametrize(("kind", "adf_lags", "kpss_lags", "limit"), [
    ("stationary", 1, 0, "p_at_least_table_limit"),
    ("unit_root", 0, 5, "p_at_most_table_limit"),
    ("interior", 0, 5, "interpolated"),
    ("constant", None, None, None),
])
def test_immutable_archived_stationarity(tmp_path, kind, adf_lags, kpss_lags, limit):
    capture, research, frozen, payload = make_archive(tmp_path, kind)
    original = [sha256(path.read_bytes()).hexdigest() for path in (capture, research)]
    checked = read_report(tmp_path / "archived.json", frozen, payload)
    assert checked["passed"] and all(row["passed"] for row in checked["references"])
    if kind == "constant":
        assert checked["status"] == "constant_cohort"
        assert "adf" not in checked and "kpss" not in checked
    else:
        assert checked["adf"]["lags"] == adf_lags and checked["kpss"]["lags"] == kpss_lags
        assert checked["kpss"]["p_limit"] == limit and checked["kpss"]["p_table_limits"] == [.01, .10]
        assert checked["adf"]["aic_runner_up_gap"] > 0
        assert checked["adf"]["refit_sample_size"] == len(frozen[1]) - 1 - adf_lags
        if kind == "stationary":
            assert checked["adf"]["p"] < .001 and checked["kpss"]["p"] == .10
        elif kind == "unit_root":
            assert checked["adf"]["p"] > .5 and checked["kpss"]["p"] == .01
        else:
            assert .025 < checked["kpss"]["p"] < .05
    (tmp_path / "reference.json").write_text(canonical(checked), encoding="utf-8")
    assert load_dataset(research, payload["dataset"]) == frozen
    assert [sha256(path.read_bytes()).hexdigest() for path in (capture, research)] == original


def test_resealed_stationarity_fields_fail_independently(tmp_path):
    capture, research, frozen, payload = make_archive(tmp_path, "stationary")
    original = [sha256(path.read_bytes()).hexdigest() for path in (capture, research)]
    for name in ("adf", "kpss"):
        for field, replacement, label in (("score", .25, "statistic"), ("lags", 2, "selected lag"),
                                          ("p", .075, "probability or limit")):
            altered = deepcopy(payload)
            altered["diagnostics"]["stationarity"][name][field] = replacement
            checked = read_report(tmp_path / f"tampered-{name}-{field}.json", frozen, altered)
            assert not checked["passed"]
            failed, = [row["check"] for row in checked["references"] if not row["passed"]]
            assert failed == f"Archived {name.upper()} {label}"
    assert load_dataset(research, payload["dataset"]) == frozen
    assert [sha256(path.read_bytes()).hexdigest() for path in (capture, research)] == original


def test_resealed_constant_cannot_claim_fitted_estimates(tmp_path):
    _, _, frozen, payload = make_archive(tmp_path, "constant")
    payload["diagnostics"]["stationarity"]["adf"] = {"score": -3., "lags": 0, "p": .04}
    checked = read_report(tmp_path / "tampered-constant.json", frozen, payload)
    assert not checked["passed"] and checked["status"] == "constant_cohort"


def test_probability_limits_and_interpolation():
    assert mackinnon_probability(-18.831) == (0., "lower_response_surface_limit")
    assert mackinnon_probability(2.741) == (1., "upper_response_surface_limit")
    assert 0 < mackinnon_probability(-18.83)[0] < .001
    assert .99 < mackinnon_probability(2.74)[0] < 1
    assert kpss_probability(.347) == (.10, "p_at_least_table_limit")
    assert kpss_probability(.739) == (.01, "p_at_most_table_limit")
    assert kpss_probability(.405)[0] == pytest.approx(.075)
    assert kpss_probability(.463) == (.05, "interpolated")


def test_degenerate_adf_cannot_confirm_a_finite_archive():
    values = np.exp(np.linspace(.25, 1., 64))
    checked = stationarity_references(values, {}, lambda: None)
    assert not checked["passed"] and checked["status"] == "numerically_unverified"
    assert checked["diagnostic"] == "ADF"
