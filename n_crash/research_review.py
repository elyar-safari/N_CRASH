"""Prepare and review local mathematical change proposals without applying them."""

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import PurePosixPath
import re
import subprocess

from .ai_assistant import redact
from .storage import ROOT

VERSION = 1
MAX_BYTES = 65536
SPEC_FIELDS = {"title", "affected_files", "proposed_change", "mathematical_justification", "suggested_tests"}
CODE_PATH = re.compile(r"(?:n_crash|tests)/[A-Za-z0-9_/-]+\.py")
NAME = re.compile(r"[\w .'-]{1,80}")
REVISION = re.compile(r"[0-9a-f]{40}")


def read_json(path):
    with path.open("rb") as stream:
        contents = stream.read(MAX_BYTES + 1)
    if len(contents) > MAX_BYTES:
        raise ValueError("The review input exceeds the local size limit.")
    return json.loads(contents)


def digest(record):
    return sha256(json.dumps(record, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")).encode("utf-8")).hexdigest()


def write_new(path, record):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(record, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def git_output(*args, root):
    return subprocess.check_output(["git", *args], cwd=root, text=True, encoding="utf-8", timeout=12,
                                   stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).strip()


def code_path(path):
    return (isinstance(path, str) and CODE_PATH.fullmatch(path)
            and PurePosixPath(path).as_posix() == path)


def clean_text(value, limit):
    return isinstance(value, str) and 0 < len(value.strip()) <= limit and redact(value) == value


def validate_spec(spec):
    if not isinstance(spec, dict) or spec.keys() != SPEC_FIELDS:
        raise ValueError("Use the mathematical review proposal fields.")
    files, tests = spec["affected_files"], spec["suggested_tests"]
    if not isinstance(files, list) or not 1 <= len(files) <= 20 or not all(map(code_path, files)):
        raise ValueError("List 1–20 relative Python paths under n_crash or tests.")
    if files != sorted(set(files)):
        raise ValueError("List each proposed path once in sorted order.")
    if not isinstance(tests, list) or not 1 <= len(tests) <= 12 or not all(clean_text(item, 500) for item in tests):
        raise ValueError("List 1–12 scoped regression tests for independent review.")
    for field, limit in (("title", 120), ("proposed_change", 4000), ("mathematical_justification", 4000)):
        if not clean_text(spec[field], limit):
            raise ValueError("Each narrative field must contain bounded text free of credentials.")


def prepare(spec, *, root=ROOT):
    validate_spec(spec)
    revision = git_output("rev-parse", "--verify", "HEAD^{commit}", root=root)
    fingerprints = {}
    for name in spec["affected_files"]:
        entries = git_output("ls-tree", revision, "--", name, root=root).splitlines()
        if len(entries) != 1 or not entries[0].startswith(("100644 blob ", "100755 blob ")):
            raise ValueError(f"Choose an existing regular source file at the checkpoint ({name}).")
        fingerprints[name] = entries[0].split()[2]
    packet = {"version": VERSION, "source_checkpoint": revision, "files": fingerprints, "proposal": spec,
              "rollback_checkpoint": revision}
    return {"review_packet": packet, "packet_sha256": digest(packet), "status": "awaiting_independent_review"}


def verify(artifact, *, root=ROOT):
    packet = artifact["review_packet"]
    if type(packet.get("version")) is not int or packet["version"] != VERSION:
        raise ValueError("The review packet version is unavailable.")
    if digest(packet) != artifact["packet_sha256"]:
        raise ValueError("The proposal checksum differs.")
    revision = packet["source_checkpoint"]
    if not isinstance(revision, str) or not REVISION.fullmatch(revision) or revision != packet["rollback_checkpoint"]:
        raise ValueError("The source and rollback checkpoints must bind the same Git commit.")
    validate_spec(packet["proposal"])
    if set(packet["files"]) != set(packet["proposal"]["affected_files"]):
        raise ValueError("The file inventory differs from the proposal.")
    for name, expected in packet["files"].items():
        entries = git_output("ls-tree", revision, "--", name, root=root).splitlines()
        if (len(entries) != 1 or not entries[0].startswith(("100644 blob ", "100755 blob "))
                or entries[0].split()[2] != expected):
            raise ValueError("A recorded file differs from the source checkpoint.")
    expected_status = "awaiting_independent_review"
    if "independent_review" in artifact:
        review = artifact["independent_review"]
        if digest(review) != artifact["review_sha256"] or review["packet_sha256"] != artifact["packet_sha256"]:
            raise ValueError("The independent review checksum or source binding differs.")
        if (not NAME.fullmatch(review["reviewer"]) or review["verdict"] not in ("recommend_approval", "changes_required")
                or not clean_text(review["technical_findings"], 4000)):
            raise ValueError("The independent review fields are invalid.")
        expected_status = ("awaiting_human_decision" if review["verdict"] == "recommend_approval"
                           else "changes_required")
    if "human_decision" in artifact:
        decision = artifact["human_decision"]
        if (digest(decision) != artifact["decision_sha256"]
                or decision["review_sha256"] != artifact["review_sha256"] or not NAME.fullmatch(decision["approver"])
                or artifact["independent_review"]["reviewer"].casefold() == decision["approver"].casefold()
                or decision["decision"] != "approve_proposal"
                or artifact["independent_review"]["verdict"] != "recommend_approval"):
            raise ValueError("The recorded decision must bind a separate recommended independent review.")
        expected_status = "approved_proposal"
    if artifact["status"] != expected_status:
        raise ValueError("The reported review status differs from the recorded decision.")
    return True


def review(prepared, packet_hash, reviewer, verdict, findings, *, root=ROOT):
    verify(prepared, root=root)
    if (prepared["status"] != "awaiting_independent_review" or packet_hash != prepared["packet_sha256"]
            or not NAME.fullmatch(reviewer) or not clean_text(findings, 4000)
            or verdict not in ("recommend_approval", "changes_required")):
        raise ValueError("Bind the exact packet and enter a local independent review.")
    record = {"packet_sha256": packet_hash, "reviewer": reviewer, "verdict": verdict,
              "technical_findings": findings, "recorded_at": datetime.now(timezone.utc).isoformat()}
    return dict(prepared, independent_review=record, review_sha256=digest(record),
                status="awaiting_human_decision" if verdict == "recommend_approval" else "changes_required")


def approve(reviewed, review_hash, approver, *, root=ROOT):
    verify(reviewed, root=root)
    if (reviewed["status"] != "awaiting_human_decision" or reviewed["review_sha256"] != review_hash
            or reviewed["independent_review"]["verdict"] != "recommend_approval"
            or not NAME.fullmatch(approver) or reviewed["independent_review"]["reviewer"].casefold() == approver.casefold()):
        raise ValueError("A different named human must bind the exact recommended independent review.")
    record = {"review_sha256": review_hash, "decision": "approve_proposal", "approver": approver,
              "recorded_at": datetime.now(timezone.utc).isoformat()}
    return dict(reviewed, human_decision=record, decision_sha256=digest(record), status="approved_proposal")
