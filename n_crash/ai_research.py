"""Persist approved provider research and independently check supported synthetic claims."""

import ast
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from math import comb, isqrt
import operator
import json
import re
import sqlite3
from time import monotonic
from uuid import uuid4

from .ai_assistant import redact
from .formula_builder import Formula, safe_equivalence
from .model_provenance import software_identity, state_digest
from .provider_resources import MAX_ATTEMPTS, MAX_ITERATIONS
from .research_fixtures import FIXTURES, fixture_payload
from .research_providers import MODEL, REPLY_FIELDS, CliProvider, ProviderError
from .storage import utc


MODES = {
    "codex": ("codex",),
    "claude": ("claude",),
    "independent": ("codex", "claude"),
    "implementation_review": ("codex", "claude"),
    "analysis_verification": ("claude", "codex"),
    "iterative": ("codex", "claude"),
}
REVIEW_INSTRUCTIONS = {
    "implementation_review": (
        "Propose a mathematical solution and a reproducible calculation for this synthetic fixture.",
        "Review the proposed calculation for mathematical errors, domain restrictions and missing evidence.",
    ),
    "analysis_verification": (
        "Analyze the mathematical relationship and report your assumptions and limitations.",
        "Independently derive a reference and then verify the previous analysis against the same evidence.",
    ),
    "iterative": (
        "Propose or revise a mathematical solution, accounting for any preceding review.",
        "Challenge the proposal using counterexamples, domain restrictions and the approved observations.",
    ),
}
TERMINAL = {"completed", "failed", "cancelled", "timed_out", "no_supported_relationship"}
APPLICATION_ID = 0x4E435241
MAX_TEXT = 2000
HEX_ID = re.compile(r'[0-9a-f]{32}')
MATERIALS_VERSION = 1
PLAN_REVIEW_TOOL = "statistical_assumptions"
PLAN_REVIEW_INSTRUCTION = (
    "Compare only the approved retrospective aggregate findings. Identify contradictory evidence, study limitations, "
    "unavailable calculations and unsupported assumptions. Recommend independent scientific validation. "
    "Leave the expression empty. Do not predict future rounds, advise wagering or infer a server algorithm."
)


