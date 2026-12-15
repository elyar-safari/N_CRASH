from contextlib import closing
from copy import deepcopy
from hashlib import sha256
from threading import Event

import numpy as np
import pytest

from n_crash import experiments, v4_verification
from n_crash.datasets import load_dataset
from n_crash.gaussian_mixture_distribution import ITERATION_BUDGET, VERSION, fit
from n_crash.gaussian_mixture_references import reference
from n_crash.leakage import canonical
from n_crash.model_provenance import state_digest
from n_crash.research_control import ResearchCancelled
from n_crash.storage import connect
from tests.test_registry_calendar import calendar_fixture
from tests.test_v4_numerical_references import archived_job


def known_fixture():
    rng = np.random.default_rng(1491)
    values = np.exp(np.r_[rng.normal(.7, .11, 600), rng.normal(2.35, .22, 900)])
    rng.shuffle(values)
    values.setflags(write=False)
    return values


def test_separated_mixture_fits_the_known_component_order_and_mass():
    values = known_fixture()
    saved = fit(values, None)
    assert saved["status"] == "fitted"
    first, second = saved["components"]
    assert first == pytest.approx({"weight": .4, "log_location": .7, "log_scale": .11}, abs=.012)
    assert second == pytest.approx({"weight": .6, "log_location": 2.35, "log_scale": .22}, abs=.012)
    scores = [row["mean_log_density"] for row in saved["optimization"]["history"]]
    assert all(after >= before - 1e-10 for before, after in zip(scores, scores[1:]))
    assert 0 < saved["optimization"]["updates"] < ITERATION_BUDGET
    result = reference(values, saved, lambda: None)
    assert all(row["passed"] for row in result), [row for row in result if not row["passed"]]


def test_constant_and_degenerate_mixture_and_cancel():
    for values, status in ((np.full(60, 2.), "constant_log_sample"),
                           (np.r_[np.full(60, 2.), 6.], "components_unresolved"),
                           (np.repeat([2., np.nextafter(2., 3.)], 30), "insufficient_log_resolution")):
        values.setflags(write=False)
        saved = fit(values, None)
        assert saved["status"] == status
        assert all(row["passed"] for row in reference(values, saved, lambda: None))
    cancel = Event()
    cancel.set()
    with pytest.raises(ResearchCancelled):
        fit(known_fixture(), cancel)


def test_mixture_frozen_archive_can_be_verified_and_the_prior_contract_replays(tmp_path, monkeypatch):
    capture, research, manifest = calendar_fixture(tmp_path)
    frozen = load_dataset(research, manifest["id"])
    digest = sha256(capture.read_bytes()).hexdigest()
    identifier, archive = archived_job(research, "distribution", manifest["id"])
    assert archive["result"]["configuration"]["gaussian_mixture_version"] == VERSION
    checked = v4_verification.verify(research, identifier)
    assert checked["passed"] and checked["checks"]["log_gaussian_mixture_references"]
    assert experiments.read(research, identifier)["result"] == archive["result"]

    def prior_canonical(value):
        if isinstance(value, dict) and "gaussian_mixture_version" in value:
            value = {name: setting for name, setting in value.items() if name != "gaussian_mixture_version"}
        return canonical(value)

    with monkeypatch.context() as prior:
        prior.setattr(experiments, "canonical", prior_canonical)
        older, record = archived_job(research, "distribution", manifest["id"])
    assert "log_gaussian_mixture" not in record["result"]["calculation"]["findings"]
    replay = v4_verification.verify(research, older)
    assert replay["passed"] and "log_gaussian_mixture_references" not in replay["checks"]
    assert experiments.read(research, older)["result_sha256"] == record["result_sha256"]
    assert load_dataset(research, manifest["id"]) == frozen and sha256(capture.read_bytes()).hexdigest() == digest


@pytest.mark.parametrize(("path", "replacement"), [
    (("optimization", "history", 0, "mean_log_density"), 2.),
    (("optimization", "history", 1, "variances", 0), .315),
    (("optimization", "updates"), 19),
])
def test_resealed_mixture_optimizer_evidence_is_rejected(tmp_path, monkeypatch, path, replacement):
    research = tmp_path / "research.sqlite3"
    identifier, archived = archived_job(research, "distribution")
    altered = deepcopy(archived["result"])
    target = altered["calculation"]["findings"]["log_gaussian_mixture"]
    for name in path[:-1]:
        target = target[name]
    target[path[-1]] = replacement
    with closing(connect(research)) as db, db:
        created, = db.execute("SELECT created FROM v4_experiment_results WHERE experiment=?", (identifier,)).fetchone()
        db.execute("DROP TRIGGER v4_results_no_update")
        db.execute("UPDATE v4_experiment_results SET payload=?,digest=? WHERE experiment=?",
                   (canonical(altered), state_digest([created, altered]), identifier))
    monkeypatch.setattr(v4_verification, "calculate", lambda *args, **kwargs: altered)
    checked = v4_verification.verify(research, identifier)
    assert checked["checks"]["reproduced_calculation"] and not checked["checks"]["log_gaussian_mixture_references"]
    assert not checked["passed"] and experiments.read(research, identifier)["result"] == altered
