from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier, Event
import json
import sqlite3

import pytest

from n_crash.diagnostics import calculation_failure
from n_crash.export_io import ExportWriteError, open_export
from n_crash.research_control import ResearchCancelled


def test_export_rollback_redacts_path_and_can_retry(tmp_path):
    destination = tmp_path / "fixture-secret.json"
    with pytest.raises(ExportWriteError) as failure:
        with open_export(destination, "x", encoding="utf-8") as stream:
            stream.write("partial")
            raise OSError("simulated disk failure for fixture-secret")
    assert not destination.exists() and not list(tmp_path.iterdir())
    public = calculation_failure(failure.value)
    assert public.code == "export-write-failed" and "fixture-secret" not in public.detail
    with open_export(destination, "x", encoding="utf-8") as stream:
        stream.write("complete")
    assert destination.read_text() == "complete"


def test_existing_export_is_preserved_when_two_reports_complete_together(tmp_path):
    destination = tmp_path / "report.csv"
    barrier = Barrier(2, timeout=5)

    def attempt(body):
        try:
            with open_export(destination, "x", encoding="utf-8") as output:
                output.write(body)
                barrier.wait()
        except FileExistsError:
            return None
        return body

    with ThreadPoolExecutor(2) as workers:
        evidence = list(workers.map(attempt, ("first complete report", "second complete report")))
    winner, = (item for item in evidence if item)
    assert list(tmp_path.iterdir()) == [destination] and destination.read_text() == winner


@pytest.mark.parametrize("abort", (False, True))
def test_heatmap_publication_is_atomic_and_cancellation_discards_staged_json(tmp_path, abort):
    target = tmp_path / "heatmap.json"
    staged, finish, cancel = Event(), Event(), Event()
    payload = {"cells": [{"observation_count": 12}]}

    def publish():
        with open_export(target, "x", encoding="utf-8", cancel=cancel) as output:
            output.write('{"cells":')
            output.flush()
            staged.set()
            assert finish.wait(5)
            json.dump(payload["cells"], output)
            output.write("}")

    with ThreadPoolExecutor(1) as worker:
        task = worker.submit(publish)
        try:
            assert staged.wait(5)
            with pytest.raises(FileNotFoundError):
                target.read_bytes()
            if abort:
                cancel.set()
        finally:
            finish.set()
        if abort:
            with pytest.raises(ResearchCancelled):
                task.result(timeout=5)
            assert not list(tmp_path.iterdir())
        else:
            task.result(timeout=5)
            assert json.loads(target.read_bytes()) == payload
            assert list(tmp_path.iterdir()) == [target]

    retry = tmp_path / "heatmap-second.json"
    with open_export(retry, "x", encoding="utf-8") as output:
        json.dump(payload, output)
    assert json.loads(retry.read_bytes()) == payload
    if not abort:
        with pytest.raises(FileExistsError):
            with open_export(target, "x", encoding="utf-8") as output:
                output.write("replacement")
        assert json.loads(target.read_bytes()) == payload


def test_locked_database_has_actionable_code_and_retry_preserves_fixture(tmp_path):
    path = tmp_path / "fixture-secret.sqlite3"
    with closing(sqlite3.connect(path)) as writer, closing(sqlite3.connect(path, timeout=0)) as competing:
        writer.execute("CREATE TABLE evidence (id INTEGER PRIMARY KEY)")
        writer.execute("INSERT INTO evidence VALUES (1)")
        writer.commit()
        writer.execute("BEGIN EXCLUSIVE")
        with pytest.raises(sqlite3.OperationalError) as raised:
            competing.execute("SELECT * FROM evidence").fetchall()
        writer.rollback()
        result = calculation_failure(raised.value)
        assert result.code == "database-busy" and "fixture-secret" not in result.detail
        assert competing.execute("SELECT * FROM evidence").fetchall() == [(1,)]
    assert calculation_failure(sqlite3.DatabaseError("fixture-secret")).code == "database-unavailable"
