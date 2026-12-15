"""Retrospective workflow evidence and a versioned local hypothesis register."""

from contextlib import closing, contextmanager
import json
import re
from uuid import uuid4

from . import experiments
from .dataset_qualification import qualify
from .datasets import DEVELOPMENT_END, load_dataset
from . import historical_regimes as regime
from .leakage import canonical
from .model_provenance import state_digest
from .research_data import microseconds
from .storage import connect, utc
from .v4_verification import receipt


VERSION = 1
REGIME = regime.METHOD
FIELDS = ("question", "assumptions", "relationship", "supporting_evidence", "alternatives", "limitations")
STATUSES = {"proposed": "Proposed · unverified", "conditional_support": "Supported under declared assumptions",
            "insufficient_evidence": "Insufficient evidence", "unavailable": "Inference unavailable",
            "rejected": "Rejected"}
_ID = re.compile(r"[0-9a-f]{32}\Z")
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS hypotheses(id TEXT NOT NULL, version INTEGER NOT NULL, created TEXT NOT NULL,
       experiment TEXT UNIQUE, payload TEXT NOT NULL CHECK(json_valid(payload)), digest TEXT NOT NULL,
       PRIMARY KEY(id,version))""",
    """CREATE TABLE IF NOT EXISTS assessments(id TEXT NOT NULL, version INTEGER NOT NULL, created TEXT NOT NULL,
       payload TEXT NOT NULL CHECK(json_valid(payload)), digest TEXT NOT NULL, PRIMARY KEY(id,version),
       FOREIGN KEY(id,version) REFERENCES hypotheses(id,version))""",
)


@contextmanager
def _write(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        for statement in _SCHEMA:
            db.execute(statement)
        for table in ("hypotheses", "assessments"):
            for operation in ("UPDATE", "DELETE"):
                db.execute(f"""CREATE TRIGGER IF NOT EXISTS {table}_no_{operation} BEFORE {operation} ON {table}
                           BEGIN SELECT RAISE(ABORT,'research entries are immutable'); END""")
            match = "id=NEW.id AND version=NEW.version"
            if table == "hypotheses":
                match += " OR experiment=NEW.experiment"
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS {table}_no_replace BEFORE INSERT ON {table}
                       WHEN EXISTS(SELECT 1 FROM {table} WHERE {match})
                       BEGIN SELECT RAISE(ABORT,'research entries are immutable'); END""")
        yield db


def _read_row(row):
    payload = json.loads(row["payload"])
    if state_digest([row["id"], row["version"], row["created"], payload]) != row["digest"]:
        raise ValueError("A hypothesis record failed its checksum.")
    return {**payload, "id": row["id"], "version": row["version"], "created": row["created"], "sha256": row["digest"]}


def _insert(db, table, identifier, version, payload):
    created = utc()
    digest = state_digest([identifier, version, created, payload])
    fields = (identifier, version, created, canonical(payload), digest)
    if table == "hypotheses":
        test = payload["test_specification"]
        db.execute("INSERT INTO hypotheses VALUES (?,?,?,?,?,?)", (*fields[:3], test["experiment"] if test else None, *fields[3:]))
    else:
        db.execute("INSERT INTO assessments VALUES (?,?,?,?,?)", fields)
    return dict(id=identifier, version=version, created=created, sha256=digest, **payload)


def _revision(db, identifier, version):
    row = db.execute("SELECT * FROM hypotheses WHERE id=? AND version=?", (identifier, version)).fetchone()
    if row is None:
        raise ValueError("Choose a saved hypothesis version.")
    result = _read_row(row)
    assessment = db.execute("SELECT * FROM assessments WHERE id=? AND version=?", (identifier, version)).fetchone()
    return dict(result, assessment=_read_row(assessment) if assessment else None)


def revisions(path, dataset=None):
    if not path.is_file():
        return []
    with closing(connect(path, read_only=True)) as db:
        keys = db.execute("""SELECT id,version FROM hypotheses WHERE ? IS NULL OR json_extract(payload,'$.dataset')=?
                          ORDER BY created DESC,id,version DESC""", (dataset, dataset)).fetchall()
        return [_revision(db, row["id"], row["version"]) for row in keys]