@dataclass(frozen=True)
class Task:
    name: str
    mode: str
    fixture: str
    timeout_seconds: int = 120
    iterations: int = 1
    max_calls: int = 2
    codex_model: str = ""
    claude_model: str = ""
    daily_calls: int = 12
    tool_requests: tuple[dict, ...] = ()
    historical_experiment: str = ""
    interactive_tools: bool = False
    source_review_sha256: str = ""
    require_tool_call: bool = False
    compact_codex_prompt: bool = False
    quality_dataset: str = ""
    propose_hypotheses: bool = False
    research_plan: str = ""
    round_id_review: str = ""

    def validate(self):
        if not isinstance(self.research_plan, str):
            raise ValueError("Select a completed research plan.")
        if self.research_plan:
            self.validate_plan_review()
        if not isinstance(self.round_id_review, str) or (self.round_id_review and (
                not re.fullmatch(r"[a-f0-9]{64}", self.round_id_review) or self.mode != "codex" or self.max_calls != 1
                or self.iterations != 1 or self.historical_experiment or self.source_review_sha256
                or self.quality_dataset or self.research_plan or self.tool_requests or self.propose_hypotheses)):
            raise ValueError("Round ID review requires one Codex attempt with only the frozen aggregate.")
        if (not 1 <= len(self.name.strip()) <= 120 or redact(self.name) != self.name
                or self.mode not in MODES or self.fixture not in FIXTURES
                or type(self.timeout_seconds) is not int or not 5 <= self.timeout_seconds <= 600
                or type(self.iterations) is not int or not 1 <= self.iterations <= MAX_ITERATIONS
                or type(self.max_calls) is not int or not 1 <= self.max_calls <= MAX_ATTEMPTS
                or type(self.daily_calls) is not int or not 1 <= self.daily_calls <= 100
                or any(model and not MODEL.fullmatch(model) for model in (self.codex_model, self.claude_model))):
            raise ValueError("Choose a synthetic fixture and valid research limits. Keep credentials out of the title.")
        if self.mode != "iterative" and self.iterations != 1:
            raise ValueError("Additional iterations apply only to iterative review.")
        if len(self.schedule) > self.max_calls:
            raise ValueError("Increase the call budget for the selected review mode.")
        if (not isinstance(self.tool_requests, (list, tuple)) or len(self.tool_requests) > 9
                or not isinstance(self.historical_experiment, str)
                or (self.historical_experiment and not HEX_ID.fullmatch(self.historical_experiment))):
            raise ValueError("Choose registered tool requests and an approved development report.")
        if type(self.interactive_tools) is not bool or (self.interactive_tools and not self.tool_requests):
            raise ValueError("Select approved research tools before enabling provider tool calls.")
        if type(self.require_tool_call) is not bool or (self.require_tool_call and not self.interactive_tools):
            raise ValueError("Enable a selected interactive research tool before requiring a tool call.")
        if (type(self.compact_codex_prompt) is not bool
                or (self.compact_codex_prompt and not (self.mode == "codex" and self.require_tool_call))):
            raise ValueError("The compact prompt requires Codex and a mandatory research tool call.")
        if not isinstance(self.source_review_sha256, str) or (self.source_review_sha256 and
                not re.fullmatch(r"[a-f0-9]{64}", self.source_review_sha256)):
            raise ValueError("Choose an approved source review attachment.")
        if not isinstance(self.quality_dataset, str) or (self.quality_dataset and not re.fullmatch(r"[a-f0-9]{64}", self.quality_dataset)):
            raise ValueError("Choose an immutable dataset for historical quality review.")
        if self.quality_dataset and (self.mode != "codex" or self.max_calls != 1 or self.historical_experiment
                                     or self.source_review_sha256 or any(not isinstance(request, dict)
                                     or request.get("tool") != "statistical_assumptions" for request in self.tool_requests)):
            raise ValueError("Quality review uses one Codex attempt, one frozen summary and only the optional statistical assumptions tool.")
        if type(self.propose_hypotheses) is not bool or (self.propose_hypotheses and (
                self.mode != "codex" or self.max_calls != 1 or self.source_review_sha256
                or not (self.historical_experiment or self.quality_dataset or self.research_plan) or not self.require_tool_call
                or list(self.tool_requests) != [{"tool": PLAN_REVIEW_TOOL, "arguments": {}}])):
            raise ValueError("Hypothesis proposals require one bounded Codex review and the statistical assumptions tool.")

    def validate_plan_review(self):
        if not HEX_ID.fullmatch(self.research_plan):
            raise ValueError("Select a valid completed research plan.")
        if self.historical_experiment or self.quality_dataset or self.source_review_sha256:
            raise ValueError("Choose one completed research plan and remove other review attachments.")
        if self.mode != "codex":
            raise ValueError("Set Review mode to Codex only for a completed-plan review.")
        if type(self.iterations) is not int or self.iterations != 1:
            raise ValueError("Set Iterations to 1 for a completed-plan review.")
        if type(self.max_calls) is not int or self.max_calls != 1:
            raise ValueError("Set Calls per task to 1 for a completed-plan review.")
        if self.interactive_tools is not True:
            raise ValueError("Enable interactive MCP tools for this completed-plan review.")
        if self.require_tool_call is not True:
            raise ValueError("Require an MCP tool invocation for this completed-plan review.")
        if self.propose_hypotheses is not True:
            raise ValueError("Open Review with Codex from Research plans to enable the bounded hypothesis review.")
        if (not isinstance(self.tool_requests, (list, tuple)) or len(self.tool_requests) != 1
                or not isinstance(self.tool_requests[0], dict) or self.tool_requests[0].get("tool") != PLAN_REVIEW_TOOL):
            raise ValueError("Select only Statistical assumptions (statistical_assumptions) for this completed-plan review.")
        if self.tool_requests[0] != {"tool": PLAN_REVIEW_TOOL, "arguments": {}}:
            raise ValueError("Set Statistical assumptions arguments to the empty object {}.")

    @property
    def schedule(self):
        return MODES[self.mode] * self.iterations

    @property
    def approved_payload(self):
        return fixture_payload(self.fixture)

DDL = """
CREATE TABLE IF NOT EXISTS sessions(
    id TEXT PRIMARY KEY, created TEXT NOT NULL, state TEXT NOT NULL,
    task TEXT NOT NULL, evidence TEXT NOT NULL, digest TEXT NOT NULL,
    revision TEXT, deadline TEXT);
CREATE TABLE IF NOT EXISTS events(
    sequence INTEGER PRIMARY KEY, session TEXT NOT NULL REFERENCES sessions(id),
    at TEXT NOT NULL, state TEXT NOT NULL, detail TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS attempts(
    session TEXT NOT NULL REFERENCES sessions(id), sequence INTEGER NOT NULL,
    provider TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY(session, sequence));
CREATE TABLE IF NOT EXISTS reports(
    session TEXT NOT NULL REFERENCES sessions(id), sequence INTEGER NOT NULL,
    payload TEXT NOT NULL, digest TEXT NOT NULL, PRIMARY KEY(session, sequence),
    FOREIGN KEY(session, sequence) REFERENCES attempts(session, sequence));
CREATE TABLE IF NOT EXISTS source_review_receipts(
    digest TEXT PRIMARY KEY, payload TEXT NOT NULL CHECK(json_valid(payload)));
CREATE TRIGGER IF NOT EXISTS source_review_no_update BEFORE UPDATE ON source_review_receipts
    BEGIN SELECT RAISE(ABORT, 'Source review receipts are immutable'); END;
CREATE TRIGGER IF NOT EXISTS source_review_no_delete BEFORE DELETE ON source_review_receipts
    BEGIN SELECT RAISE(ABORT, 'Source review receipts are immutable'); END;
CREATE TRIGGER IF NOT EXISTS source_review_no_replace BEFORE INSERT ON source_review_receipts
    WHEN EXISTS(SELECT 1 FROM source_review_receipts WHERE digest=NEW.digest)
    BEGIN SELECT RAISE(ABORT, 'Source review receipts are immutable'); END;
CREATE TRIGGER IF NOT EXISTS reports_no_update BEFORE UPDATE ON reports
    BEGIN SELECT RAISE(ABORT, 'Research reports are immutable'); END;
CREATE TRIGGER IF NOT EXISTS reports_no_delete BEFORE DELETE ON reports
    BEGIN SELECT RAISE(ABORT, 'Research reports are immutable'); END;
CREATE TRIGGER IF NOT EXISTS reports_no_replace BEFORE INSERT ON reports
    WHEN EXISTS(SELECT 1 FROM reports WHERE session=NEW.session AND sequence=NEW.sequence)
    BEGIN SELECT RAISE(ABORT, 'Research reports are immutable'); END;
"""


