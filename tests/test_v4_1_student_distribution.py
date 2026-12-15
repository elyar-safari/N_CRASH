from contextlib import closing
from copy import deepcopy
from hashlib import sha256
from math import exp, pi, sqrt
from threading import Event

import numpy as np
import pytest
from scipy.integrate import quad

from n_crash import experiments, v4_verification
from n_crash.datasets import load_dataset
from n_crash.leakage import canonical
from n_crash.model_provenance import state_digest
from n_crash.research_control import ResearchCancelled
from n_crash.storage import connect
from n_crash.student_distribution import VERSION, fit
from n_crash.student_distribution_references import NORMALIZATION, distribution_probability, reference
from tests.test_registry_calendar import calendar_fixture
from tests.test_v4_numerical_references import archived_job


def no_cancel():
    pass


def analytic_quantile(probability):
    low, high = -20., 20.
    for _ in range(60):
        mid = (low + high) / 2
        if distribution_probability(mid) < probability:
            low = mid
        else:
            high = mid
    return (low + high) / 2


def test_known_fixed_degree_probability_and_log_multiplier_fit():
    assert distribution_probability(sqrt(5)) == pytest.approx(.75 + 2 / (3 * pi), abs=1e-15)
    assert distribution_probability(-sqrt(5)) == pytest.approx(.25 - 2 / (3 * pi), abs=1e-15)
    assert quad(lambda z: NORMALIZATION / (1 + z*z/5)**3, -np.inf, np.inf)[0] == pytest.approx(1., abs=1e-13)
    expected_location, expected_scale = 1.7, .16
    fixture = np.array([exp(expected_location + expected_scale * analytic_quantile((i + .5) / 1024))
                        for i in range(1024)])
    fixture.setflags(write=False)
    outcome = fit(fixture, None)
    assert outcome["status"] == "fitted"
    assert outcome["parameters"] == pytest.approx({"log_location": expected_location, "log_scale": expected_scale}, rel=.002)
    assert outcome["aic"] == pytest.approx(4 - 2 * outcome["log_likelihood"])
    rows = reference(fixture, outcome, no_cancel)
    assert all(row["passed"] for row in rows), [row for row in rows if not row["passed"]]


def test_log_resolution_and_cooperative_cancel():
    for values, status in ((np.full(40, 2.), "constant_log_sample"),
                           (np.repeat([2., np.nextafter(2., 3.)], 20), "insufficient_log_resolution"),
                           (np.r_[np.full(1200, 9.), np.full(15, 1.), np.full(20, 999999.)], "no_verified_interior_fit"),
                           (4.1 + np.linspace(0, 1e-10, 81), "insufficient_quantile_resolution")):
        values.setflags(write=False)
        result = fit(values, None)
        assert result["status"] == status
        assert all(row["passed"] for row in reference(values, result, no_cancel))
    cancelled = Event()
    cancelled.set()
    with pytest.raises(ResearchCancelled):
        fit(np.arange(1., 50.), cancelled)


def test_immutable_log_student_t_archive_and_prior_configuration(tmp_path, monkeypatch):
    capture, research, manifest = calendar_fixture(tmp_path)
    digest = sha256(capture.read_bytes()).hexdigest()
    frozen = load_dataset(research, manifest["id"])
    identifier, recorded = archived_job(research, "distribution", manifest["id"])
    result = recorded["result"]
    assert result["configuration"]["student_t_fit_version"] == VERSION
    assert result["calculation"]["findings"]["log_student_t_fit"]["status"] == "fitted"
    checked = v4_verification.verify(research, identifier)
    assert checked["passed"] and checked["checks"]["log_student_t_references"]
    assert experiments.read(research, identifier)["result"] == result

    def previous_canonical(value):
        if isinstance(value, dict) and "student_t_fit_version" in value:
            value = {name: setting for name, setting in value.items() if name != "student_t_fit_version"}
        return canonical(value)

    with monkeypatch.context() as prior:
        prior.setattr(experiments, "canonical", previous_canonical)
        previous, old = archived_job(research, "distribution", manifest["id"])
    assert "log_student_t_fit" not in old["result"]["calculation"]["findings"]
    previous_checked = v4_verification.verify(research, previous)
    assert previous_checked["passed"] and "log_student_t_references" not in previous_checked["checks"]
    assert experiments.read(research, previous)["result_sha256"] == old["result_sha256"]
    assert load_dataset(research, manifest["id"]) == frozen and sha256(capture.read_bytes()).hexdigest() == digest


@pytest.mark.parametrize(("path", "replacement"), [
    (("quantile_survival", 2), .1),
    (("parameters", "log_scale"), .9),
    (("optimization", "attempts", 0, "objective"), 15.),
    (("probability_below_capture_floor",), .99),
])
def test_resealed_log_student_t_rejects_fabricated_evidence(tmp_path, monkeypatch, path, replacement):
    research = tmp_path / "research.sqlite3"
    identifier, recorded = archived_job(research, "distribution")
    result = deepcopy(recorded["result"])
    changed = result["calculation"]["findings"]["log_student_t_fit"]
    assert changed["status"] == "fitted"
    for name in path[:-1]:
        changed = changed[name]
    changed[path[-1]] = replacement
    with closing(connect(research)) as db, db:
        created, = db.execute("SELECT created FROM v4_experiment_results WHERE experiment=?", (identifier,)).fetchone()
        db.execute("DROP TRIGGER v4_results_no_update")
        db.execute("UPDATE v4_experiment_results SET payload=?,digest=? WHERE experiment=?",
                   (canonical(result), state_digest([created, result]), identifier))
    monkeypatch.setattr(v4_verification, "calculate", lambda *args, **kwargs: result)
    checked = v4_verification.verify(research, identifier)
    assert checked["checks"]["reproduced_calculation"] and not checked["checks"]["log_student_t_references"]
    assert not checked["passed"] and experiments.read(research, identifier)["result"] == result
