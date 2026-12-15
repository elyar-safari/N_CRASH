"""Verify coordinator boundaries with the exact packaged code and disposable archives."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from threading import Event
from unittest.mock import patch

from scripts.audit_v4_1_point_hmm_exact import FrozenProject
from scripts.audit_v4_3_data_integrity import BASE as HISTORICAL, RESEARCH, broker, save
from scripts.build_v4_1_release_acceptance_audit import digest, json_file


SYNTHETIC = Path("build/v4-1-final-response-verified-20261208/candidate-codex-acceptance")
QUALITY = Path("build/v4-3-scientific-evidence-20261208/quality-review")


def copy_sqlite(source, target):
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)


def reopen_prior(run):
    from n_crash import ai_research

    references = (
        ("synthetic", SYNTHETIC / "provider-acceptance.sqlite3", SYNTHETIC / "authenticated-codex-result.json", "reopened_verification", None),
        ("historical", HISTORICAL / "historical-codex-acceptance.sqlite3", HISTORICAL / "authenticated-historical-result.json",
         "verification", RESEARCH),
        ("quality", QUALITY / "historical-quality-review.sqlite3", QUALITY / "authenticated-quality-result.json",
         "verification", QUALITY / "frozen-development.sqlite3"),
    )
    results = {}
    for label, original, original_receipt, reference_key, history in references:
        hashes = {path: digest(path) for path in (original, history) if path is not None}
        copied = run / f"{label}-previous.sqlite3"
        copy_sqlite(original, copied)
        previous = json_file(original_receipt)
        session = previous["archive"]["id"]
        archive = ai_research.read(copied, session)
        verify = ai_research.verify_archive(copied, session, research_path=history)
        assert archive == previous["archive"] and verify == previous[reference_key]
        assert verify["status"] == "independently_reconstructed" and len(archive["reports"]) == 1
        assert (archive["scientific_status"] == "unverified") == (label != "synthetic")
        assert all(digest(path) == sha for path, sha in hashes.items())
        results[label] = {"session": session, "archived_report_unchanged": True,
                          "scientific_status": archive["scientific_status"], "reported_usage": archive["reports"][0].get("usage"),
                          "archive_verification": verify}
    return results


def controls(run, executable):
    from n_crash import ai_research, experiments, research_coordinator as registry, v4_verification
    from n_crash.datasets import create_dataset
    from n_crash.research_providers import REPLY_FIELDS, Response
    from n_crash.studio.v4_regime_acceptance import WINDOWS, seed

    fields = {"question": "Does the retained median increase?", "assumptions": "Matched-block exchangeability",
              "relationship": "The later median log multiplier is higher", "supporting_evidence": "Disposable synthetic controls",
              "alternatives": "Collection effects or sampling variation", "limitations": "This test applies to the registered windows."}
    output = {}
    for label, control, wanted in (("planted", "shift", "conditional_support"), ("null", "iid", "insufficient_evidence"),
                                   ("disconnected", "sessions", "unavailable")):
        folder = run / label
        folder.mkdir()
        capture, research, register = (folder / file for file in ("capture.sqlite3", "development.sqlite3", "hypotheses.sqlite3"))
        seed(capture, control)
        capture_sha = digest(capture)
        manifest = create_dataset(capture, research)
        dataset = manifest["id"]
        config = experiments.Configuration(seed=42, size=8, draws=99, threshold=3., regime_windows=WINDOWS)
        design = registry.design_preview(research, dataset, config)
        experiment = experiments.create(research, "Registered local comparison", registry.REGIME, dataset=dataset, config=config)
        version = registry.register(register, research, dataset, fields, experiment=experiment, direction="higher")
        experiments.request(research, experiment, "queued")
        assert experiments.run_one(research) == experiment and v4_verification.verify(research, experiment)["passed"]
        outcome = registry.assess(register, research, version["id"], version["version"])
        assert outcome["status"] == wanted and digest(capture) == capture_sha
        archived, = registry.revisions(register, dataset)
        assert archived["assessment"] == outcome
        output[label] = {"preflight": design, "version": archived, "capture_unchanged": True}
    store = folder / "ai.sqlite3"
    task = ai_research.Task("Retrospective hypothesis fixture", "codex", "linear", max_calls=1, quality_dataset=dataset,
                            tool_requests=({"tool": "statistical_assumptions", "arguments": {}},), interactive_tools=True,
                            require_tool_call=True, propose_hypotheses=True)
    session = ai_research.create(store, task, research_path=research)
    prepared = ai_research.read(store, session)
    evidence = prepared["evidence"]
    fingerprint = ai_research.approval_fingerprint(task, evidence)
    calls = []

    class Offline:
        def submit(self, prompt, timeout, cancel):
            parsed = json.loads(prompt)
            assert parsed["evidence"] == evidence and "independently testable hypotheses" in parsed["instruction"]
            assert "fixture" not in evidence and "approved_source_review" not in evidence
            calls.append(broker(executable, run, evidence["tool_results"]))
            values = dict.fromkeys(REPLY_FIELDS, "Local hypothesis proposal fixture")
            return Response(dict(values, expression=""), {}, 0., execution="offline fixture and packaged MCP", tool_calls=(calls[-1],))

    def start(approval):
        return ai_research.start(store, session, approval, Event(), run, research_path=research, provider_factory=lambda *a, **k: Offline())

    for key in ("unapproved", fingerprint):
        try:
            start(key)
        except ValueError as error:
            assert "Approve the exact" in str(error) and not calls
        else:
            assert key == fingerprint and len(calls) == 1
    try:
        start(fingerprint)
    except ValueError as error:
        assert "Approve the exact" in str(error) and len(calls) == 1
    else:
        raise AssertionError("An already used preview was accepted again.")
    linked = registry.register(register, research, dataset, fields, ai_archive=store, ai_session=session)
    assert linked["ai_source"]["scientific_scope"] == "unverified suggestion"
    assert ai_research.read(store, session)["scientific_status"] == "unverified"
    integrity = ai_research.verify_archive(store, session, research_path=research)
    assert integrity["status"] == "independently_reconstructed"
    return {"controls": output, "offline_coordinator_review": {"tool_receipt": calls[0], "archive": integrity,
            "registry_version": linked, "external_attempts": 0, "local_attempts": 1, "approval_reuse_rejected": True}}


def main(run):
    package = json_file(run / "package-verification.json")
    executable = Path(package["executable"]).resolve()
    assert digest(executable) == package["executable_sha256"]
    output = run / "exact-controls"
    output.mkdir()
    loader = FrozenProject(executable)
    sys.meta_path.insert(0, loader)
    try:
        with patch.multiple(sys, create=True, frozen=True, executable=str(executable), _MEIPASS=str(loader.directory)):
            archives = reopen_prior(output)
            results = controls(output, executable)
        assert "n_crash.research_coordinator" in loader.loaded
    finally:
        sys.meta_path.remove(loader)
    save(run / "exact-coordinator-evidence.json", {"package_sha256": package["executable_sha256"], "prior_archives": archives, **results})
    print(json.dumps({"prior_archives_reopened": len(archives), "controls": {key: row["version"]["assessment"]["status"]
                                                                            for key, row in results["controls"].items()}}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    main(parser.parse_args().run)