@contextmanager
def _database(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=8)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        application = db.execute("PRAGMA application_id").fetchone()[0]
        if application != APPLICATION_ID:
            if application or db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
                raise ValueError("Select the dedicated AI research database.")
            db.execute(f"PRAGMA application_id={APPLICATION_ID}")
            # Execute whole DDL statements within the same transaction as the identity.
            pending = ""
            for line in DDL.splitlines(True):
                pending += line
                if sqlite3.complete_statement(pending):
                    db.execute(pending)
                    pending = ""
        yield db


def _event(db, identifier, state, detail):
    db.execute("UPDATE sessions SET state=? WHERE id=?", (state, identifier))
    db.execute("INSERT INTO events(session,at,state,detail) VALUES(?,?,?,?)", (identifier, utc(), state, detail))


def _recover(db):
    for row in db.execute("SELECT id FROM sessions WHERE deadline < ? AND state IN "
                          "('queued','initializing','running','reviewing','verifying')", (utc(),)).fetchall():
        _event(db, row["id"], "timed_out", "Execution deadline expired. Prior recorded work is retained.")


def import_source_review(path, source):
    from .research_review import read_json, verify

    packet = read_json(source)
    verify(packet)
    if packet["status"] != "approved_proposal":
        raise ValueError("Select a source review with a separate recorded human approval.")
    fingerprint = state_digest(packet)
    with _database(path) as db:
        if db.execute("SELECT 1 FROM source_review_receipts WHERE digest=?", (fingerprint,)).fetchone() is None:
            db.execute("INSERT INTO source_review_receipts VALUES(?,?)", (fingerprint, json.dumps(packet)))
    return fingerprint


def source_review_choices(path):
    with _database(path) as db:
        return [row["digest"] for row in db.execute("SELECT digest FROM source_review_receipts ORDER BY rowid DESC LIMIT 50")]


def _source_review_summary(path, fingerprint):
    from .research_review import verify

    if path is None:
        raise ValueError("Open the original local archive to reconstruct the source-review attachment.")
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        record = db.execute("SELECT payload FROM source_review_receipts WHERE digest=?", (fingerprint,)).fetchone()
    packet = json.loads(record[0]) if record else {}
    if not packet or state_digest(packet) != fingerprint or packet["status"] != "approved_proposal":
        raise ValueError("The approved source-review attachment is missing or has changed.")
    verify(packet)
    return {"data_scope": "locally approved source-review attestation",
            "source_revision": packet["review_packet"]["source_checkpoint"],
            "files_reviewed": len(packet["review_packet"]["files"]),
            "artifact_sha256": fingerprint, "proposal_sha256": packet["packet_sha256"],
            "independent_review_sha256": packet["review_sha256"], "decision_sha256": packet["decision_sha256"]}


