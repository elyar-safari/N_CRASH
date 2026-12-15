"""Exercise archived science labels from the exact package without contacting a provider."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from threading import Event

from scripts.accept_v4_2_historical_aggregate import RESEARCH
from scripts.audit_v4_1_point_hmm_exact import FrozenProject
from scripts.audit_v4_2_historical_collection import PREVIOUS
from scripts.build_v4_1_release_acceptance_audit import digest, json_file


def check(research, output):
    from n_crash import ai_research
    from n_crash.research_providers import REPLY_FIELDS, Response

    source = PREVIOUS / RESEARCH
    input_sha = digest(source)
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as a, closing(
            sqlite3.connect(research)) as b:
        a.backup(b)
    experiment = json_file(PREVIOUS / "historical-archive-provenance.json")["experiment"]
    results = {}
    for label, history, expression in (("historical_explanation", experiment, ""),
                                       ("unsupported_historical_expression", experiment, "2*x+3"),
                                       ("registered_synthetic_exact_expression", "", "2*x+3")):
        store = output / f"{label}.sqlite3"
        task = ai_research.Task(label, "codex", "linear", historical_experiment=history, max_calls=1)
        session = ai_research.create(store, task, research_path=research)
        initial = ai_research.read(store, session)
        approval = ai_research.approval_fingerprint(task, initial["evidence"])
        configured = [0]

        class FixtureProvider:
            def submit(self, prompt, timeout, cancel):
                configured[0] += 1
                report = dict.fromkeys(REPLY_FIELDS, "Local fixture for research status boundary.")
                report["expression"] = expression
                return Response(report, {}, 0., execution="local research status fixture")

        ai_research.start(store, session, approval, Event(), output, research_path=research,
                          provider_factory=lambda *args, **kwargs: FixtureProvider())
        saved = ai_research.read(store, session)
        independently_reopened = ai_research.verify_archive(store, session, research_path=research)
        claim, = saved["reports"]
        expected = "unverified" if history and not expression else "rejected" if history else "verified"
        assert configured == [1] and claim["verification"]["status"] == expected
        assert independently_reopened["status"] == "independently_reconstructed"
        assert (saved["scientific_status"] == "unverified") == bool(history)
        results[label] = {"archive_integrity": independently_reopened["status"],
                          "claim_classification": claim["verification"], "scientific_status": saved["scientific_status"]}
    assert digest(source) == input_sha
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    opts = parser.parse_args()
    package = json_file(opts.run / "package-verification.json")
    executable = Path(package["executable"])
    assert digest(executable) == package["executable_sha256"]
    loader = FrozenProject(executable)
    store = opts.run / "ai-boundary-fixtures"
    store.mkdir()
    sys.meta_path.insert(0, loader)
    try:
        results = check(store / "development.sqlite3", store)
    finally:
        sys.meta_path.remove(loader)
    receipt = {"package_sha256": package["executable_sha256"], "external_provider_attempts": 0, "controls": results}
    (opts.run / "ai-verification-boundaries.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print(json.dumps({key: val["claim_classification"]["status"] for key, val in results.items()}))


if __name__ == "__main__":
    main()
