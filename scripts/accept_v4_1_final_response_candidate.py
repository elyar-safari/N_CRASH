"""Gate a new one-shot preview on successful local final-response acceptance."""

import argparse
from pathlib import Path
import sys
from unittest.mock import patch

from scripts.accept_v4_1_codex_event_candidate import execute_session, preview_session, verified_package
from scripts.audit_v4_1_point_hmm_exact import FrozenProject
from scripts.build_v4_1_release_acceptance_audit import digest, json_file, test_ids


BASELINE = Path("build/v4-1-codex-event-decoder-verified-20261207")


def gate(run):
    package, benchmark, continuity = verified_package(run, loopback_dir="official-loopback-plain")
    before = test_ids((BASELINE / "full.xml").read_bytes())
    after = test_ids((run / "full.xml").read_bytes())
    assert len(before) == 801 and before <= after
    loopback = json_file(run / "official-loopback-plain/local-official-cli.json")
    entry, = loopback["reports"]
    diagnostics = entry["cli_evidence"]
    assert diagnostics["final_channel"] == "codex_last_message_file_and_event"
    assert diagnostics["selected_response"]["index"] > diagnostics["last_corroborated_tool_event"]
    assert diagnostics["stage"] == "validated" and entry["provider_memory"]["peak_bytes"] > 0
    assert entry["report"]["expression"] == "2*x + 3"
    restart = json_file(run / "desktop-restart/receipt.json")
    assert restart["executable_sha256"] == package["executable_sha256"]
    assert restart["independently_reconstructed"] and restart["database_unchanged"]
    assert restart["first_pid"] != restart["second_pid"] and restart["first_process_exited"]
    transaction = json_file(run / "archive-transaction-control.json")
    assert transaction["staged_report_rolled_back"] and transaction["executable_sha256"] == package["executable_sha256"]
    mobile = json_file(run / "mobile-package-interoperability.json")
    assert mobile["paired_read_verified"] and mobile["executable_sha256"] == package["executable_sha256"]
    return package, benchmark, continuity


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("previous", type=Path)
    parser.add_argument("--approval")
    args = parser.parse_args()
    run, previous = args.run.resolve(), args.previous.resolve()
    package, _, _ = gate(run)
    known = json_file(previous / "external-acceptance.json")["providers"]["codex"]
    executable = Path(package["executable"])
    assert digest(executable) == package["executable_sha256"]
    frozen = FrozenProject(executable)
    sys.meta_path.insert(0, frozen)
    try:
        with patch.multiple(sys, create=True, frozen=True, executable=str(executable), _MEIPASS=str(frozen.directory)):
            if args.approval:
                execute_session(run / "candidate-codex-acceptance", package, previous, known, args.approval)
            else:
                preview_session(run / "candidate-codex-acceptance", package, known)
    finally:
        sys.meta_path.remove(frozen)


if __name__ == "__main__":
    main()