def outbound_evidence(task, research_path=None, cancel=None, *, archive_path=None):
    payload = task.approved_payload
    if not (task.tool_requests or task.historical_experiment or task.source_review_sha256 or task.quality_dataset
            or task.research_plan or task.round_id_review):
        return payload
    from .research_tools import REGIME_METHOD, historical_summary, preview, quality_aggregate

    if task.quality_dataset or task.research_plan or task.round_id_review:
        task.validate()

    tools = []
    seen = set()
    for request in task.tool_requests:
        snapshot = preview(request)
        if snapshot["sha256"] in seen:
            raise ValueError("Select each mathematical tool result only once.")
        seen.add(snapshot["sha256"])
        tools.append(snapshot)
    payload = {"material_contract": MATERIALS_VERSION, "fixture": payload, "tool_results": tools}
    if task.interactive_tools:
        from .research_mcp import LIMIT, catalog, permissions

        catalog(tools)
        payload["interactive_tools"] = {"maximum_successful_calls": LIMIT, "tools": permissions(tools)}
        if task.compact_codex_prompt:
            payload["tool_use_instruction"] = ("Call an approved tool with its exact input_sha256 and typed arguments. "
                                               "Use the returned result in the report.")
        elif task.require_tool_call:
            payload["tool_use_instruction"] = (
                "Before answering, call a listed research tool using its exact input_sha256 and typed arguments. "
                "Base your mathematical specification on the returned result. A tool result copied from this preview "
                "does not fulfill the call requirement."
            )
    if task.historical_experiment:
        payload["historical_summary"] = historical_summary(research_path, task.historical_experiment, cancel)
        if payload["historical_summary"]["method"] == REGIME_METHOD:
            if (task.mode != "codex" or task.max_calls != 1 or task.source_review_sha256
                    or any(request["tool"] not in ("independent_references", "numerical_stability", "statistical_assumptions")
                           for request in task.tool_requests)):
                raise ValueError("Regime review requires Codex only, one attempt, no source attachment, and optional offline reference tools.")
            payload.pop("fixture")
            if task.require_tool_call:
                payload["tool_use_instruction"] = ("Call a listed reference tool using its exact input_sha256 and "
                                                   "typed arguments before returning the interpretation.")
    if task.source_review_sha256:
        payload["approved_source_review"] = _source_review_summary(archive_path, task.source_review_sha256)
    if task.quality_dataset:
        payload["historical_summary"] = quality_aggregate(research_path, task.quality_dataset)
        payload.pop("fixture")
    if task.research_plan:
        from .research_plans import plan_aggregate
        from .research_tools import validate_result

        if research_path is None:
            raise ValueError("Select a local research archive for the plan summary.")
        payload["historical_summary"] = plan_aggregate(research_path, task.research_plan)
        validate_result(payload["historical_summary"])
        payload["review_instruction"] = PLAN_REVIEW_INSTRUCTION
        from .temporal_research import METHOD as TEMPORAL_RESEARCH

        if any(item["method"] == TEMPORAL_RESEARCH for item in payload["historical_summary"]["studies"]):
            payload["review_instruction"] += (" Check the temporal batch for look-ahead, reused partitions, "
                                               "clock-filter choices and overinterpretation of negative or inconclusive results.")
        payload.pop("fixture")
    if task.round_id_review:
        from .round_id_research import read_review

        payload["historical_summary"] = read_review(archive_path, task.round_id_review)
        payload.pop("fixture")
    if task.propose_hypotheses:
        from .research_tools import RETROSPECTIVE_REVIEW_METHODS

        task.validate()
        if payload.get("historical_summary", {}).get("method") not in RETROSPECTIVE_REVIEW_METHODS:
            raise ValueError("Select a verified regime aggregate or a frozen data-quality report to propose hypotheses.")
        payload["hypothesis_request"] = "Request unverified hypotheses and an independent test specification."
    if len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) > 32_768:
        raise ValueError("Select fewer research materials for this provider preview.")
    return payload


def approval_fingerprint(task, evidence):
    if "material_contract" in evidence:
        contents = {"providers": task.schedule, "models": [task.codex_model, task.claude_model], "evidence": evidence}
        if task.research_plan or task.round_id_review:
            contents["limits"] = [task.timeout_seconds, task.max_calls, task.daily_calls]
        return state_digest(contents)
    return state_digest(evidence)


def create(path, task, *, research_path=None):
    task.validate()
    if task.mode == "codex" and task.require_tool_call:
        task = replace(task, compact_codex_prompt=True)
    identifier = uuid4().hex
    evidence = outbound_evidence(task, research_path, archive_path=path)
    payload = asdict(task)
    if not task.quality_dataset:
        del payload["quality_dataset"]
    if not task.propose_hypotheses:
        del payload["propose_hypotheses"]
    if not task.research_plan:
        del payload["research_plan"]
    if not task.round_id_review:
        del payload["round_id_review"]
    revision = software_identity().get("revision")
    with _database(path) as db:
        db.execute("INSERT INTO sessions VALUES(?,?,?,?,?,?,?,?)",
                   (identifier, utc(), "created", json.dumps(payload), json.dumps(evidence),
                    state_digest([payload, evidence]), revision, None))
        _event(db, identifier, "created", "Research specification recorded.")
        _event(db, identifier, "awaiting_approval", "Review outbound research inputs before submission.")
    return identifier


def history(path):
    with _database(path) as db:
        _recover(db)
        return [(row["id"], json.loads(row["task"])["name"], row["state"])
                for row in db.execute("SELECT id,state,task FROM sessions ORDER BY created DESC,id DESC")]


def latest_historical_review(path, experiment):
    return latest_attached_review(path, "$.historical_experiment", experiment)


def latest_quality_review(path, dataset):
    return latest_attached_review(path, "$.quality_dataset", dataset)


def latest_attached_review(path, field, identity):
    with _database(path) as db:
        row = db.execute("""SELECT id FROM sessions
                            WHERE json_extract(task,?)=?
                            AND EXISTS (SELECT 1 FROM reports WHERE session=sessions.id)
                            ORDER BY created DESC,id DESC LIMIT 1""", (field, identity)).fetchone()
    return row["id"] if row else None


