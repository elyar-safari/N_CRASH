"""Verify the packaged Codex configuration hotfix on the original plan copy."""

import argparse
from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from unittest.mock import patch

from scripts.audit_v4_1_point_hmm_exact import FrozenProject
from scripts.build_v4_1_companion_audit import write_archive
from scripts.build_v4_1_release_acceptance_audit import digest, json_file, read_sealed_zip, test_ids
from scripts.build_v4_2_adaptive_research_audit import BACKUP
from scripts.build_v4_3_data_integrity_audit import encode


INITIAL = Path("build/v4-3-codex-gui-fix-20261208")
FINAL_OPERATIONAL = Path("N_CRASH_V4_3_FINAL_OPERATIONAL_AUDIT.zip")
FINAL_OPERATIONAL_SHA = "f28a93be74dd233b08fef5ae4b7100bc91ecbb0e2595816d5f84da58a9ff5152"
AUTOMATED = Path("N_CRASH_V4_3_AUTOMATED_RESEARCH_AUDIT.zip")
AUTOMATED_SHA = "ac5eeb59e8ac6493967f047eaf01a294d36797be75e886faef4aebd67d7b74c6"
REVISION = "502e4707ed30487de32c8615bb0fa21ae537351c"
PLAN = "d478d052c94644db843834dc1abe9a0b"
PLAN_SHA = "86ca1c6442163f24983ad2d6eae2153c98294bf16d1133c351f74e1dc7f80efa"
PREVIEW = "EXACT_CODEX_GUI_APPROVAL_PREVIEW.json"
PROMPT = "EXACT_CODEX_GUI_OUTBOUND_PROMPT.json"
TOOL = {"tool": "statistical_assumptions", "arguments": {}}
LAUNCH = r"""$nCrashProject = Join-Path $env:USERPROFILE 'Desktop\N_crash'
$env:N_CRASH_DATA_DIR = Join-Path $nCrashProject 'data'
& (Join-Path $nCrashProject 'dist-research-v4-3-codex-gui-fix-verified-20261208\N_CRASH_RESEARCH_STUDIO_V4_3_CODEX_GUI_FIX\N_CRASH_RESEARCH_STUDIO_V4_3_CODEX_GUI_FIX.exe')
"""


@contextmanager
def exact_runtime(run):
    package = json_file(run / "package-verification.json")
    exe = Path(package["executable"]).resolve()
    assert digest(exe) == package["executable_sha256"]
    assert json_file(exe.parent / "_internal/build-identity.json")["revision"] == REVISION
    assert not any(key == "n_crash" or key.startswith("n_crash.") for key in sys.modules)
    loader = FrozenProject(exe)
    sys.meta_path.insert(0, loader)
    try:
        with patch.multiple(sys, create=True, frozen=True, executable=str(exe), _MEIPASS=str(loader.directory)):
            yield package
    finally:
        sys.meta_path.remove(loader)


