"""Read-only comparison of the accepted runtime, historical backups and corrected package."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess

from scripts.build_v4_1_release_acceptance_audit import digest, json_file, read_sealed_zip
from scripts.verify_v4_1_codex_event_candidate import FAILED_DB, PRIOR_AUDIT


def verify(run):
    root = Path.cwd()
    prior_run = root / "build/v4-1-codex-mcp-memory-20261207"
    package = json_file(run / "package-verification.json")
    previous = json_file(prior_run / "package-verification.json")
    candidate, accepted = Path(package["executable"]), Path(previous["executable"])
    assert digest(candidate) == package["executable_sha256"] and digest(accepted) == previous["executable_sha256"]
    companion = root / "N_CRASH_V4_1_LOCAL_COMPLETION_COMPANION.zip"
    companion_sha = digest(companion)
    assert companion_sha == "b6186030fc5fdc2c0fb96d9f916f036a62b44a7beb2820cb2597c194ae2f1c2b"
    preserved = json_file(prior_run / "preservation.json")
    sealed = read_sealed_zip(root / "N_CRASH_V4_1_AUTHENTICATED_CODEX_ACCEPTANCE_AUDIT.zip", PRIOR_AUDIT, 24)
    shortcuts = json.loads(sealed["evidence/shortcut-promotion.json"])
    for label in ("engineering_shortcut", "rollback_shortcut", "candidate", "previous_candidate"):
        assert digest(Path(shortcuts[label])) == shortcuts[label + "_sha256"]
    for rollback in preserved["rollback_targets"]:
        if Path(rollback["shortcut"]) != Path(shortcuts["engineering_shortcut"]):
            assert digest(Path(rollback["shortcut"])) == rollback["shortcut_sha256"]
        assert digest(Path(rollback["target"])) == rollback["executable_sha256"]

    def files(directory):
        return {path.relative_to(directory).as_posix() for path in directory.rglob("*") if path.is_file()}

    assert files(accepted.parent) == files(candidate.parent)
    unchanged = sorted(files(candidate.parent) - {candidate.name, "_internal/build-identity.json"})

    def compare(name):
        checksum = digest(candidate.parent / name)
        assert checksum == digest(accepted.parent / name), name
        return name, checksum

    with ThreadPoolExecutor(max_workers=3) as workers:
        runtime_hashes = dict(workers.map(compare, unchanged))
    assert len(runtime_hashes) == 6322

    failed = prior_run / "candidate-codex-acceptance/provider-acceptance.sqlite3"
    assert digest(failed) == FAILED_DB
    prior_report = json.loads(sealed["evidence/attempt.json"])
    identifier = prior_report["archive"]["id"]
    with closing(sqlite3.connect(failed.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as database:
        assert database.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert database.execute("PRAGMA foreign_key_check").fetchall() == []
        assert database.execute("SELECT state FROM sessions WHERE id=?", (identifier,)).fetchone() == ("failed",)
        assert database.execute("SELECT COUNT(*) FROM reports WHERE session=?", (identifier,)).fetchone() == (0,)
    backup = root / "backups/v4-1-20261207/2026-12-06-802e3a2c83d147839ea86c0fc6a03031"
    for role, expected in preserved["read_only_database_backups"].items():
        file = backup / (role + ".sqlite3")
        assert digest(file) == expected["sha256"]
        with closing(sqlite3.connect(file.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as database:
            assert database.execute("PRAGMA quick_check").fetchone() == ("ok",)
            assert database.execute("PRAGMA user_version").fetchone() == (expected["schema"],)
            if role == "capture":
                assert database.execute("SELECT COUNT(*) FROM rounds").fetchone() == (54918,)

    from scripts.audit_v4_1_mcp_memory import resource_controls
    from n_crash.model_provenance import state_digest

    folder = run / "all-tools"
    folder.mkdir()
    approved = json_file(prior_run / "all-tools-verified/approved-tools.json")
    snapshot = folder / "approved-tools.json"
    snapshot.write_text(json.dumps(approved, ensure_ascii=False), encoding="utf-8")
    calls = [{"name": entry["payload"]["request"]["tool"],
              "arguments": {"input_sha256": entry["sha256"], "arguments": entry["payload"]["request"]["arguments"]}}
             for entry in approved]
    commands = [("initialize", {"protocolVersion": "2024-11-05"}), ("tools/list", {}),
                *(("tools/call", item) for item in calls)]
    startup = [{"id": index, "jsonrpc": "2.0", "method": method, "params": params}
               for index, (method, params) in enumerate(commands, 1)]
    child = subprocess.run([str(candidate), "--research-mcp", str(snapshot), state_digest(approved)],
                           input="\n".join(map(json.dumps, startup)) + "\n", capture_output=True, text=True,
                           encoding="utf-8", timeout=30, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    responses = [json.loads(line)["result"] for line in child.stdout.splitlines()]
    names = [item["name"] for item in calls]
    assert [entry["name"] for entry in responses[1]["tools"]] == names and len(names) == 9
    assert [result["structuredContent"] for result in responses[2:]] == approved
    journal = [json.loads(line) for line in snapshot.with_suffix(".calls").read_text(encoding="utf-8").splitlines()]
    assert journal == json_file(prior_run / "all-tools-verified/all-tools-verified.json")["journal"]
    job_controls = resource_controls(run / "windows-job-controls")
    assert job_controls["over_budget_allocation_refused"]
    return {"candidate_sha256": package["executable_sha256"], "previous_candidate_sha256": previous["executable_sha256"],
            "runtime_files_matching": len(runtime_hashes),
            "runtime_manifest_sha256": sha256(json.dumps(runtime_hashes, sort_keys=True).encode()).hexdigest(),
            "previous_shortcut_and_rollback_verified": True, "companion_sha256": companion_sha,
            "immutable_backups": preserved["read_only_database_backups"], "original_failed_archive_sha256": digest(failed),
            "original_failed_archive_identity": identifier, "original_failed_archive_reports": 0,
            "verified_tools": names, "local_broker_journal": journal, "windows_process_controls": job_controls,
            "external_requests": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    result = verify(args.run.resolve())
    (args.run / "preservation.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: result[key] for key in ("candidate_sha256", "runtime_files_matching", "verified_tools")}))
