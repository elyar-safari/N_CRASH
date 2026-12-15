from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import json

import numpy as np
import pytest

from n_crash import experiments, v4_verification
from n_crash.datasets import load_dataset
from n_crash.information_metrics import VERSION
from n_crash.leakage import canonical
from n_crash.model_provenance import state_digest
from n_crash.statistical_references import information_archive_references
from n_crash.storage import connect
from n_crash.v4_math import compute
from tests.test_registry_calendar import calendar_fixture
from tests.test_v4_numerical_references import archived_job


def extended(values):
    values = np.asarray(values, dtype=float)
    values.setflags(write=False)
    findings = compute("information", values, seed=17, draws=20, extended_information=True)["findings"]
    config = experiments.Configuration(seed=17, draws=20, information_metrics_version=VERSION)
    evidence, rows = information_archive_references(values, findings, config, lambda: None)
    assert evidence["extended_metrics"]["passed"], [row for row in rows if not row["passed"]]
    return findings["extended_metrics"]


def test_information_known_dependent_and_independent_controls():
    alternating = extended(np.tile([1., 3.], 100))
    assert alternating["normalized_mutual_information"]["estimate"] == pytest.approx(1.)
    assert alternating["joint_entropy_bits"] == pytest.approx(1., abs=2e-5)
    sample = alternating["sample_entropy"]
    assert sample["nats"] == 0 and sample["matches_m"] == sample["matches_m_plus_one"] == 9702
    independent = extended(np.random.default_rng(89).integers(1, 3, 1200))
    assert independent["normalized_mutual_information"]["estimate"] < .02
    assert independent["sample_entropy"]["nats"] == pytest.approx(np.log(2), abs=.04)


def test_information_kl_nonoverlap_and_finite_asymmetry():
    disjoint = extended([1.] * 6 + [3.] * 6)
    for direction in disjoint["directed_kl"].values():
        assert direction == {"status": "positive_infinity", "bits": None, "unsupported_bins": 1}
    finite = extended([1.] * 9 + [3.] * 3 + [1.] * 6 + [3.] * 6)["directed_kl"]
    assert finite["first_to_second"]["bits"] == pytest.approx(.75 * np.log2(1.5) + .25 * np.log2(.5))
    assert finite["second_to_first"]["bits"] == pytest.approx(.5 * np.log2(2 / 3) + .5)
    assert finite["first_to_second"]["bits"] != finite["second_to_first"]["bits"]


def test_sample_entropy_exact_constant_missing_infinite_and_bounded_outcomes():
    constant = extended(np.full(12, 1.9))
    assert constant["normalized_mutual_information"]["estimate"] is None
    sample = constant["sample_entropy"]
    assert (sample["nats"], sample["tolerance"], sample["matches_m"], sample["matches_m_plus_one"]) == (0., 0., 45, 45)
    no_base_matches = extended(np.exp(np.arange(12) / 2))["sample_entropy"]
    assert no_base_matches["status"] == "no_base_matches" and no_base_matches["matches_m"] == 0
    no_extended = extended([1, 1, 1, 2, 1, 3, 2, 2, 3, 3, 1, 2])["sample_entropy"]
    assert no_extended["status"] == "positive_infinity" and no_extended["matches_m_plus_one"] == 0
    bounded = extended(np.tile([1., 2.], 1025))["sample_entropy"]
    assert bounded["status"] == "above_work_bound" and bounded["nats"] is None


def test_information_archives_save_extension_and_replay_legacy_contract(tmp_path, monkeypatch):
    capture, research, manifest = calendar_fixture(tmp_path)
    frozen = load_dataset(research, manifest["id"])
    checksum = sha256(capture.read_bytes()).hexdigest()
    current, archive = archived_job(research, "information", manifest["id"])
    assert archive["result"]["configuration"]["information_metrics_version"] == VERSION
    verified = v4_verification.verify(research, current)
    assert verified["passed"] and verified["information_archived_references"]["extended_metrics"]["passed"]
    assert archive["result_sha256"] == experiments.read(research, current)["result_sha256"]

    def legacy_canonical(value):
        if isinstance(value, dict) and "information_metrics_version" in value:
            value = {name: setting for name, setting in value.items() if name != "information_metrics_version"}
        return canonical(value)

    with monkeypatch.context() as old_writer:
        old_writer.setattr(experiments, "canonical", legacy_canonical)
        legacy, older = archived_job(research, "information", manifest["id"])
    assert "information_metrics_version" not in older["result"]["configuration"]
    assert "extended_metrics" not in older["result"]["calculation"]["findings"]
    verified = v4_verification.verify(research, legacy)
    assert verified["passed"] and "extended_metrics" not in verified["information_archived_references"]
    assert older["result_sha256"] == experiments.read(research, legacy)["result_sha256"]
    assert load_dataset(research, manifest["id"]) == frozen and sha256(capture.read_bytes()).hexdigest() == checksum


@pytest.mark.parametrize(("path", "corrupted"), [
    (("joint_entropy_bits",), .95),
    (("normalized_mutual_information", "estimate"), .95),
    (("directed_kl", "first_to_second", "bits"), 9.5),
    (("sample_entropy", "matches_m_plus_one"), 0),
])
def test_tampered_extended_information_is_rejected_even_with_matching_replay(tmp_path, monkeypatch, path, corrupted):
    research = tmp_path / "research.sqlite3"
    identity, archive = archived_job(research, "information")
    saved = deepcopy(archive["result"])
    field = saved["calculation"]["findings"]["extended_metrics"]
    for item in path[:-1]:
        field = field[item]
    field[path[-1]] = corrupted
    with closing(connect(research)) as db, db:
        created, = db.execute("SELECT created FROM v4_experiment_results WHERE experiment=?", (identity,)).fetchone()
        db.execute("DROP TRIGGER v4_results_no_update")
        db.execute("UPDATE v4_experiment_results SET payload=?,digest=? WHERE experiment=?",
                   (canonical(saved), state_digest([created, saved]), identity))
    original = v4_verification.calculate

    def matching_replay(*args, **kwargs):
        replay = original(*args, **kwargs)
        replay["calculation"] = saved["calculation"]
        return replay

    monkeypatch.setattr(v4_verification, "calculate", matching_replay)
    verification = v4_verification.verify(research, identity)
    assert verification["checks"]["reproduced_calculation"]
    assert not verification["passed"] and not verification["information_archived_references"]["extended_metrics"]["passed"]