def archive_state(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert not db.execute("PRAGMA foreign_key_check").fetchone()
        assert db.execute("SELECT count(*) FROM attempts").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM reports").fetchone() == (0,)
        return [dict(id=id_, state=state) for id_, state in db.execute("SELECT id,state FROM sessions ORDER BY created,id")]


def record_preview(run, package):
    from n_crash import ai_research, research_plans
    from n_crash.research_providers import REPLY_SCHEMA

    original = Path("data/databases/capture.research-v4.sqlite3")
    snapshot = json_file(INITIAL / "existing-plan.json")
    assert digest(original) == snapshot["source_sha256"]
    assert research_plans.summary(original, PLAN) == snapshot["plan"]
    root = run / "user-plan-desktop"
    plan = research_plans.summary(root / "databases/capture.research-v4.sqlite3", PLAN)
    assert plan == snapshot["plan"] and plan["sha256"] == PLAN_SHA and plan["state"] == "finished"
    store = root / "research-v4/ai-research.sqlite3"
    session, = archive_state(store)
    prior, = archive_state(INITIAL / "baseline-desktop/research-v4/ai-research.sqlite3")
    assert session["state"] == prior["state"] == "awaiting_approval"
    value = ai_research.read(store, session["id"])
    task = ai_research.Task(**value["task"])
    task.validate()
    assert task.schedule == ("codex",) and task.iterations == task.max_calls == 1
    assert task.timeout_seconds == 120 and task.require_tool_call and task.interactive_tools
    assert list(task.tool_requests) == [TOOL] and task.research_plan == PLAN
    assert value["revision"] == REVISION
    assert ai_research.outbound_evidence(task, root / "databases/capture.research-v4.sqlite3") == value["evidence"]
    summary = value["evidence"]["historical_summary"]
    assert summary["plan_id"] == PLAN and summary["plan_sha256"] == PLAN_SHA
    assert not {"fixture", "approved_source_review"} & value["evidence"].keys()
    tools = value["evidence"]["tool_results"]
    assert len(tools) == 1 and tools[0]["payload"]["request"] == TOOL
    prompt = ai_research.research_prompt(task, session["id"], "codex", 1, value["evidence"], None)
    assert json.loads(prompt)["evidence"] == value["evidence"]
    memory = json_file(root / "research-v4/ai-provider-resources.json")
    assert 3072 in memory.values()
    preview = {"package_sha256": package["executable_sha256"], "revision": REVISION, "session": session["id"],
               "application_approval_sha256": ai_research.approval_fingerprint(task, value["evidence"]),
               "memory_mib": 3072, "task": value["task"], "outbound_prompt": prompt, "response_schema": REPLY_SCHEMA}
    (run / PREVIEW).write_bytes(encode(preview))
    (run / PROMPT).write_bytes(prompt.encode())
    native = {"plan": PLAN, "plan_sha256": PLAN_SHA, "source_database_sha256": snapshot["source_sha256"],
              "baseline_package_preview_before_conflict": prior["id"],
              "original_and_disposable_plan_match": True, "package_sha256": package["executable_sha256"],
              "gui_session": session["id"], "archive_state": session["state"], "external_attempts": 0,
              "approval_preview_sha256": digest(run / PREVIEW), "outbound_prompt_sha256": digest(run / PROMPT)}
    (run / "USER_PLAN_NATIVE_VERIFICATION.json").write_bytes(encode(native))
    return native


def preservation(run, operational):
    before = json.loads(operational["EXECUTABLE_VERIFICATION.json"])
    module_report = json_file(run / "package-verification.json")
    previous = Path(before["candidate"]["file"])
    current = Path(module_report["executable"])
    assert current != previous and digest(current) == module_report["executable_sha256"]
    for row in (before["candidate"], *before["preserved_executables"].values()):
        assert digest(Path(row["file"])) == row["sha256"]
    for name, expected in before["preserved_backup_hashes"].items():
        assert digest(BACKUP / name) == expected
    assert module_report["external_extension"] == before["external_extension_sha256"]
    assert digest(Path("requirements-studio-lock.txt")) == before["dependency_lock_sha256"]
    old, new = (path.parent / "_internal" for path in (previous, current))
    layout = {f.relative_to(old) for f in old.rglob("*") if f.is_file()}
    assert layout == {f.relative_to(new) for f in new.rglob("*") if f.is_file()}
    runtime = layout - {Path("build-identity.json")}
    assert len(runtime) == 6322 and all(digest(old / path) == digest(new / path) for path in runtime)
    identity = json_file(new / "build-identity.json")
    assert identity["revision"] == REVISION
    signature = json_file(run / "authenticode.json")
    assert Path(signature["executable"]) == current
    assert signature["sha256"] == module_report["executable_sha256"] and signature["status"] == "NotSigned"
    modules = module_report["modules"]
    assert sum(item["status"] == "match" for item in modules.values()) == 211
    assert not module_report["bundle_only_modules"] and not any(item["status"] == "different" for item in modules.values())
    patch_files = subprocess.check_output(["git", "diff", "--name-only", "37a3372", REVISION, "--", "n_crash/"]).decode().splitlines()
    assert patch_files == ["n_crash/ai_research.py", "n_crash/studio/v4_ai_research.py", "n_crash/studio/v4_regime_acceptance.py"]
    return {"candidate": {"path": str(current), "sha256": module_report["executable_sha256"], "source_revision": REVISION,
                          "build_sha256": identity["build_sha256"], "authenticode_status": signature["status"]},
            "accepted_and_rollback_packages": [before["candidate"], *before["preserved_executables"].values()],
            "project_modules_matching": 211, "preserved_runtime_files": len(runtime),
            "preserved_backup_hashes": before["preserved_backup_hashes"], "external_extension": module_report["external_extension"],
            "dependency_lock_sha256": before["dependency_lock_sha256"], "changed_runtime_sources": patch_files}


def seal(run):
    baseline = read_sealed_zip(AUTOMATED, AUTOMATED_SHA, 41)
    operational = read_sealed_zip(FINAL_OPERATIONAL, FINAL_OPERATIONAL_SHA, 23)
    package = preservation(run, operational)
    user_plan = json_file(run / "USER_PLAN_NATIVE_VERIFICATION.json")
    manual = json_file(run / "USER_PLAN_GUI_OBSERVATIONS.json")
    assert user_plan["package_sha256"] == package["candidate"]["sha256"]
    assert manual["same_plan"] == PLAN and manual["provider_attempts"] == user_plan["external_attempts"] == 0
    assert manual["preview_generated"] and not manual["start_clicked"]
    assert manual["disabled_before_approval"] and manual["enabled_at_approval"] and manual["disabled_when_revoked"]
    assert user_plan["approval_preview_sha256"] == digest(run / PREVIEW)
    source = json_file(run / "source-native/native-regime-acceptance.json")
    native = json_file(run / "packaged-native/native-regime-acceptance.json")
    assert native["checks"] == source["checks"] and len(native["checks"]) == 58 and native["provider_attempts"] == 0
    assert all((run / filename).read_text().strip() == "0" for filename in ("full-exit.txt", "source-native-exit.txt", "packaged-native-exit.txt"))
    py = (run / "full.xml").read_bytes()
    current_tests, accepted_tests = test_ids(py), test_ids(baseline["PYTHON_JUNIT.xml"])
    assert len(accepted_tests) == 850 and len(current_tests) == 858 and accepted_tests < current_tests
    javascript = (run / "javascript.log").read_bytes()
    assert b"pass 4" in javascript and b"fail 0" in javascript
    root_cause = """# Root cause and fix

The accepted desktop reproduced the reported validation error on a copy
of the user's saved plan with the 3,072 MiB limit. Its fresh defaults could
prepare a preview. The statistical-assumptions checklist row was checked
below the visible portion of the list. The separate formula dropdown
displayed Fourier analysis, Haar wavelet analysis and Rolling median.
It supplied the argument for the optional Formula Registry metadata tool.
Checking that option added a second serialized request to the plan review.
Removing the required tool could also leave an invalid selection.

The existing hypothesis validation required an exact list containing
statistical_assumptions with empty arguments. The accepted error grouped
this failure with mode and budget failures.

The fix applies the completed-plan scope on entry and same-plan reopen,
shows the required MCP name and empty arguments, and hides incompatible
context selectors. Mode, iterations and calls are fixed by the plan.
Validation keeps the same method restrictions and identifies the setting
that failed. The approval checkbox sits by Prepare and Start. Local
archive refresh runs in the workspace queue so reopening the plan leaves
the preview preparation queue available.
"""
    acceptance = f"""# Native desktop acceptance

The corrected executable opened the original saved plan on a disposable
SQLite copy. The plan ID and all study and receipt digests matched the
source. The desktop showed Codex only, one iteration, one call, the
3,072 MiB limit and the required interactive statistical-assumptions
tool with empty arguments. Prepare produced the archived exact preview.

Start was disabled with approval cleared, became enabled when approval
was checked, and returned to disabled when approval was revoked. The
desktop retained the awaiting-approval archive with zero provider
attempts. The outbound historical evidence consists of bounded aggregate
results with their scientific limitations.

The portable fixture passed {len(native['checks'])} native checks. The
regression suite passed 858 Python tests including the 850 previous
identities, plus all four JavaScript tests. Eight focused cases check
specific invalid plan settings.
"""
    files = {"ROOT_CAUSE_AND_FIX.md": root_cause.encode(), "GUI_ACCEPTANCE.md": acceptance.encode(),
             "EXECUTABLE_VERIFICATION.json": encode(package), "LAUNCH.ps1": LAUNCH.encode(),
             "V4_3_PROGRESS.md": Path("V4_3_PROGRESS.md").read_bytes(), "PYTHON_JUNIT.xml": py, "JAVASCRIPT_TESTS.log": javascript,
             "REGRESSION_IDENTITIES.json": encode({"baseline": len(accepted_tests), "current": len(current_tests),
                                                   "added": sorted(current_tests - accepted_tests)}),
             "CODE_CHANGES.patch": subprocess.check_output(["git", "diff", "37a3372", REVISION, "--", "n_crash", "tests"])}
    for name in (PREVIEW, PROMPT, "USER_PLAN_NATIVE_VERIFICATION.json", "USER_PLAN_GUI_OBSERVATIONS.json"):
        files[name] = (run / name).read_bytes()
    files["native/source-regression.json"] = encode(source)
    files["native/packaged-regression.json"] = encode(native)
    files["native/baseline-reproduced.jpg"] = (INITIAL / "baseline-reproduced.jpg").read_bytes()
    screenshots = ["required-scope.jpg", "preview-pending.jpg", "preview-inspected.jpg",
                   "approval-enables-start.jpg", "approval-revoked.jpg"]
    assert manual["screenshots"] == screenshots
    for name in screenshots:
        files["native/" + name] = (run / name).read_bytes()
        assert files["native/" + name].startswith(b"\xff\xd8\xff")
    for marker in (b'"access_token":', b'"refresh_token":', b'sk-proj-', b'-----begin private key-----'):
        assert not any(marker in content.lower() for content in files.values())
    return write_archive(Path("N_CRASH_V4_3_CODEX_GUI_FIX_AUDIT.zip"), files)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args()
    if args.preview:
        with exact_runtime(args.run) as identity:
            print(json.dumps(record_preview(args.run, identity)))
    else:
        checksum, count = seal(args.run)
        print(json.dumps({"sha256": checksum, "payload_files": count}))
