"""Local V4 research storage, independent of the collector schema."""

from contextlib import closing, contextmanager
from pathlib import Path

from .storage import connect


MIGRATIONS = (
    (
        """CREATE TABLE datasets(
            id TEXT PRIMARY KEY, created TEXT NOT NULL, payload TEXT NOT NULL,
            CHECK(json_valid(payload)))""",
        """CREATE TRIGGER dataset_no_replace BEFORE INSERT ON datasets
           WHEN EXISTS (SELECT 1 FROM datasets WHERE id=NEW.id)
           BEGIN SELECT RAISE(ABORT, 'datasets are immutable'); END""",
        """CREATE TRIGGER dataset_no_update BEFORE UPDATE ON datasets
           BEGIN SELECT RAISE(ABORT, 'datasets are immutable'); END""",
        """CREATE TRIGGER dataset_no_delete BEFORE DELETE ON datasets
           BEGIN SELECT RAISE(ABORT, 'datasets are immutable'); END""",
    ),
    (
        """CREATE TABLE formula_versions(
            id TEXT NOT NULL, version INTEGER NOT NULL, created TEXT NOT NULL,
            payload TEXT NOT NULL CHECK(json_valid(payload)), digest TEXT NOT NULL,
            PRIMARY KEY(id,version))""",
        """CREATE TRIGGER formula_no_replace BEFORE INSERT ON formula_versions
           WHEN EXISTS (SELECT 1 FROM formula_versions WHERE id=NEW.id AND version=NEW.version)
           BEGIN SELECT RAISE(ABORT, 'formula versions are immutable'); END""",
        """CREATE TRIGGER formula_no_update BEFORE UPDATE ON formula_versions
           BEGIN SELECT RAISE(ABORT, 'formula versions are immutable'); END""",
        """CREATE TRIGGER formula_no_delete BEFORE DELETE ON formula_versions
           BEGIN SELECT RAISE(ABORT, 'formula versions are immutable'); END""",
    ),
    (
        """CREATE TABLE v4_experiments(
             id TEXT PRIMARY KEY, name TEXT NOT NULL, method TEXT NOT NULL, created TEXT NOT NULL,
             dataset TEXT REFERENCES datasets(id), config TEXT NOT NULL CHECK(json_valid(config)),
             state TEXT NOT NULL, scheduled TEXT NOT NULL, owner TEXT, lease TEXT,
             progress REAL NOT NULL DEFAULT 0 CHECK(progress BETWEEN 0 AND 1),
             checkpoint TEXT CHECK(checkpoint IS NULL OR json_valid(checkpoint)), detail TEXT NOT NULL DEFAULT '')""",
        """CREATE INDEX v4_experiments_queue ON v4_experiments(state,scheduled,created)""",
        """CREATE TABLE v4_experiment_events(
             sequence INTEGER PRIMARY KEY, experiment TEXT NOT NULL REFERENCES v4_experiments(id),
             created TEXT NOT NULL, old_state TEXT, new_state TEXT NOT NULL, detail TEXT NOT NULL)""",
        """CREATE TRIGGER v4_events_no_update BEFORE UPDATE ON v4_experiment_events
           BEGIN SELECT RAISE(ABORT,'experiment transitions are immutable'); END""",
        """CREATE TRIGGER v4_events_no_delete BEFORE DELETE ON v4_experiment_events
           BEGIN SELECT RAISE(ABORT,'experiment transitions are immutable'); END""",
        """CREATE TABLE v4_experiment_results(
             experiment TEXT PRIMARY KEY REFERENCES v4_experiments(id), created TEXT NOT NULL,
             payload TEXT NOT NULL CHECK(json_valid(payload)), digest TEXT NOT NULL)""",
        """CREATE TRIGGER v4_results_no_replace BEFORE INSERT ON v4_experiment_results
           WHEN EXISTS(SELECT 1 FROM v4_experiment_results WHERE experiment=NEW.experiment)
           BEGIN SELECT RAISE(ABORT,'experiment results are immutable'); END""",
        """CREATE TRIGGER v4_results_no_update BEFORE UPDATE ON v4_experiment_results
           BEGIN SELECT RAISE(ABORT,'experiment results are immutable'); END""",
        """CREATE TRIGGER v4_results_no_delete BEFORE DELETE ON v4_experiment_results
           BEGIN SELECT RAISE(ABORT,'experiment results are immutable'); END""",
    ),
    (
        """CREATE TABLE v4_verifications(
             experiment TEXT PRIMARY KEY REFERENCES v4_experiment_results(experiment), created TEXT NOT NULL,
             payload TEXT NOT NULL CHECK(json_valid(payload)), digest TEXT NOT NULL)""",
        """CREATE TRIGGER v4_verifications_no_update BEFORE UPDATE ON v4_verifications
           BEGIN SELECT RAISE(ABORT,'verification receipts are immutable'); END""",
        """CREATE TRIGGER v4_verifications_no_delete BEFORE DELETE ON v4_verifications
           BEGIN SELECT RAISE(ABORT,'verification receipts are immutable'); END""",
        """CREATE TRIGGER v4_verifications_no_replace BEFORE INSERT ON v4_verifications
           WHEN EXISTS(SELECT 1 FROM v4_verifications WHERE experiment=NEW.experiment)
           BEGIN SELECT RAISE(ABORT,'verification receipts are immutable'); END""",
    ),
)
APPLICATION_ID = 0x4E435234


def research_path(capture_path: Path) -> Path:
    return capture_path.with_suffix(".research-v4.sqlite3")


def initialize(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        identity = db.execute("PRAGMA application_id").fetchone()[0]
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if identity != APPLICATION_ID:
            if identity or version or db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
                raise ValueError("Choose a V4 research database.")
            db.execute(f"PRAGMA application_id={APPLICATION_ID}")
        if version > len(MIGRATIONS):
            raise ValueError("The research database requires a newer version of Studio.")
        for number, migration in enumerate(MIGRATIONS[version:], version + 1):
            for statement in migration:
                db.execute(statement)
            db.execute(f"PRAGMA user_version={number}")
    with closing(connect(path)) as db:
        db.execute("PRAGMA journal_mode=WAL")


@contextmanager
def transaction(path: Path):
    with closing(connect(path)) as db, db:
        if db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
            raise ValueError("Choose a V4 research database.")
        db.execute("BEGIN IMMEDIATE")
        yield db