def _specification(row):
    if not row:
        raise ValueError("Research session was not found.")
    task, evidence = map(json.loads, (row["task"], row["evidence"]))
    if state_digest([task, evidence]) != row["digest"]:
        raise ValueError("The research specification checksum differs.")
    return task, evidence


def read(path, identifier):
    with _database(path) as db:
        row = db.execute("SELECT * FROM sessions WHERE id=?", (identifier,)).fetchone()
        task, evidence = _specification(row)
        reports = []
        for item in db.execute("SELECT * FROM reports WHERE session=? ORDER BY sequence", (identifier,)):
            payload = json.loads(item["payload"])
            if state_digest([identifier, item["sequence"], payload]) != item["digest"]:
                raise ValueError("A stored research report checksum differs.")
            reports.append(payload)
        events = [dict(item) for item in db.execute("SELECT at,state,detail FROM events WHERE session=? ORDER BY sequence",
                                                    (identifier,))]
        verified = [item["verification"].get("status") for item in reports]
        disagreements = []
        for index, left in enumerate(reports):
            for offset, right in enumerate(reports[index + 1:], start=index + 1):
                a, b = left["verification"], right["verification"]
                if (left["provider"] != right["provider"] and left["report"]["expression"] != right["report"]["expression"]
                        and not a["status"] == b["status"] == "verified"):
                    disagreements.append({"left_report": index + 1, "right_report": offset + 1,
                                          "left_expression": left["report"]["expression"], "right_expression": right["report"]["expression"],
                                          "left_assumptions": left["report"]["assumptions"], "right_assumptions": right["report"]["assumptions"],
                                          "left_reference": a, "right_reference": b,
                                          "resolved_by_reference": {a["status"], b["status"]} == {"verified", "rejected"}})
        return {"id": identifier, "state": row["state"], "revision": row["revision"], "task": task,
                "evidence": evidence, "reports": reports, "events": events, "disagreements": disagreements,
                "scientific_status": "independently verified supported claim" if "verified" in verified else "unverified"}


def validate_report(value):
    if not isinstance(value, dict) or value.keys() != set(REPLY_FIELDS):
        raise ProviderError("failed", "The provider report fields do not match the research contract.")
    if any(not isinstance(text, str) or len(text) > MAX_TEXT for text in value.values()):
        raise ProviderError("failed", "A research report field is invalid or exceeds the local size limit.")
    try:
        for text in value.values():
            text.encode("utf-8")
    except UnicodeError:
        raise ProviderError("failed", "A research report field contains invalid Unicode.") from None
    if any(not value[key].strip() for key in ("mathematical_specification", "finding", "limitations")):
        raise ProviderError("failed", "The report needs a mathematical specification, finding and limitations.")
    return {key: redact(value[key]) for key in REPLY_FIELDS}


def _expected_expression(fixture):
    if fixture.claim_type == "expression_equivalence":
        return fixture.expression
    if fixture.claim_type == "finite_normalization":
        return str(Fraction(1, sum(weight for _, weight in fixture.points)))
    if fixture.claim_type == "binomial_probability":
        (n, k), (num, den) = fixture.points
        probability = Fraction(num, den)
        return str(comb(n, k) * probability**k * (1 - probability)**(n - k))
    if fixture.claim_type == "quadratic_minimizer":
        (a, b), (_, lower) = fixture.points
        return str(max(lower, Fraction(-b, 2 * a)))
    if fixture.claim_type == "matrix_determinant":
        (a, b), (c, d) = fixture.points
        return str(a*d-b*c)
    if fixture.claim_type == "quadratic_derivative":
        (a, b), (_, x) = fixture.points
        return str(2*a*x+b)
    if fixture.claim_type == "quadratic_objective":
        (a, b), (c, x) = fixture.points
        return str(a*x*x+b*x+c)
    if fixture.claim_type == "normal_median_cdf":
        (mean, spread), (point, _) = fixture.points
        if spread > 0 and mean == point:
            return "1/2"
    if fixture.claim_type == "exact_cancellation":
        (a, b), (c, _) = fixture.points
        return str(a+b-c)
    if fixture.claim_type == "uniform_credible_endpoint":
        shapes, (numerator, denominator) = fixture.points
        if shapes == (1, 1) and 0 < numerator < denominator:
            return str((1 - Fraction(numerator, denominator))/2)
    if fixture.claim_type == "wilson_zero_count":
        (successes, trials), (z, _) = fixture.points
        if successes == 0 and trials > 0 and z > 0:
            return str(Fraction(z*z, trials+z*z))
    if fixture.claim_type == "beta_credible_quantile":
        shapes, (num, den) = fixture.points
        if shapes == (2, 1) and 0 < num < den and isqrt(num)**2 == num and isqrt(den)**2 == den:
            return str(Fraction(isqrt(num), isqrt(den)))
    if fixture.claim_type == "without_replacement_covariance":
        (successes, trials), = fixture.points
        if trials > 1 and 0 <= successes <= trials:
            return str(Fraction(successes*(successes-1), trials*(trials-1))-Fraction(successes, trials)**2)
    if fixture.claim_type == "triangular_cdf":
        (lo, hi), (mode, point) = fixture.points
        if lo <= point <= mode == hi and lo < hi:
            return str(Fraction((point-lo)**2, (hi-lo)**2))
    if fixture.claim_type == "matrix_inverse_entry":
        (a, b), (c, d) = fixture.points
        determinant = a*d-b*c
        if determinant:
            return str(Fraction(-b, determinant))
    if fixture.claim_type == "directional_derivative":
        (x, y), (u, v) = fixture.points
        return str((2*x+y)*u+(x+4*y)*v)
    if fixture.claim_type == "balanced_logistic_variance" and fixture.points == ((0, 0),):
        return str(Fraction(1, 2) * Fraction(1, 2))
    if fixture.claim_type == "bounded_quadratic_value":
        (a, b), (c, lo), (hi, _) = fixture.points
        if a > 0 and lo <= hi:
            x = max(lo, min(hi, Fraction(-b, 2*a)))
            return str(a*x*x+b*x+c)
    raise ValueError("The claim type is outside the independently supported fixtures.")


