"""Publish an explicitly approved, read-only projection of a Studio AI research export."""

from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import hmac
import json
import re
import sqlite3


PUBLICATIONS = "ai-report-publications.sqlite3"
MAX_PUBLICATIONS = 40
MAX_EXPORT_BYTES = 256_000
MAX_PROJECTION_BYTES = 16_000
PUBLIC_ID = re.compile(r"[0-9a-f]{24}\Z")
DISPLAY_EXPRESSION = re.compile(r"[0-9xX.()+*/^\s-]{1,180}\Z", re.ASCII)
STATES = {"completed", "failed", "cancelled", "timed_out", "no_supported_relationship"}
PROVIDERS = {"codex": "OpenAI Codex", "claude": "Anthropic Claude"}
VERIFICATION = {
    "verified": "The registered synthetic reference reproduced this claim.",
    "rejected": "The independent reference rejected the claim or its input domain.",
    "unsupported": "The report did not supply a supported mathematical claim.",
    "unverified": "The available reference did not establish this claim.",
}


def encoded(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()


def receipt(state, export, approval=None):
    """Review an existing export offline, then optionally publish the exact projection."""
    with export.open("rb") as source:
        raw = source.read(MAX_EXPORT_BYTES + 1)
    return review_bytes(state, raw, approval)


def review_bytes(state, raw, approval=None):
    """Use the same preview and publication checks for exports and the Windows archive."""
    if len(raw) > MAX_EXPORT_BYTES:
        raise ValueError("Choose a Studio Research Center JSON export smaller than 256 KB.")
    try:
        summary = project(json.loads(raw))
    except (AttributeError, KeyError, OverflowError, RecursionError, TypeError, ValueError) as error:
        raise ValueError("Use an intact, closed Research Center export for a built-in synthetic fixture.") from error
    document = encoded(summary)
    if len(document) > MAX_PROJECTION_BYTES:
        raise ValueError("The approved report exceeds the mobile view limit.")
    fingerprint = sha256(sha256(raw).digest() + document).hexdigest()
    if approval is None:
        return {"approval_sha256": fingerprint, "report": summary}
    if not re.fullmatch(r"[0-9a-f]{64}", approval) or not hmac.compare_digest(fingerprint, approval):
        raise ValueError("Preview the report again and approve its exact SHA-256 before publishing.")
    state.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(state / PUBLICATIONS)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS publications (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
                    digest TEXT NOT NULL, payload BLOB NOT NULL)""")
        exists = db.execute("SELECT 1 FROM publications WHERE id=?", (summary["id"],)).fetchone()
        if not exists and db.execute("SELECT count(*) FROM publications").fetchone()[0] >= MAX_PUBLICATIONS:
            raise ValueError("The mobile report list is full. Unpublish a report before adding another.")
        db.execute("""INSERT INTO publications(id,digest,payload) VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET
                   digest=excluded.digest,payload=excluded.payload""",
                   (summary["id"], sha256(document).hexdigest(), document))
    return {"published": summary["id"]}


def project(archive):
    from .ai_research import (FIXTURES, HEX_ID, MATERIALS_VERSION, Task, _expected_expression,
                              approval_fingerprint, independent_check, outbound_evidence, validate_report)
    from .model_provenance import state_digest
    from .research_mcp import usage_valid
    from .research_providers import ProviderError, usage_counts

    identifier, status = archive["id"], archive["state"]
    if not HEX_ID.fullmatch(identifier) or status not in STATES:
        raise ValueError("The archive must identify a closed session.")
    task = Task(**archive["task"])
    task.validate()
    evidence = outbound_evidence(replace(task, historical_experiment="", source_review_sha256=""))
    archived_evidence = archive["evidence"].copy()
    attached = bool(task.historical_experiment or task.source_review_sha256)
    for requested, key in ((task.historical_experiment, "historical_summary"),
                           (task.source_review_sha256, "approved_source_review")):
        if requested and not isinstance(archived_evidence.pop(key), dict):
            raise ValueError("The export is missing its recorded attachment receipt.")
    if attached and "material_contract" not in evidence:
        evidence = {"material_contract": MATERIALS_VERSION, "fixture": evidence, "tool_results": []}
    if state_digest(evidence) != state_digest(archived_evidence):
        raise ValueError("The archived input does not match the registered fixture and approved tools.")
    approved = approval_fingerprint(task, archive["evidence"])
    reports = archive["reports"]
    if not isinstance(reports, list) or not 1 <= len(reports) <= len(task.schedule):
        raise ValueError("The closed archive must contain at least one report in its scheduled provider order.")
    fixture = FIXTURES[task.fixture]
    findings = []
    expressions = []
    for provider, entry in zip(task.schedule, reports):
        if entry["provider"] != provider or entry["evidence_digest"] != approved:
            raise ValueError("The provider or approved inputs differ from the export.")
        try:
            report = validate_report(entry["report"])
        except ProviderError as error:
            raise ValueError("The archived report does not match the structured research format.") from error
        expression = report["expression"]
        reference = independent_check(task.fixture, expression)
        if entry["verification"] != reference or not usage_valid(entry.get("tool_calls"), evidence):
            raise ValueError("The independent claim or typed tool receipt differs.")
        execution = entry["execution"]
        if execution not in ("provider CLI", "local fixture"):
            raise ValueError("The report has an unsupported execution record.")
        expressions.append(expression)
        if attached:
            claim = _expected_expression(fixture) if reference["status"] == "verified" else None
        else:
            claim = " ".join(expression.split()) if DISPLAY_EXPRESSION.fullmatch(expression) else None
        findings.append({"provider": PROVIDERS[provider], "execution": execution,
                         "claim": claim,
                         "verification": reference["status"], "reference": VERIFICATION[reference["status"]],
                         "tool_calls": len(entry.get("tool_calls") or []),
                         "usage": {key: value for key, value in usage_counts(entry.get("usage") or {}).items()
                                   if value <= 10**12}})
    disagreements = []
    for i, left in enumerate(findings):
        for j, right in enumerate(findings[i + 1:], i + 1):
            results = {left["verification"], right["verification"]}
            if left["provider"] != right["provider"] and expressions[i] != expressions[j] and results != {"verified"}:
                disagreements.append({"left": i + 1, "right": j + 1,
                                      "resolved": results == {"verified", "rejected"}})
    return {"id": sha256(f"ncrash-mobile-report:{identifier}".encode()).hexdigest()[:24],
            "task": fixture.title, "question": fixture.scope, "status": status, "findings": findings,
            "limitations": "Verification applies to the registered synthetic fixture. Provider prose and private materials are omitted.",
            "disagreements": disagreements}


def unpublish(state, identifier):
    if not PUBLIC_ID.fullmatch(identifier):
        raise ValueError("Use the mobile publication ID returned when the report was published.")
    path = state / PUBLICATIONS
    if not path.is_file():
        return False
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as db, db:
        return bool(db.execute("DELETE FROM publications WHERE id=?", (identifier,)).rowcount)


def listing(state, limit, before):
    path = state / PUBLICATIONS
    if not path.is_file():
        return {"items": [], "next": None}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        rows = db.execute("""SELECT sequence,digest,payload FROM publications WHERE sequence<?
                           AND length(payload)<=? ORDER BY sequence DESC LIMIT ?""",
                          (before, MAX_PROJECTION_BYTES, limit + 1)).fetchall()
    items = [json.loads(payload) for _, digest, payload in rows[:limit]
             if isinstance(payload, bytes) and sha256(payload).hexdigest() == digest]
    return {"items": items, "next": rows[limit - 1][0] if len(rows) > limit else None}