def _wording(fields):
    if fields.keys() != set(FIELDS) or any(type(value) is not str or len(value) > 2000 for value in fields.values()):
        raise ValueError("Enter the hypothesis fields using at most 2,000 characters per field.")
    cleaned = {name: value.strip() for name, value in fields.items()}
    if not all(cleaned[name] for name in ("question", "assumptions", "relationship", "alternatives", "limitations")):
        raise ValueError("Enter a question, relationship, assumptions, alternatives and limitations.")
    return cleaned


def _test(research, dataset, experiment, endpoint, direction):
    if not experiment:
        return None
    if endpoint not in regime.ENDPOINTS or direction not in ("higher", "lower", "different") or (endpoint == "ks" and direction != "different"):
        raise ValueError("Choose a registered endpoint and valid direction. KS measures a nondirectional distance.")
    archive = experiments.read(research, experiment)
    job = archive["experiment"]
    if job["dataset"] != dataset or job["method"] != REGIME or job["state"] != "draft" or archive["result"]:
        raise ValueError("A test requires an unqueued regime draft on this frozen dataset.")
    if any(event["new_state"] != "draft" for event in archive["events"]):
        raise ValueError("Use a draft that has never been queued.")
    config = json.loads(job["config"])
    return {"experiment": experiment, "configuration_sha256": state_digest(config), "configuration": config,
            "endpoint": endpoint, "direction": direction, "holm_alpha": regime.ALPHA, "method": REGIME}


def register(path, research, dataset, fields, *, experiment=None, endpoint="median_log", direction="different",
             prior=None, ai_archive=None, ai_session=None):
    cleaned = _wording(fields)
    manifest, _ = load_dataset(research, dataset)
    source = None
    if ai_session:
        from .ai_research import read

        if not _ID.fullmatch(ai_session) or ai_archive is None or not ai_archive.is_file():
            raise ValueError("Choose a saved historical AI report.")
        archived = read(ai_archive, ai_session)
        if (not archived["reports"] or archived["evidence"].get("historical_summary", {}).get("cohort_sha256")
                != manifest["fingerprint"]):
            raise ValueError("The AI report does not belong to the selected development snapshot.")
        source = {"session": ai_session, "report_sha256": state_digest(archived["reports"]), "scientific_scope": "unverified suggestion"}
    with _write(path) as db:
        if prior is None:
            identifier, version = uuid4().hex, 1
        else:
            identifier, previous = prior
            latest = db.execute("SELECT max(version) FROM hypotheses WHERE id=?", (identifier,)).fetchone()[0]
            if latest != previous or _revision(db, identifier, previous)["dataset"] != dataset:
                raise ValueError("Reload the latest hypothesis version for this dataset before revising it.")
            version = previous + 1
        test = _test(research, dataset, experiment, endpoint, direction)
        if test and db.execute("SELECT 1 FROM hypotheses WHERE experiment=?", (experiment,)).fetchone():
            raise ValueError("This regime draft is already registered to a hypothesis version. Use a separate draft for a new version.")
        payload = {"schema": VERSION, "dataset": dataset, "dataset_sha256": manifest["fingerprint"],
                   "exclusive_cutoff": manifest["research_cutoff"], "wording": cleaned,
                   "test_specification": test, "ai_source": source}
        return _insert(db, "hypotheses", identifier, version, payload)


