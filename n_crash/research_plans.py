"""Persist approved retrospective plans and coordinate the existing worker."""

from contextlib import closing
import json
from time import monotonic
from uuid import uuid4

from . import experiments as queue
from .dataset_qualification import qualify
from .datasets import DEVELOPMENT_END
from .historical_regimes import METHOD as REGIME
from .temporal_research import METHOD as TEMPORAL_RESEARCH
from .leakage import canonical
from .model_provenance import state_digest
from .research_data import microseconds
from .storage import connect, utc
from .v4_store import transaction


METHOD = "completed-research-plan"
METHODS = ("bayesian", "distribution", REGIME, TEMPORAL_RESEARCH)
MAX_STUDIES = 6
MAX_DRAWS = 399
MAX_ATTEMPTS = 3
COMPLETION = "Account for every study and archive its result or stopping reason. Passing replay does not establish historical assumptions."
TERMINAL = ("failed", "cancelled", "verified", "rejected", "archived")
ACTIONS = {"draft": ("start", "cancel"), "active": ("pause", "cancel"), "paused": ("resume", "cancel")}

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS v4_research_plans(
        id TEXT PRIMARY KEY, payload TEXT NOT NULL CHECK(json_valid(payload)), digest TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS v4_research_plan_jobs(
        experiment TEXT PRIMARY KEY REFERENCES v4_experiments(id), plan TEXT NOT NULL REFERENCES v4_research_plans(id),
        position INTEGER NOT NULL, UNIQUE(plan,position))""",
    """CREATE TABLE IF NOT EXISTS v4_research_plan_events(
        sequence INTEGER PRIMARY KEY, plan TEXT NOT NULL REFERENCES v4_research_plans(id),
        state TEXT NOT NULL, created TEXT NOT NULL, reason TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS v4_research_plan_event_index ON v4_research_plan_events(plan,sequence)",
)


def available(db):
    return db.execute("SELECT 1 FROM sqlite_schema WHERE name='v4_research_plans'").fetchone() is not None


def _initialize(db):
    if available(db):
        return
    for statement in SCHEMA:
        db.execute(statement)
    keys = {"v4_research_plans": "id=NEW.id",
            "v4_research_plan_jobs": "experiment=NEW.experiment OR (plan=NEW.plan AND position=NEW.position)",
            "v4_research_plan_events": "sequence=NEW.sequence"}
    for table, key in keys.items():
        for action in ("UPDATE", "DELETE"):
            db.execute(f"""CREATE TRIGGER {table}_no_{action} BEFORE {action} ON {table}
                         BEGIN SELECT RAISE(ABORT,'Research plan evidence is immutable'); END""")
        db.execute(f"""CREATE TRIGGER {table}_no_replace BEFORE INSERT ON {table}
                     WHEN EXISTS(SELECT 1 FROM {table} WHERE {key})
                     BEGIN SELECT RAISE(ABORT,'Research plan evidence is immutable'); END""")


def _event(db, identifier, state, reason):
    db.execute("INSERT INTO v4_research_plan_events(plan,state,created,reason) VALUES (?,?,?,?)",
               (identifier, state, utc(), reason))


def _record(db, identifier):
    row = db.execute("SELECT payload,digest FROM v4_research_plans WHERE id=?", (identifier,)).fetchone()
    if not row:
        raise ValueError("Select a saved research plan.")
    data = json.loads(row["payload"])
    if state_digest([identifier, data]) != row["digest"]:
        raise ValueError("The research plan specification failed its checksum.")
    events = [dict(item) for item in db.execute("""SELECT state,created,reason FROM v4_research_plan_events
                                                  WHERE plan=? ORDER BY sequence""", (identifier,))]
    return {"id": identifier, "specification": data, "sha256": row["digest"], "events": events, "state": events[-1]["state"]}


def owning_plan(db, experiment):
    if not available(db):
        return None
    return db.execute("""SELECT j.plan, e.state FROM v4_research_plan_jobs j JOIN v4_research_plan_events e
                        ON e.sequence=(SELECT max(sequence) FROM v4_research_plan_events WHERE plan=j.plan)
                        WHERE j.experiment=?""", (experiment,)).fetchone()


def _rows(db, identifier):
    return db.execute("""SELECT e.* FROM v4_research_plan_jobs j JOIN v4_experiments e ON e.id=j.experiment
                         WHERE j.plan=? ORDER BY j.position""", (identifier,)).fetchall()


def _check_bindings(plan, rows):
    studies = plan["specification"]["studies"]
    if len(rows) != len(studies) or any(
            (row["id"], row["dataset"], row["method"], json.loads(row["config"]))
            != (study["experiment"], plan["specification"]["dataset"]["id"], study["method"], study["configuration"])
            for row, study in zip(rows, studies)):
        raise ValueError("A plan study disagrees with its preregistered specification.")


def _wording(value):
    return isinstance(value, str) and 1 <= len(value.strip()) <= 1000


def create(path, dataset, objective, limitations, experiments, *, phase_seconds=60):
    ids = tuple(experiments)
    if not _wording(objective) or not _wording(limitations):
        raise ValueError("Enter an objective and known limitations, each up to 1,000 characters.")
    if not 2 <= len(ids) <= MAX_STUDIES or len(set(ids)) != len(ids):
        raise ValueError("Select two to six different saved drafts.")
    if type(phase_seconds) is not int or not 15 <= phase_seconds <= 120:
        raise ValueError("Choose a budget from 15 to 120 seconds per calculation or verification phase.")
    quality = qualify(path, dataset)
    snapshot = quality["snapshot"]
    if microseconds(snapshot["exclusive_cutoff"]) > microseconds(DEVELOPMENT_END):
        raise ValueError("Select a frozen development dataset within the exclusive cutoff.")
    identifier = uuid4().hex
    with transaction(path) as db:
        _initialize(db)
        studies, designs = [], set()
        for job in ids:
            row = queue._lookup(db, job)
            method = row["method"]
            if row["dataset"] != dataset or method not in METHODS or row["state"] != "draft" or owning_plan(db, job):
                raise ValueError("Choose unused, unqueued drafts from this dataset and a supported plan method.")
            configuration = json.loads(row["config"])
            if configuration["draws"] > MAX_DRAWS:
                raise ValueError(f"Each plan study supports up to {MAX_DRAWS} registered draws.")
            if row["scheduled"] > utc():
                raise ValueError("Use drafts due now. Schedule future work separately in Experiment Manager.")
            keys = {"bayesian": ("threshold", "prior"), "distribution": (),
                    REGIME: ("threshold", "size", "regime_windows", "regime_version"),
                    TEMPORAL_RESEARCH: ("temporal_study",)}[method]
            design = state_digest([method, {key: configuration[key] for key in keys}])
            if design in designs:
                raise ValueError("The plan contains duplicate study designs. A new seed alone does not define a new study.")
            designs.add(design)
            studies.append({"experiment": job, "method": method, "name": row["name"], "configuration": configuration,
                            "assumptions": queue.METHODS[method].assumption})
        spec = {"version": 1, "objective": objective.strip(), "limitations": limitations.strip(), "dataset": snapshot,
                "qualification_sha256": quality["qualification_sha256"], "eligible_observations": quality["observations"]["valid_completed"],
                "studies": studies, "completion": COMPLETION,
                "budget": {"phase_seconds": phase_seconds, "numerical_threads": 1, "max_attempts_per_phase": MAX_ATTEMPTS,
                           "worker_memory_limit": "Existing Windows research worker profile"}}
        db.execute("INSERT INTO v4_research_plans VALUES (?,?,?)", (identifier, canonical(spec), state_digest([identifier, spec])))
        db.executemany("INSERT INTO v4_research_plan_jobs VALUES (?,?,?)",
                       [(job, identifier, position) for position, job in enumerate(ids)])
        _event(db, identifier, "draft", "Approved study configurations saved before queuing.")
    return identifier


def _ongoing(db):
    return db.execute("""SELECT p.id FROM v4_research_plans p JOIN v4_research_plan_events e
                         ON e.sequence=(SELECT max(sequence) FROM v4_research_plan_events WHERE plan=p.id)
                         WHERE e.state IN ('active','paused','cancelling')""").fetchone()


def _change_job(db, row, action):
    state = row["state"]
    if action == "pause" and state in ("queued", "preparing", "running"):
        queue._transition(db, row, "paused", "Research plan paused.")
    if action == "resume" and state == "paused":
        if row["owner"]:
            raise ValueError("Wait for the worker to acknowledge the pause before resuming.")
        queue._transition(db, row, "queued", "Research plan resumed.")
    if action == "resume" and state == "verification pending":
        raise ValueError("Wait for independent verification to acknowledge the pause.")
    if action == "cancel" and state in ("draft", "queued", "preparing", "running", "paused"):
        queue._transition(db, row, "cancelling", "Research plan cancelled.")
        if not row["owner"]:
            queue._transition(db, queue._lookup(db, row["id"]), "cancelled", "Cancelled before execution.")


def request(path, identifier, action):
    with transaction(path) as db:
        plan = _record(db, identifier)
        if action not in ACTIONS.get(plan["state"], ()):
            raise ValueError(f"This research plan is {plan['state']}.")
        if action == "start" and _ongoing(db):
            raise ValueError("Finish or cancel the current research plan before starting another.")
        rows = _rows(db, identifier)
        _check_bindings(plan, rows)
        for row in rows:
            _change_job(db, row, action)
        target = {"start": "active", "resume": "active", "pause": "paused", "cancel": "cancelling"}[action]
        _event(db, identifier, target, f"Investigator requested {action}.")
        if action == "cancel" and not any(row["owner"] for row in rows):
            _event(db, identifier, "cancelled", "All in-flight work accounted for.")


def phase_policy(db, row):
    plan = owning_plan(db, row["id"])
    if not plan:
        return None
    return plan["plan"], _record(db, plan["plan"])["specification"]["budget"]["phase_seconds"]


def attempts(db, job, phase):
    return db.execute("""SELECT count(*) FROM v4_experiment_events
                         WHERE experiment=? AND new_state=? AND old_state<>new_state""", (job, phase)).fetchone()[0]


def claimable(db, row):
    plan = owning_plan(db, row["id"])
    if not plan:
        return True
    if plan["state"] == "paused":
        queue._transition(db, row, "paused", "Research plan paused.")
        return False
    if plan["state"] != "active" or attempts(db, row["id"], "preparing") >= MAX_ATTEMPTS:
        reason = "Calculation attempt limit exhausted." if plan["state"] == "active" else "Research plan closed."
        queue._transition(db, row, "cancelling", reason)
        queue._transition(db, queue._lookup(db, row["id"]), "cancelled", reason)
        return False
    return True


class BudgetExpired(Exception):
    """The preregistered phase has reached its time limit."""


def _verification_slot(path):
    if not path.is_file():
        return None
    with closing(connect(path, read_only=True)) as db:
        if not available(db) or not _ongoing(db):
            return None
    with transaction(path) as db:
        queue._recover(db, utc())
        current = _ongoing(db)
        if not current:
            return None
        identifier = current["id"]
        plan = _record(db, identifier)
        rows = _rows(db, identifier)
        _check_bindings(plan, rows)
        if plan["state"] == "cancelling":
            if not any(row["owner"] for row in rows):
                _event(db, identifier, "cancelled", "All in-flight work accounted for.")
            return None
        if plan["state"] != "active":
            return None
        for row in rows:
            state = row["state"]
            if state in TERMINAL:
                continue
            if state == "draft":
                queue._transition(db, row, "queued", "Preregistered research plan queued this study.")
            if state == "completed":
                if attempts(db, row["id"], "verification pending") >= MAX_ATTEMPTS:
                    continue
                return row["id"], identifier, plan["specification"]["budget"]["phase_seconds"]
            return None
        _event(db, identifier, "finished", "All studies reached a recorded outcome.")
    return None


class PhaseControl:
    def __init__(self, path, experiment, plan, seconds, stop):
        self.path, self.experiment, self.plan = path, experiment, plan
        self.deadline = monotonic() + seconds
        self.stop = stop
        self.next_check = 0.

    def is_set(self):
        now = monotonic()
        if self.stop is not None and self.stop.is_set():
            return True
        if now >= self.deadline:
            raise BudgetExpired
        if now < self.next_check:
            return False
        self.next_check = now + .2
        with closing(connect(self.path, read_only=True)) as db:
            owner = owning_plan(db, self.experiment)
            return not owner or owner["plan"] != self.plan or owner["state"] != "active"


def advance(path, stop):
    """Dispatch one existing verification or make a single draft claimable."""
    slot = _verification_slot(path)
    if not slot:
        return False
    from threadpoolctl import threadpool_limits
    from .research_control import ResearchCancelled
    from .v4_verification import verify

    job, plan, seconds = slot
    try:
        with threadpool_limits(limits=1):
            verify(path, job, cancel=PhaseControl(path, job, plan, seconds, stop), research_plan=plan)
    except ResearchCancelled:
        pass
    except ValueError:
        return False
    return True


def completed_choices(path):
    if not path.is_file():
        return []
    with closing(connect(path, read_only=True)) as db:
        if not available(db):
            return []
        return [(row["name"], row["id"]) for row in db.execute("""
            SELECT p.id, json_extract(p.payload,'$.name') AS name
            FROM v4_research_plans p JOIN v4_research_plan_events e
              ON e.sequence=(SELECT max(sequence) FROM v4_research_plan_events WHERE plan=p.id)
            WHERE e.state='finished' ORDER BY p.rowid DESC
        """)]


def overview(path, dataset):
    if not path.is_file():
        return [], []
    with closing(connect(path, read_only=True)) as db:
        if not available(db):
            return [], [row for row in queue.jobs(path) if row["dataset"] == dataset and row["state"] == "draft" and row["method"] in METHODS]
        ids = db.execute("""SELECT id FROM v4_research_plans WHERE json_extract(payload,'$.dataset.id')=?
                            ORDER BY rowid DESC""", (dataset,)).fetchall()
        plans = [_record(db, row["id"]) for row in ids]
        owned = {row[0] for row in db.execute("SELECT experiment FROM v4_research_plan_jobs")}
    return plans, [row for row in queue.jobs(path) if row["id"] not in owned and row["dataset"] == dataset
                   and row["state"] == "draft" and row["method"] in METHODS]


def _finding(method, result):
    data = result["calculation"]["findings"]
    if method == "bayesian":
        return {key: data[key] for key in ("hits", "threshold_strictly_above")} | {
            "posterior_mean": data["priors"][0]["mean"], "credible_95": data["priors"][0]["credible_95"]}
    if method == "distribution":
        return {key: data[key] for key in ("median", "median_absolute_deviation")}
    if method == TEMPORAL_RESEARCH:
        from .temporal_research import review_summary

        return review_summary(data)
    inference = data["inference"]
    return {"window_counts": [row["count"] for row in data["windows"]], "inference": inference["status"],
            "reason": inference["reason"], "registered_tests": inference.get("tests", {})}


def summary(path, identifier):
    from .v4_verification import receipt

    with closing(connect(path, read_only=True)) as db:
        if not available(db):
            raise ValueError("Select a saved research plan.")
        plan = _record(db, identifier)
        rows = _rows(db, identifier)
        _check_bindings(plan, rows)
    studies = []
    for row in rows:
        archive = queue.read(path, row["id"])
        result, result_sha = archive["result"], archive["result_sha256"]
        proof = receipt(path, row["id"])
        checked = bool(result and proof and proof["passed"] and proof["result_sha256"] == result_sha
                       and proof["development_cutoff"] == DEVELOPMENT_END and all(
                           proof["checks"].get(key) is True for key in
                           ("dataset_identity", "configuration_identity", "exclusive_observation_cutoff", "independent_references")))
        findings = _finding(row["method"], result) if checked else None
        state, detail = archive["experiment"]["state"], archive["experiment"]["detail"]
        if state == "rejected" and proof and proof.get("failure"):
            detail = proof["failure"]
        if state == "completed" and plan["state"] in ("finished", "cancelled"):
            state, detail = "verification_unavailable", "Verification attempt limit exhausted or plan cancelled before replay."
        studies.append({"experiment": row["id"], "method": row["method"], "state": state,
                        "detail": detail, "calculation_verified": checked, "finding": findings,
                        "progress": archive["experiment"]["progress"], "result_sha256": result_sha,
                        "verification_sha256": proof["verification_sha256"] if proof else None,
                        "verification_seconds": proof.get("elapsed_seconds") if proof else None,
                        "seconds": result["elapsed_seconds"] if result else None,
                        "resources": result["resource_allocation"] if result else None})
    return {**plan, "studies": studies}


def plan_aggregate(path, identifier):
    """Derive the outbound allowlist from plan and receipt digests."""
    plan = summary(path, identifier)
    specification = plan["specification"]
    if plan["state"] not in ("finished", "cancelled") or not any(row["calculation_verified"] for row in plan["studies"]):
        raise ValueError("Finish a plan with at least one independently verified calculation before preparing a review.")
    return {"method": METHOD, "version": 1, "plan_id": identifier, "plan_sha256": plan["sha256"],
            "cohort_sha256": specification["dataset"]["fingerprint"], "exclusive_cutoff": specification["dataset"]["exclusive_cutoff"],
            "qualification_sha256": specification["qualification_sha256"], "state": plan["state"],
            "eligible_observations": specification["eligible_observations"],
            "studies": [{key: row[key] for key in ("method", "state", "calculation_verified", "finding", "result_sha256", "verification_sha256")}
                        | {"assumptions": spec["assumptions"]}
                        | ({"stopping_reason": {
                            "failed": "The numerical job stopped before a verified result.",
                            "cancelled": "The numerical job was cancelled.",
                            "rejected": "The saved calculation failed independent verification.",
                            "verification_unavailable": "Independent verification did not finish."
                        }.get(row["state"])}
                           if row["method"] == TEMPORAL_RESEARCH and not row["calculation_verified"] else {})
                        for row, spec in zip(plan["studies"], specification["studies"])],
            "limitations": "Retained retrospective observations. Capture completeness is unknown. Study-level adjustment does not control repeated plan choices."}
