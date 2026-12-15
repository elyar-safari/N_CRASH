from contextlib import closing
from hashlib import file_digest

import pytest

from n_crash import formula_lab, storage
from n_crash.datasets import DEVELOPMENT_END
from n_crash.high_threshold import run_validation
from n_crash.phase2 import run_phase2
from n_crash.research import read_run, run_research, save_run
from n_crash.research_data import fingerprint, load_rounds, microseconds, utc_text
from n_crash.time_validation import run_time_validation


def test_v4_fits_share_exclusive_cutoff_and_retain_legacy_archives(tmp_path):
    path = tmp_path / "boundary.sqlite3"
    storage.initialize(path)
    end = microseconds(DEVELOPMENT_END)
    with closing(storage.connect(path)) as db, db:
        begin = utc_text(end - 10_000_000)
        db.execute("INSERT INTO capture_sessions VALUES (1,'live',?,NULL,'fixture')", (begin,))
        db.execute("INSERT INTO connections VALUES (1,'fixture',NULL,'fixture',?,NULL)", (begin,))
        for sequence, start_offset, received_offset in ((1, -8, -6), (2, -5, 0), (3, -2, 1), (4, 2, 4)):
            identifier = f"feed-{sequence}"
            start = utc_text(end + start_offset * 1_000_000)
            crash = utc_text(end + (start_offset + 1) * 1_000_000)
            receipt = utc_text(end + received_offset * 1_000_000)
            db.execute("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                          VALUES (1,?,?,?,?,4.0,'Game feed crash result')""", (identifier, start, start, crash))
            message = storage.save_message(db, 1, "fixture", sequence, receipt, "incoming",
                '{"type":1,"target":"OnCrash","arguments":[{"l":%d,"f":4.0}]}' % sequence)
            db.execute("INSERT INTO round_events VALUES (1,?,?)", (identifier, message))
        # The first round has an earlier observed instant with a lexically later
        # offset than its second receipt. Fixture insertion represents old storage.
        message = db.execute("""INSERT INTO raw_messages(session_id,connection,seq,observed,direction,format)
                                VALUES (1,'fixture',5,'2026-11-28T00:59:53+04:00','incoming','json')""").lastrowid
        db.execute("INSERT INTO parsed_events VALUES (?,0,'signalr-json','OnCrash',?)",
                   (message, '{"arguments":[{"l":1,"f":4.0}]}'))
        db.execute("INSERT INTO round_events VALUES (1,'feed-1',?)", (message,))
    scope, rejected = load_rounds(path, DEVELOPMENT_END, cutoff_exclusive=True)
    assert [row.identifier for row in scope] == ["feed-1"]
    assert scope[0].available == end - 7_000_000
    assert rejected["invalid_or_after_cutoff"] == 3
    legacy, _ = load_rounds(path, DEVELOPMENT_END)
    assert [row.identifier for row in legacy] == ["feed-1", "feed-2"]
    later = utc_text(end + 5_000_000)
    config = formula_lab.Configuration(candidates=30, seconds=8, workers=1)
    for engine in (
        lambda **kwargs: formula_lab.run_formula_lab(path, config, **kwargs),
        lambda **kwargs: run_research(path, 2., **kwargs),
        lambda **kwargs: run_phase2(path, **kwargs),
        lambda **kwargs: run_time_validation(path, **kwargs),
    ):
        run = engine(development_only=True)
        assert run["dataset"]["cutoff_exclusive"] is True
        assert run["dataset"]["cutoff"] == DEVELOPMENT_END
        assert run["dataset"]["rounds"] == 1 and run["dataset"]["sha256"] == fingerprint(scope)
        with pytest.raises(ValueError, match="preregistered"):
            engine(development_only=True, cutoff=later)
    high = run_validation(path, development_only=True)
    assert high["dataset"]["cutoff_exclusive"] and high["dataset"]["sha256"] == fingerprint(scope)

    old = run_research(path, 2., cutoff=later)
    assert old["dataset"]["rounds"] == 4 and "cutoff_exclusive" not in old["dataset"]
    saved = save_run(path, {"dataset": old["dataset"]},
                     {"options": config.__dict__, "versions": formula_lab.versions(config.adaptive)}, formula_lab.CHECKPOINT)
    archived_checkpoint = read_run(path, saved["id"])
    with path.open("rb") as file:
        original_digest = file_digest(file, "sha256").hexdigest()
    with pytest.raises(ValueError, match="preregistered"):
        formula_lab.run_formula_lab(path, config, resume_id=saved["id"], development_only=True)
    assert read_run(path, old["id"]) == old and read_run(path, saved["id"]) == archived_checkpoint
    with path.open("rb") as file:
        assert file_digest(file, "sha256").hexdigest() == original_digest
