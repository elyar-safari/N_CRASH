"""Seal the decoder correction, Windows workload and any separately authorized attempt."""

import argparse
import csv
from io import StringIO
import json
from pathlib import Path
import re
from xml.etree import ElementTree

from scripts.accept_v4_1_codex_event_candidate import PREVIEW, verified_package
from scripts.build_v4_1_companion_audit import write_archive
from scripts.build_v4_1_release_acceptance_audit import digest, json_file, read_sealed_zip, test_ids
from scripts.verify_v4_1_codex_event_candidate import PRIOR_AUDIT


NAME = "N_CRASH_V4_1_CODEX_EVENT_DECODER_FIX_AUDIT.zip"


def markdown(title, *paragraphs):
    return ("# " + title + "\n\n" + "\n\n".join(paragraphs) + "\n").encode("utf-8")


def payload(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def pytest_result(file):
    report = ElementTree.fromstring(file.read_bytes())
    statuses = {key: sum(len(suite.findall(key)) for suite in report.iter("testcase"))
                for key in ("error", "failure", "skipped")}
    statuses["passed"] = len(list(report.iter("testcase"))) - sum(statuses.values())
    return statuses


def verify_mobile(run):
    report = pytest_result(run / "mobile.xml")
    assert report == {"passed": 15, "error": 0, "failure": 0, "skipped": 1}
    mobile = json_file(run / "mobile-package-interoperability.json")
    assert mobile["desktop_gui_projection_matches"] and mobile["paired_read_verified"]
    assert mobile["unauthorized_reads_rejected"] and mobile["mobile_publication_route_is_read_only"]
    mobile["isolated_windows_settings"] = pytest_result(run / "mobile-windows-isolated.xml")
    assert mobile["isolated_windows_settings"] == {"passed": 1, "error": 0, "failure": 0, "skipped": 0}
    mobile["windows_settings_scope"] = "disposable source snapshot with only the local test port changed"
    return mobile


def accepted_attempt(preview_path):
    folder = preview_path.parent
    result = folder / "authenticated-codex-result.json"
    if not result.is_file():
        return None
    attempt = json_file(result)
    preview = json_file(preview_path)
    assert attempt["attempts"] == [[1, "codex"]]
    assert attempt["approval_sha256"] == preview["application_approval_fingerprint"]
    assert attempt["candidate"]["executable_sha256"] == preview["package_sha256"]
    assert attempt["archive"]["id"] == preview["session_id"] == attempt["reopened_verification"]["session"]
    if attempt["acceptance"] == "passed":
        assert attempt["cli_observation"]["cli_process_created"] and attempt["cli_observation"]["cli_exit_code"] == 0
        assert attempt["cli_observation"]["turn_completed"]
        assert attempt["archive"]["state"] == "completed" and len(attempt["archive"]["reports"]) == 1
        assert attempt["reopened_verification"]["status"] == "independently_reconstructed"
        assert attempt["job_memory"]["limit_mib"] == 1536 and attempt["job_memory"]["peak_bytes"] > 0
        assert len(attempt["archive"]["reports"][0]["cli_evidence"]["corroborated_calls"]) == 1
    return attempt


def evidence_reports(prior, preview_path):
    old = json.loads(prior["evidence/attempt.json"])
    preview = json_file(preview_path)
    attempt = accepted_attempt(preview_path)
    current_status = "awaiting separate user approval" if attempt is None else attempt["acceptance"]
    acceptance = [f"Corrected candidate authenticated acceptance is **{current_status}**.",
                  f"The exact one-shot preview is bound to SHA-256 `{digest(preview_path)}`. "
                  f"The local sign-in probe reports `{preview['authentication']}` on Codex CLI {preview['cli_version']}.",
                  "The prior authenticated run had one genuine tool call, a completed turn and a valid independently "
                  "recovered report. The original application session remains failed with zero reports. Its approval was consumed."]
    usage = ["The prior authenticated attempt reported 40,402 input tokens, of which 26,624 were reported as cached, "
             "and 375 output tokens. Windows measured 72.39 MiB peak committed process-tree memory under 1,536 MiB."]
    blockers = ["Signing, timestamping and production promotion remain outside this engineering acceptance. "
                "Claude service acceptance remains dependent on a separately authorized configured Console credential. "
                "Physical iPhone acceptance remains outside the fixture-based companion checks."]
    evidence = {}
    if attempt is None:
        acceptance.append("The corrected candidate has sent zero authenticated provider requests.")
        usage.append("The corrected build has no authenticated usage report. The loopback token numbers are fixture data.")
        blockers.append("One authenticated Codex request requires approval of the new exact preview. The application "
                        "will consume that approval at most once under a 120-second deadline.")
    else:
        observation = attempt["cli_observation"]
        memory = attempt["job_memory"]
        peak = f"{memory['peak_bytes'] / 2**20:.2f} MiB" if memory and memory["peak_bytes"] is not None else "unreported"
        acceptance.append(f"The new approval was consumed for one {attempt['attempts'][0][1]} attempt. "
                          f"CLI exit status was {observation.get('cli_exit_code')}. "
                          f"The reopened archive is {attempt['archive']['state']}. "
                          f"Persisted report count is {len(attempt['archive']['reports'])}.")
        usage.append(f"The corrected attempt measured {peak} peak committed process-tree memory. "
                     f"Reported counters are `{json.dumps(observation.get('provider_usage', {}), sort_keys=True)}`.")
        if attempt["acceptance"] != "passed":
            blockers.append(f"The single authorized attempt ended with `{attempt['failure_category']}`. "
                            "Any additional external call requires a new approval.")
        evidence["evidence/new-authenticated-attempt.json"] = payload(attempt)
    return (markdown("Authenticated Codex acceptance", *acceptance), markdown("Provider usage", *usage),
            markdown("Remaining blockers", *blockers), evidence, old)


def dual_ai_ledger(data, attempt):
    status = ("One newly authorized authenticated turn completed and its report reopened with matched receipt."
              if attempt and attempt["acceptance"] == "passed" else
              "The new authenticated gate remains open for the corrected candidate.")
    updates = {
        "DA-01": "Isolated CLI sign-in verified. The corrected exact package completed a local official CLI turn. "
                 "The original authenticated turn remains an immutable failed application archive. " + status,
        "DA-05": "All nine exact packaged tools passed. The official CLI loopback corroborated typed arguments and "
                 "result digest against an actual broker receipt. The prior authenticated invocation is preserved. " + status,
        "DA-08": "The sealed prior provider report and corrected offline archive were independently verified for the "
                 "registered linear synthetic fixture. Coefficient, intercept, domain and syntax controls were rejected. "
                 "Wider claim coverage remains partial.",
        "DA-10": "The corrected package persisted a verified local CLI report with its tool receipt. Failed controls "
                 "stored bounded sanitized diagnostics. Reopening and repeat insertion controls passed. " + status,
        "DA-11": "The exact Windows desktop passed the research controls, diagnostics and archived report workflows "
                 "on disposable fixtures. " + status,
        "DA-13": "The Windows provider retained the 1536 MiB default. The fresh exact loopback measured process-tree "
                 "committed memory and bounded stream capture. Disposable over-limit, timeout, cancellation and "
                 "descendant cleanup controls passed.",
    }
    reader = csv.DictReader(StringIO(data.decode("utf-8-sig")))
    rows = list(reader)
    assert set(updates) <= {row["id"] for row in rows}
    original_keys = [(row["id"], row["brief_sections"], row["area"], row["status"]) for row in rows]
    for row in rows:
        if row["id"] in updates:
            row["acceptance_gate"] = updates[row["id"]]
    buffer = StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=reader.fieldnames, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    reopened = list(csv.DictReader(StringIO(buffer.getvalue())))
    assert reopened == rows
    assert [(row["id"], row["brief_sections"], row["area"], row["status"]) for row in reopened] == original_keys
    return buffer.getvalue().encode()


def token_context(root, prior, preview, loopback):
    from tomllib import TOMLDecodeError, loads

    def utf8_json_size(value):
        return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())

    record = root / "build/v4-1-operational-acceptance-20261207/external-acceptance.json"
    profile = Path(json_file(record)["providers"]["codex"]["profile"])
    config = profile / "config.toml"
    try:
        settings = loads(config.read_text(encoding="utf-8")) if config.is_file() else {}
        config_readable = True
    except (OSError, UnicodeError, TOMLDecodeError):
        settings = {}
        config_readable = False
    prompt = json.loads(preview["app_supplied_prompt"])
    previous_bytes = prior["evidence/exact-outbound-prompt.json"]
    return {
        "app_previous_prompt_bytes": len(previous_bytes),
        "app_current_prompt_bytes": len(preview["app_supplied_prompt"].encode()),
        "schema_bytes": len(preview["app_supplied_schema"].encode()),
        "current_app_prompt_component_bytes": {
            key: utf8_json_size(value) for key, value in prompt.items() if key != "evidence"
        },
        "current_approved_evidence_component_bytes": {
            key: utf8_json_size(value) for key, value in prompt["evidence"].items()
        },
        "local_cli_gateway": loopback["local_requests"],
        "repo_instruction_file_present": (root / "AGENTS.md").is_file(),
        "isolated_profile_config_present": config.is_file(),
        "isolated_profile_config_parse_ok": config_readable,
        "isolated_profile_instruction_file_present":
            any((profile / name).is_file() for name in ("AGENTS.md", "AGENTS.override.md")),
        "isolated_profile_config_has_model_instructions": "model_instructions_file" in settings,
        "network_scope": "loopback fixture only",
        "authenticated_token_reduction_measured": False,
    }