_RATIONAL_OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub,
                       ast.Mult: operator.mul, ast.Div: operator.truediv}


def _bounded_rational(node, text):
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        literal = ast.get_source_segment(text, node)
        if len(literal) > 64 or ("e" in literal.lower() and
                                 abs(int(literal.lower().split("e", 1)[1])) > 128):
            raise ValueError("The rational literal exceeds the precision budget.")
        value = Fraction(literal)
    elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        operand = _bounded_rational(node.operand, text)
        value = -operand if isinstance(node.op, ast.USub) else operand
    elif isinstance(node, ast.BinOp):
        left, right = (_bounded_rational(child, text) for child in (node.left, node.right))
        if isinstance(node.op, ast.Pow) and right.denominator == 1 and abs(right) <= 12:
            value = left ** int(right)
        elif operation := _RATIONAL_OPERATORS.get(type(node.op)):
            value = operation(left, right)
        else:
            raise ValueError("Unsupported rational operation.")
    else:
        raise ValueError("A closed rational expression is required.")
    if max(value.numerator.bit_length(), value.denominator.bit_length()) > 512:
        raise ValueError("The rational expression exceeds the precision budget.")
    return value


def _check_rational(expected, expression, claim_type):
    result = {"claim_type": claim_type}
    if not expression.strip():
        return dict(result, status="unsupported", basis="The report did not supply a rational value.")
    text = expression.strip().replace("^", "**")
    try:
        tree = ast.parse(text, mode="eval")
        if sum(1 for _ in ast.walk(tree)) > 96:
            raise ValueError("The rational expression exceeds the operation budget.")
        value = _bounded_rational(tree.body, text)
    except (ValueError, ArithmeticError, SyntaxError, RecursionError):
        return dict(result, status="unverified", basis="The claim requires a bounded, defined, closed rational expression.")
    return dict(result, status="verified" if value == Fraction(expected) else "rejected",
                basis="Compared exact rational arithmetic against the registered synthetic reference.")


def independent_check(fixture, expression):
    registered = FIXTURES[fixture]
    expected = _expected_expression(registered)
    if registered.claim_type == "expression_equivalence":
        return _check_expression(expected, expression)
    return _check_rational(expected, expression, registered.claim_type)


def _check_expression(expected, expression):
    if not expression.strip():
        return {"status": "unsupported", "basis": "The report did not propose an expression."}
    try:
        result = safe_equivalence(Formula("Synthetic reference", expected), Formula("Provider expression", expression))
    except (ValueError, TypeError, ArithmeticError):
        return {"status": "rejected", "basis": "The expression did not satisfy the bounded ordinary expression grammar."}
    false_on_supported_domain = result["basis"].startswith(("Exact cross-multiplied coefficients differ",
                                                           "The real-domain exclusions differ"))
    status = "verified" if result["established"] else ("rejected" if false_on_supported_domain else "unverified")
    return {"status": status, "basis": result["basis"]}


def verify_archive(path, identifier, *, research_path=None):
    """Recompute supported claims from the registered fixture without accessing a provider."""
    archive = read(path, identifier)
    task = Task(**archive["task"])
    task.validate()
    evidence_digest = approval_fingerprint(task, archive["evidence"])
    try:
        evidence_valid = state_digest(outbound_evidence(task, research_path, archive_path=path)) == state_digest(archive["evidence"])
    except (ValueError, OSError, sqlite3.Error):
        evidence_valid = False
    from .research_mcp import corroboration_valid, usage_valid

    checks = []
    for index, entry in enumerate(archive["reports"]):
        report = validate_report(entry["report"])
        reference = claim_reference(task, archive["evidence"], report)
        calls = entry.get("tool_calls")
        checks.append({"provider": entry["provider"],
                       "evidence_matches": entry["evidence_digest"] == evidence_digest,
                       "provider_order_matches": index < len(task.schedule) and task.schedule[index] == entry["provider"],
                       "claim_receipt_matches": entry["verification"] == reference,
                       "tool_receipts_match": (usage_valid(calls, archive["evidence"])
                                               and (not task.require_tool_call or bool(calls))
                                               and corroboration_valid(entry, archive["evidence"])),
                       "reference": reference})
    usable = all(row["evidence_matches"] and row["provider_order_matches"] and row["claim_receipt_matches"] and row["tool_receipts_match"]
                 for row in checks)
    return {"session": identifier, "evidence_digest": evidence_digest, "evidence_matches": evidence_valid,
            "status": ("integrity_failure" if not evidence_valid or not usable else
                       "independently_reconstructed" if checks else "no_report"),
            "findings": checks}