def evaluate(research, version):
    test = version["test_specification"]
    if not test:
        raise ValueError("This version records a proposal. Register a new version with an unqueued regime draft for testing.")
    identifier = test["experiment"]
    archive = experiments.read(research, identifier)
    job, result = archive["experiment"], archive["result"]
    checked = receipt(research, identifier)
    if result is None or checked is None:
        raise ValueError("Run the registered experiment and independently verify it before assessing this version.")
    result_sha = archive["result_sha256"]
    evidence = {"experiment": identifier, "result_sha256": result_sha, "verification_sha256": checked["verification_sha256"]}
    if (job["dataset"] != version["dataset"] or job["method"] != REGIME
            or state_digest(result["configuration"]) != test["configuration_sha256"]
            or result["dataset"]["fingerprint"] != version["dataset_sha256"]):
        raise ValueError("The archived study disagrees with the registered test inputs.")
    if any(microseconds(event["created"]) <= microseconds(version["created"]) for event in archive["events"]
           if event["new_state"] in ("queued", "running")):
        return {**evidence, "status": "unavailable", "reason": "The study was queued before the hypothesis was registered."}
    required = ("dataset_identity", "configuration_identity", "exclusive_observation_cutoff", "historical_regime_references")
    if not checked["passed"] or checked["result_sha256"] != result_sha or checked["development_cutoff"] != DEVELOPMENT_END or any(
            checked["checks"].get(key) is not True for key in required):
        return {**evidence, "status": "rejected", "reason": "The independent verification receipt did not pass."}
    inference = result["calculation"]["findings"]["inference"]
    if inference["status"] not in ("insufficient_evidence", "supported_under_assumptions"):
        return {**evidence, "status": "unavailable", "reason": inference["reason"], "inference": inference["status"]}
    estimate = inference["tests"][test["endpoint"]]
    direction = test["direction"]
    agrees = direction == "different" or (estimate["estimate"] > 0 if direction == "higher" else estimate["estimate"] < 0)
    significant = estimate["holm_p"] < test["holm_alpha"]
    outcome = "conditional_support" if significant and agrees else "rejected" if significant else "insufficient_evidence"
    reasons = {"conditional_support": "The registered endpoint and direction satisfy the conditional Holm rule.",
               "rejected": "The significant contrast contradicts the registered direction.",
               "insufficient_evidence": "The registered endpoint did not satisfy the conditional Holm rule."}
    return {**evidence, "status": outcome, "reason": reasons[outcome], "endpoint": test["endpoint"],
            "estimate": estimate["estimate"], "holm_p": estimate["holm_p"],
            "scope": "Frozen retrospective comparison under declared assumptions. No prospective finding."}


def assess(path, research, identifier, version, *, rejection=None):
    with _write(path) as db:
        current = _revision(db, identifier, version)
        if current["assessment"] is not None:
            raise ValueError("This version already has an archived assessment. Preserve it and register a new version.")
        if rejection is None:
            result = evaluate(research, current)
        else:
            if not isinstance(rejection, str) or not rejection.strip() or len(rejection) > 2000:
                raise ValueError("Enter a reason to reject the hypothesis explicitly.")
            result = {"status": "rejected", "reason": rejection.strip(), "scope": "Recorded investigator decision"}
        return _insert(db, "assessments", identifier, version, dict(result, hypothesis_sha256=current["sha256"]))


def design_preview(research, dataset, config):
    manifest, observations = load_dataset(research, dataset)
    windows = [regime.window_rows(observations, *bounds) for bounds in regime.boundaries(config.regime_windows, manifest["research_cutoff"])]
    (left, first), (right, second) = (regime.collection(rows) for rows, _ in windows)
    counts = [len(rows) for rows, _ in windows]
    size = config.size
    count = len(regime.matched_blocks(left, right, size))
    shared = len(left.keys() & right.keys())
    conditions = (
        (min(counts) < regime.MINIMUM, f"Each window needs at least {regime.MINIMUM} completed observations."),
        (not shared, "No capture session contributes to both windows."),
        (any(item["provider_identifier_discontinuities"] or item["long_or_overlapping_intervals"] for item in (first, second))
         or any(unfinished for _, unfinished in windows), "Observed discontinuities or unfinished observations prevent inference."),
        (count < regime.MIN_PAIRS or count * size / max(1, max(counts)) < regime.MIN_COVERAGE,
         "Too few uninterrupted pairs or too little matched coverage."),
    )
    reasons = [reason for blocked, reason in conditions if blocked]
    return {"window_counts": counts, "shared_capture_sessions": shared, "complete_block_pairs": count,
            "status": "descriptive_only" if reasons else "structurally_eligible",
            "reasons": reasons or ["The computation still requires its synthetic controls and declared exchangeability assumptions."]}


def dataset_activity(research, registry, ai_archive, dataset):
    quality = qualify(research, dataset)
    fingerprint = quality["snapshot"]["fingerprint"]
    jobs = [job for job in experiments.jobs(research) if job["dataset"] == dataset]
    reviews = []
    if ai_archive.is_file():
        with closing(connect(ai_archive, read_only=True)) as db:
            reviews = [dict(row) for row in db.execute("""SELECT id,state,json_extract(task,'$.name') AS title FROM sessions
                      WHERE json_extract(evidence,'$.historical_summary.cohort_sha256')=?
                      AND EXISTS (SELECT 1 FROM reports WHERE reports.session=sessions.id) ORDER BY created DESC,id""", (fingerprint,))]
    return quality, jobs, revisions(registry, dataset), reviews