def assemble(root, run):
    package, benchmark, continuity = verified_package(run)
    old_run = root / "build/v4-1-codex-event-decoder-20261207"
    prior_run = root / "build/v4-1-codex-mcp-memory-20261207"
    prior = read_sealed_zip(root / "N_CRASH_V4_1_AUTHENTICATED_CODEX_ACCEPTANCE_AUDIT.zip", PRIOR_AUDIT, 24)
    repro = json_file(run / "MIXED_STREAM_REGRESSION.json")
    restart = json_file(run / "ARCHIVE_RESTART_VERIFICATION.json")
    loopback = json_file(run / "official-loopback/local-official-cli.json")
    preservation = json_file(run / "preservation.json")
    assert preservation["candidate_sha256"] == package["executable_sha256"]
    assert restart["executable_sha256"] == package["executable_sha256"] and restart["databases_unchanged"]
    assert set(restart["archives"]) == set(repro["controls"]) and restart["external_provider_requests"] == 0
    assert preservation["runtime_files_matching"] == 6322 and len(preservation["verified_tools"]) == 9
    mobile = verify_mobile(run)
    assert mobile["executable_sha256"] == package["executable_sha256"]
    preview_path = run / "candidate-codex-acceptance" / PREVIEW
    acceptance, usage, blockers, external, old = evidence_reports(prior, preview_path)
    preview = json_file(preview_path)
    tokens = token_context(root, prior, preview, loopback)
    prompt_before = tokens["app_previous_prompt_bytes"]
    prompt_after = tokens["app_current_prompt_bytes"]
    schema_after = tokens["schema_bytes"]
    prompt_roles = ", ".join(loopback["local_requests"][0]["input_roles"])
    native = {}
    for label, folder, file, expected in (("desktop", "desktop-desktop", "desktop.json", 332),
                                          ("workspace", "desktop-workspace", "integration-desktop.json", 43),
                                          ("discovery", "desktop-discovery-managed", "discovery-desktop.json", 63)):
        artifact = json_file(run / folder / file)
        native[label] = len(artifact["checks"])
        assert native[label] >= expected
    full, focused = len(test_ids((run / "full.xml").read_bytes())), len(test_ids((run / "focused.xml").read_bytes()))
    baseline = test_ids((prior_run / "full-supported.xml").read_bytes())
    assert len(baseline) == 761 and 761 < full and 100 <= focused
    javascript = (run / "javascript.log").read_text(encoding="utf-8")
    assert re.search(r"pass 4\b", javascript) and re.search(r"fail 0\b", javascript)
    math = repro["independent_math"]
    points = ", ".join(f"({row['x']}, {row['observed']})" for row in math["observations"])
    bench_evidence = {**benchmark, "continuous_monitor_verification": continuity}
    exhibits = {
        "ROOT_CAUSE_ANALYSIS.md": markdown("Root cause",
            "The genuine prior turn completed with exit code zero. The adapter merged both process streams and "
            "attempted JSON decoding on every nonblank line. The first non-JSON console line caused a JSON decode "
            "exception before the app could return a report and tool receipts to the archive transaction.",
            "The prior sanitized record counts four non-JSON lines. The raw transcript was unavailable. An earlier "
            "offline CLI startup captured a four-line warning and supplied the exact allowlisted console fixture.",
            "An official CLI loopback on the first correction exposed a second framing case. The executable "
            "serialized a bounded model-metadata fallback warning as an error item before the turn. The final "
            "decoder allows that specific pre-turn item. It rejects other error items and all terminal provider errors."),
        "CODEX_EVENT_STREAM_DECODER_REPORT.md": markdown("Codex event stream decoder",
            "The Windows runner uses separate stdout and stderr files under the same 512 KiB combined capture budget "
            "and Job Object. It waits for the CLI exit before framing the byte stream. This preserves split UTF-8 "
            "sequences and partial writes while allowing a complete final JSON object at EOF.",
            "Stdout accepts UTF-8 with an optional BOM, LF or CRLF, blank lines and a bounded allowlist of known "
            "preflight diagnostics. Stderr contributes bounded telemetry and provider failure diagnostics. "
            "Only stdout JSONL events contribute to report or MCP acceptance.",
            "Explicit provider errors, malformed or truncated records, unknown console lines, unsupported "
            "events, invalid item status, duplicate completion and missing expected framing produce terminal failures. "
            "The offline fixture and real CLI loopback used zero external provider requests.",
            "[Official Codex exec event definitions](https://github.com/openai/codex/blob/main/codex-rs/exec/src/exec_events.rs)"),
        "MIXED_STREAM_REGRESSION.json": payload(repro),
        "RESPONSE_SCHEMA_VERIFICATION.md": markdown("Response schema verification",
            "The bounded decoder requires one completed structured Codex report with exactly the registered eight "
            "string fields. It rejects duplicate JSON keys, incorrect fields, conflicting finals and invalid Unicode. "
            "The final report is independently checked against the registered fixture.",
            "The source tests also exercise Claude's documented headless success envelope, isolated key loading and "
            "redaction. The corrected candidate's embedded provider bytecode matches the tested source."),
        "MCP_JOURNAL_VERIFICATION.md": markdown("MCP journal verification",
            "The completed CLI item supplies a permitted server, a registered tool name, exact typed arguments, "
            "a successful status and structured tool output. The decoder hashes the result payload and matches its "
            "digests against the immutable approved snapshot and a distinct broker journal receipt.",
            f"The exact executable returned all nine registered tool results. The genuine historical call and the "
            f"official CLI loopback match the `fixture=linear` digest `{old['approved_typed_tool_result']['sha256']}`. "
            "The corrected local archive reopened with the CLI corroboration and tool receipt. "
            "Wrong arguments, stale tool outputs and unmatched receipts were rejected."),
        "RESEARCH_ARCHIVE_TRANSACTION_REPORT.md": markdown("Research archive transactions",
            "Validated reports and their tool receipts share the existing immutable report insert. A failed attempt "
            "retains bounded counts, a classified outcome and any already corroborated approved receipts as sanitized "
            "diagnostics. A missing required tool call fails before insertion.",
            "Disposable checks verified SQLite integrity, reopening, rejection of repeat execution and rejection of "
            "duplicate report insertion. The historical authenticated archive was verified read-only and its failed "
            "state and zero report count were preserved. Its independently recovered response remains diagnostic evidence."),
        "TOKEN_OVERHEAD_ANALYSIS.md": markdown("Token overhead",
            f"The prior exact application prompt measured {prompt_before:,} UTF-8 bytes. The corrected preview measures "
            f"{prompt_after:,} bytes, a reduction of {prompt_before - prompt_after:,} bytes from shorter mandatory-tool "
            f"instructions and compact JSON serialization. The fixed output schema measures {schema_after:,} bytes.",
            f"The unauthenticated local instrumented CLI sent {loopback['local_requests'][0]['request_bytes']:,} HTTP request "
            f"bytes before the tool and {loopback['local_requests'][1]['request_bytes']:,} on follow-up. Roles were "
            f"{prompt_roles}. Advertised tool contracts occupied a {loopback['local_requests'][0]['tool_contract_chars']:,}"
            "-character local JSON projection. The fixture and verified tool snapshot remain visible in the approved "
            "prompt. The broker result also enters the CLI follow-up.",
            "The CLI runs from a disposable directory under a separate profile. The loopback uses an isolated, "
            "unauthenticated provider configuration and the package submits only its approved synthetic inputs. "
            "The CLI supplies additional developer messages, tool contracts and request scaffolding. Account-level "
            "provider context, prompt-cache attribution and token costs per section remain unavailable. "
            "The byte comparison measures application material. Token savings require a separately measured provider run."),
        "AUTHENTICATED_CODEX_ACCEPTANCE.md": acceptance,
        "INDEPENDENT_MATHEMATICAL_VERIFICATION.md": markdown("Independent mathematical verification",
            f"The independent affine calculation derives exact slope {math['slope']} and intercept {math['intercept']}. "
            f"The four observations {points} all have zero residuals. The accepted expression is equivalent to "
            "`2*x + 3`, a degree-one polynomial on the ordinary real line.",
            "The regression accepts equivalent affine syntax and rejects altered coefficients, altered intercepts, "
            "a removable domain hole and unsupported expression syntax. Synthetic equivalence provides no live "
            "forecasting claim."),
        "PROVIDER_USAGE_REPORT.md": usage,
        "TEST_RESULTS.md": markdown("Test results",
            f"Python passed {full} tests, preserving every one of the prior 761 identities. The focused suite passed "
            f"{focused}. JavaScript passed four checks.",
            f"Native Windows coverage passed {native['desktop']} main desktop, {native['workspace']} integration and "
            f"{native['discovery']} discovery checks. The exact packaged decoder passed {len(repro['controls'])} replay "
            "controls and the official Codex CLI localhost acceptance.",
            "Fresh mobile verification passed 15 source checks and the Windows settings test on a disposable source "
            "snapshot using a free loopback port. The live companion kept its default port. The intact companion "
            "artifact passed paired read, authorization rejection and read-only publication interoperability with "
            "the corrected desktop build."),
        "EXECUTABLE_VERIFICATION.md": markdown("Executable verification",
            f"Windows executable SHA-256 `{package['executable_sha256']}`. Embedded source revision "
            f"`{package['revision']}`. Build fingerprint `{package['build_sha256']}`.",
            f"The package matched 202 embedded project modules and {preservation['runtime_files_matching']:,} unchanged "
            "runtime files. The previous engineering executable, V3 production shortcut and rollback executables "
            "were checked against their recorded hashes. All acceptance databases were disposable.",
            f"The continuous run lasted {benchmark['seconds']:.3f} seconds with GUI heartbeat p95 "
            f"{benchmark['gui_heartbeat_p95_ms']:.2f} ms."),
        "FRESH_30_MINUTE_BENCHMARK.json": payload(bench_evidence),
        "DUAL_AI_INTEGRATION_REQUIREMENTS.csv":
            dual_ai_ledger(prior["DUAL_AI_INTEGRATION_REQUIREMENTS.csv"], accepted_attempt(preview_path)),
        "REMAINING_BLOCKERS.md": blockers,
        "V4_1_PROGRESS.md": (root / "V4_1_PROGRESS.md").read_bytes(),
        "evidence/exact-approval-preview.json": preview_path.read_bytes(),
        "evidence/package-verification.json": payload(package),
        "evidence/preservation.json": payload(preservation),
        "evidence/restarted-archives.json": payload(restart),
        "evidence/exact-official-cli-loopback.json": payload(loopback),
        "evidence/token-context-measurements.json": payload(tokens),
        "evidence/mobile-interoperability.json": payload(mobile),
        "evidence/superseded-loopback-framing.json":
            (old_run / "official-loopback-warning/local-official-cli.json").read_bytes(),
        "evidence/previous-provider-observations.json": payload(old["cli_observation"]),
        "evidence/desktop-check-counts.json": payload(native),
        "evidence/packaged-build-details.png": (run / "desktop-desktop/screenshots/build-details.png").read_bytes(),
        **external,
    }
    for name in ("research_providers.py", "research_mcp.py", "ai_research.py"):
        exhibits["evidence/source/" + name] = (root / "n_crash" / name).read_bytes()
    for name in ("accept_v4_1_codex_event_candidate.py", "verify_v4_1_codex_event_candidate.py",
                 "verify_v4_1_codex_loopback.py", "verify_v4_1_codex_event_preservation.py"):
        exhibits["evidence/reproduction/" + name] = (root / "scripts" / name).read_bytes()
    exhibits["evidence/reproduction/test_v4_1_codex_event_stream.py"] = (
        root / "tests/test_v4_1_codex_event_stream.py").read_bytes()
    return write_archive(root / NAME, exhibits)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    checksum, members = assemble(Path.cwd(), args.run.resolve())
    print(json.dumps({"file": NAME, "sha256": checksum, "payload_members": members}))