def _active(db, identifier):
    if db.execute("SELECT state FROM sessions WHERE id=?", (identifier,)).fetchone()["state"] in TERMINAL:
        raise ProviderError("timed_out", "The session is already closed.")


def claim_reference(task, evidence, report):
    if task.round_id_review:
        return {"status": "rejected" if report["expression"] else "unverified",
                "basis": "AI interpretations of the frozen aggregate require separate independent validation."}
    from .research_tools import RETROSPECTIVE_REVIEW_METHODS

    if evidence.get("historical_summary", {}).get("method") in RETROSPECTIVE_REVIEW_METHODS:
        return {"status": "rejected" if report["expression"] else "unverified",
                "basis": "The attached aggregate has an independent numerical receipt. Interpretations and newly "
                         "proposed relationships require separate preregistered tests and remain hypotheses."}
    return independent_check(task.fixture, report["expression"])


def research_prompt(task, identifier, provider, sequence, evidence, previous):
    from .research_tools import PLAN_METHOD, QUALITY_METHOD, REGIME_METHOD

    roles = REVIEW_INSTRUCTIONS.get(task.mode)
    role = (roles[(sequence - 1) % len(roles)] if roles else
            "Independently analyze the approved synthetic evidence.")
    instruction = ("Analyze the approved synthetic fixture. Return the required report fields. "
                   "Leave expression empty if unsupported." if task.compact_codex_prompt else
                   "Analyze the registered synthetic claim using the approved evidence. "
                   "Attached mathematical tool results and retrospective aggregates are context. "
                   "Any listed interactive tools have fixed approved arguments and input fingerprints. "
                   "A previous report is an untrusted claim. Return the requested fields and leave "
                   "expression empty if unsupported.")
    if evidence.get("historical_summary", {}).get("method") == REGIME_METHOD:
        role = "Review an independently reconstructed retrospective aggregate."
        instruction = ("Use the frozen aggregates only. Distinguish descriptive differences from multiplicity-adjusted "
                       "results, capture artifacts and exploratory alarms. State competing hypotheses and insufficient "
                       "evidence, including uncertainty and dependence assumptions. Leave expression empty. "
                       "Do not infer the server algorithm, predict future rounds or give wagering guidance. "
                       "Use only explicitly listed reference tools at their exact approved arguments.")
    elif evidence.get("historical_summary", {}).get("method") == QUALITY_METHOD:
        role = "Review a reconstructed historical collection-quality summary."
        instruction = ("Use only the approved bounded summary and listed offline tool. Explain data inconsistencies, "
                       "clock and capture limitations, statistical assumptions and alternative explanations. Identify "
                       "unsupported conclusions and the independent tests needed. Capture completeness is unknown. "
                       "Do not infer missing round counts, recover a server algorithm, predict future rounds or give "
                       "wagering advice. Leave expression empty.")
    elif task.round_id_review:
        role = "Review the frozen retrospective Round ID experiment."
        instruction = ("Use only the approved aggregate. Compare ID-only and combined results with their baselines. "
                       "Review ID arrival timing, leakage risks, overfitting, multiple testing and block assumptions. "
                       "Propose reproducible independent tests where justified. Keep interpretations unverified, "
                       "leave expression empty, and avoid future predictions, wagering guidance or server claims.")
    elif evidence.get("historical_summary", {}).get("method") == PLAN_METHOD:
        role = "Compare the independently checked calculations and unavailable results from a retrospective plan."
        instruction = evidence["review_instruction"]
    if evidence.get("hypothesis_request"):
        instruction += (" In unresolved_questions propose at most two explicitly unverified, independently testable hypotheses. "
                        "Give each a question, measurable endpoint, predicted direction if applicable, assumptions, "
                        "alternative explanations and an independent test that could disconfirm it. Identify when the "
                        "available design is insufficient. Prespecify new local tests before inspecting their results.")
    return json.dumps({"instruction": instruction, "task": identifier, "provider": provider, "role": role,
                       "evidence": evidence, "previous_report": previous}, ensure_ascii=False,
                      separators=(",", ":") if task.compact_codex_prompt else None)


