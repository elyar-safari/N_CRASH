from contextlib import closing
from dataclasses import replace
from random import Random

import pytest

from n_crash.database_intelligence import inventory
from n_crash.high_threshold import context_key, evaluate, live_probability
from n_crash.research_data import Round
from n_crash.storage import connect, initialize


def samples(random_control=False):
    rng = Random(711)
    for i in range(1600):
        start = (10 + i * 15) * 1_000_000
        group = str(i % 2)
        high = rng.random() < (.25 if random_control else .10 if group == "0" else .60)
        yield start - 5_000_000, Round(str(i), start, start + 1, start + 1, 10. if high else 1.5, 1), group


def test_independent_threshold_validation_and_guarded_cutoff():
    cohort = list(samples())
    result = evaluate(cohort)
    assert result["status"] == "Qualified"
    assert result["holdout"]["model_brier"] < result["holdout"]["baseline_brier"]
    assert result["holdout"]["corrected_p"] < .05
    withheld = [(received, replace(row, multiplier=1.5 if row.multiplier > 7 else 10.), key)
                for received, row, key in cohort[1280:]]
    contaminated = evaluate(cohort[:1280] + withheld)
    assert contaminated["fit"] == result["fit"]
    assert contaminated["status"] == "Rejected"
    with pytest.raises(ValueError, match="chronological"):
        evaluate([cohort[1], cohort[0]])
    assert evaluate(list(samples(random_control=True)))["status"] == "Rejected"


def test_exact_threshold_and_receipt_boundary():
    rows = [
        Round("older", 1, 2, 2, 7., 1),
        Round("last", 3, 4, 10, 9., 1),
    ]
    assert context_key(rows, 10).endswith(":middle")
    assert context_key(rows, 11).endswith(":high")
    prior = live_probability(rows, 10, 1, None)
    assert prior["rounds"] == 1 and prior["hits"] == 0
    assert prior["probability"] == pytest.approx(1 / 3)
    approved = {"id": "experiment", "fit": {"groups": {context_key(rows, 11): .41}}}
    deployed = live_probability(rows, 11, 1, approved)
    assert deployed["experiment"] == "experiment" and deployed["probability"] == .41


def test_inventory_separates_missing_duplicates_and_conflicts(tmp_path):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    with closing(connect(path)) as db, db:
        db.executemany("INSERT INTO capture_sessions(id,source,started,status) VALUES (?,'live','utc','open')",
                       [(1,), (2,), (3,)])
        db.executemany("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
            VALUES (?,'feed-123','utc','start','end',?,'fixture')""", [(1, 3.), (2, 3.), (3, 5.)])
        db.execute("""INSERT INTO rounds(session_id,round_id,first_seen,started,evidence)
            VALUES (1,'feed-124','utc','start','fixture')""")
    result = inventory(path)
    assert result["rounds"]["stored"] == 4 and result["rounds"]["completed"] == 3
    assert result["rounds"]["without_result"] == 1 and result["duplicate_observations"] == 1
    assert result["conflicting_ids"] == 1 and result["sources"] == {"live": 3}