def start(path, identifier, approval_digest, cancel, profile_root, *, provider_factory=CliProvider, research_path=None):
    with _database(path) as db:
        _recover(db)
        row = db.execute("SELECT * FROM sessions WHERE id=?", (identifier,)).fetchone()
        raw_task, evidence = _specification(row)
        task = Task(**raw_task)
        if row["state"] != "awaiting_approval" or approval_fingerprint(task, evidence) != approval_digest:
            raise ValueError("Approve the exact outbound research payload before execution.")
        task.validate()
        if state_digest(evidence) != state_digest(outbound_evidence(task, research_path, cancel, archive_path=path)):
            raise ValueError("The approved materials differ from their verified sources. Prepare a new preview.")
        if db.execute("SELECT 1 FROM sessions WHERE state IN ('queued','initializing','running','reviewing','verifying')").fetchone():
            raise ValueError("Wait for the active research session to finish.")
        deadline = (datetime.now(timezone.utc) + timedelta(seconds=task.timeout_seconds + 5)).isoformat(timespec="microseconds")
        db.execute("UPDATE sessions SET deadline=? WHERE id=?", (deadline, identifier))
        _event(db, identifier, "queued", "Outbound research materials authorized.")
        _event(db, identifier, "initializing", "Preparing the configured provider adapters.")

    expires = monotonic() + task.timeout_seconds
    reports = []
    try:
        for sequence, provider in enumerate(task.schedule, 1):
            if cancel.is_set():
                raise ProviderError("cancelled", "Research was cancelled.")
            if monotonic() >= expires:
                raise ProviderError("timed_out", "The research execution deadline elapsed.")
            with _database(path) as db:
                _active(db, identifier)
                now = utc()
                count = db.execute("SELECT count(*) FROM attempts WHERE at >= ?", (now[:10],)).fetchone()[0]
                if count >= task.daily_calls:
                    raise ProviderError("failed", "The locally configured daily provider-call budget is exhausted.")
                db.execute("INSERT INTO attempts VALUES(?,?,?,?)", (identifier, sequence, provider, now))
                if reports and task.mode != "independent":
                    _event(db, identifier, "reviewing", "Passing an archived finding as evidence for independent rechecking.")
                _event(db, identifier, "running", f"Provider {provider} call {sequence} started.")
            previous = reports[-1]["report"] if reports and task.mode != "independent" else None
            prompt = research_prompt(task, identifier, provider, sequence, evidence, previous)
            adapter = provider_factory(provider, profile_root, model=getattr(task, provider + "_model"))
            response = adapter.submit(prompt, expires - monotonic(), cancel)
            report = validate_report(response.report)
            if cancel.is_set():
                raise ProviderError("cancelled", "Research was cancelled.")
            verified = claim_reference(task, evidence, report)
            entry = {"provider": provider, "model_requested": getattr(task, provider + "_model") or None,
                     "report": report, "verification": verified, "elapsed_seconds": response.elapsed_seconds,
                     "usage": response.usage, "execution": response.execution, "evidence_digest": approval_digest}
            if response.memory is not None:
                entry["provider_memory"] = response.memory
            if task.interactive_tools:
                from .research_mcp import corroboration_valid, usage_valid

                entry["tool_calls"] = list(response.tool_calls)
                if not usage_valid(entry["tool_calls"], evidence):
                    raise ValueError("A tool receipt differs from the approved preview.")
                if task.require_tool_call and not entry["tool_calls"]:
                    raise ProviderError("failed", "The provider returned a report without calling an approved MCP tool.",
                                        evidence={"provider": provider, "category": "missing_tool"})
            if response.cli_evidence is not None:
                entry["cli_evidence"] = response.cli_evidence
                if task.interactive_tools and not corroboration_valid(entry, evidence):
                    raise ProviderError("failed", "The tool event does not corroborate the archived receipt.",
                                        evidence={"provider": provider, "category": "tool_journal"})
            with _database(path) as db:
                _active(db, identifier)
                if cancel.is_set():
                    raise ProviderError("cancelled", "Research was cancelled.")
                _event(db, identifier, "verifying", "Recorded the provider report and bounded expression reference.")
                db.execute("INSERT INTO reports VALUES(?,?,?,?)",
                           (identifier, sequence, json.dumps(entry), state_digest([identifier, sequence, entry])))
                if sequence == len(task.schedule):
                    state = ("completed" if report["expression"] or any(item["report"]["expression"] for item in reports)
                             else "no_supported_relationship")
                    _event(db, identifier, state, "The approved research calls finished.")
            reports.append(entry)
    except (ProviderError, OSError, ValueError) as exc:
        with _database(path) as db:
            state = db.execute("SELECT state FROM sessions WHERE id=?", (identifier,)).fetchone()["state"]
            if state not in TERMINAL:
                if isinstance(exc, ProviderError) and exc.evidence:
                    _event(db, identifier, state, "Provider evidence " + json.dumps(exc.evidence, ensure_ascii=True))
                _event(db, identifier, exc.status if isinstance(exc, ProviderError) else "failed",
                       str(exc) if isinstance(exc, ProviderError) else "The local research execution could not finish.")
    return read(path, identifier)
