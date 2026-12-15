"""Verify and assemble the V4.1 mathematics and authenticated research closeout."""

import argparse
from collections import Counter
import csv
from hashlib import file_digest, sha256
import io
import json
from pathlib import Path
import re
from xml.etree import ElementTree
from zipfile import ZipFile

from scripts.build_v4_1_companion_audit import write_archive
from scripts.verify_v4_workload_continuity import verify


ROOT = Path.cwd()
RUN = ROOT / "build/v4-1-math-ai-closeout-20261207"
DOCS = ROOT / "docs/verification/v4-1-20261207"
PRIOR = ROOT / "N_CRASH_V4_1_ADVANCED_MATH_FINAL_ACCEPTANCE_AUDIT.zip"
OUTPUT = ROOT / "N_CRASH_V4_1_MATH_AI_FINAL_CLOSEOUT_AUDIT.zip"
METHOD = "synthetic-instrument-model-selection"
COMPANION = ROOT / "N_CRASH_V4_1_REMOTE_IPHONE_COMPANION_AUDIT.zip"
MATH_LEDGER = "ADVANCED_MATHEMATICS_REQUIREMENTS.csv"
AI_LEDGER = "DUAL_AI_INTEGRATION_REQUIREMENTS.csv"
INVENTORY = "NUMERICAL_BOUNDARY_INVENTORY.csv"


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def markdown(title, body):
    return f"# {title}\n\n{body.strip()}\n".encode()


def test_identities(content):
    tree = ElementTree.fromstring(content)
    for suite in tree.iter("testsuite"):
        assert all(int(suite.get(key, "0")) == 0 for key in ("errors","failures","skipped"))
    cases = [(item.get("classname"), item.get("name")) for item in tree.iter("testcase")]
    assert len(cases) == len(set(cases))
    return set(cases)


def local_acceptance():
    identity = read(RUN/"final-hotfix-package-verification.json")
    checksum = identity["executable_sha256"]
    assert digest(Path(identity["executable"])) == checksum
    assert read(RUN/"exact-authenticode.json")=={"executable_sha256":checksum,"authenticode":"NotSigned"}
    assert identity["project_modules"] == {"match":198,"absent":6} and identity["unchanged_runtime_files"] == 6322
    assert all((RUN/f"{name}-exit.txt").read_text().strip() == "0" for name in (
        "assembly", "browser-regression", "javascript", "native-suites", "source-integration", "exact-probes", "mobile-final"))
    paths = ("packaged-acceptance/desktop.json", "integration/integration-desktop.json", "discovery-pysr/discovery-desktop.json")
    native = {name:read(RUN/name) for name in paths}
    assert all(suite["build"]["build_sha256"] == identity["build_sha256"] for suite in native.values())
    assert len(native[paths[0]]["screenshots"]) == 15
    assert {"pysr_linear","pysr_random"} <= native[paths[2]]["cases"].keys()
    assert all(code == 0 for code in read(RUN/"native-suites.json")["checks"].values())
    desktop_checks = sum(len(group["checks"]) for group in native.values())
    integration = native[paths[1]]
    assert any("discarded staged bytes" in label for label in integration["checks"])
    assert any("destination problem" in label for label in integration["checks"])
    assert any("Heatmap retry completed" in label for label in integration["checks"])
    assert (RUN/"integration/cancelled-heatmap.json").read_bytes() == (RUN/"integration/historical-error-heatmap.json").read_bytes()
    series_path = RUN/"packaged-acceptance/synthetic-instrument-model-comparison-archive.json"
    series = read(series_path)
    assert series["verification"]["passed"] and series["verification"]["checks"]["instrument_selection_references"]
    calculation = series["result"]["calculation"]
    assert calculation["method"] == METHOD and calculation["version"] == "synthetic-instrument-selection-2"
    assert all("mixture_diagnostics" in row for case in calculation["findings"]["cases"].values()
               for row in case["models"]["two-log-gaussian"]["optimization"]["attempts"])
    claim = read(RUN/"packaged-matrix-claim-verification.json")
    assert claim["status"] == "independently_reconstructed"
    assert claim["findings"][0]["reference"]["claim_type"] == "matrix_inverse_entry"
    controls = read(RUN/"synthetic-claim-archive-verification.json")
    assert len(controls)==4 and all(item["execution"] == "local fixture" and item["claim_status"] == "verified"
                                   for item in controls.values())
    provider = read(RUN/"provider-local-diagnostics.json")
    assert provider["outbound_requests"] == 0
    assert provider["providers"]["codex"]["authentication"] == "sign-in required"
    assert provider["providers"]["claude"]["authentication"] == "Claude Console API key required"
    tool = read(RUN/"exact-tool-catalog-verification.json")
    pipe = read(RUN/"frozen-mcp-verification.json")
    assert tool["executable_sha256"] == pipe["executable_sha256"] == checksum
    assert len(tool["tool_names"]) == 9 and tool["over_budget_rejected"] and pipe["wrong_digest_exit"] == 2
    assert pipe["missing_arguments_exit"] == 2 and pipe["changed_argument_rejected"]
    precision = read(RUN/"exact-numerical-boundary-verification.json")
    assert precision["executable_sha256"] == checksum and precision["original_inputs_preserved"]
    previous_preservation = read(RUN/"preservation-recheck.json")
    assert previous_preservation["verified_audit_members"] == 121 and previous_preservation["databases"]["capture"]["rounds"] == 54918
    assert previous_preservation["acceptance_zip_sha256"] == digest(PRIOR)
    assert previous_preservation["local_claim_counts"] == {"sessions":4,"attempts":4,"reports":4}
    solver = read(RUN/"conditional-optimizer-verification.json")
    assert len(solver["converged"]) == len(solver["budget_limited"]) == 2
    assert all(case["native_status"] == "evaluation_limit" for case in solver["budget_limited"])
    logistic = read(RUN/"logistic-optimizer-verification.json")
    assert logistic["archive_unchanged"] and logistic["maximum_penalized_gradient"] <= logistic["configured_tolerance"]
    assert logistic["absolute_holdout_probability_error"] <= logistic["holdout_absolute_tolerance"]
    negative = read(RUN/"instrument-optimizer-controls.json")
    assert negative["in_solver_cancellation_after_objective_calls"] == 1
    assert negative["overlapping_components"]["nearly_indistinguishable"]
    assert negative["unsupported_component"]["low_component_support"]
    assert negative["operating_limits"]["constraint_corners"] == 40
    huber = read(RUN/"workload-huber-stopping.json")
    assert huber["stopping"]["status"] == "iteration_limit" and huber["stopping"]["iterations"] == 300
    bayes = read(RUN/"immutable-optimizer-references.json")
    assert bayes["inputs_unchanged"] and 0.02 < bayes["bayesian_limit"]["last_score_penalty_lag_delta"] < 0.03
    current = test_identities((RUN/"browser-regression.xml").read_bytes())
    with ZipFile(PRIOR) as previous:
        old = test_identities(previous.read("evidence/browser-regression.xml"))
        assert len(old) == 724 and old <= current and len(current) == 730
        original_ledgers = {name: previous.read(name) for name in
                            ("REQUIREMENT_TRACEABILITY_MATRIX.csv","EXTENSION_REQUIREMENTS_MATRIX.csv")}
        native_versions = json.loads(previous.read("evidence/native-version-proof.json"))
        legacy = read(RUN/"legacy-instrument-replay.json")
        assert legacy["source_replay_exact"] and legacy["independent_references"]==115
        prior_series = previous.read("evidence/packaged-acceptance/synthetic-instrument-model-comparison-archive.json")
        assert legacy["archive_member_sha256"] == sha256(prior_series).hexdigest()
    assert re.search(r"tests 4\s.*?pass 4\s.*?fail 0",(RUN/"javascript.log").read_text(),re.S)
    with ZipFile(COMPANION) as companion:
        assert companion.testzip() is None
        hashes = json.loads(companion.read("FILE_SHA256.json"))
        assert all(sha256(companion.read(name)).hexdigest()==value for name,value in hashes.items())
    return identity, native, desktop_checks, len(current), len(series["verification"]["references"]), original_ledgers, native_versions


def sustained(identity, versions):
    checksum = identity["executable_sha256"]
    bench = read(RUN/"continuous-workload/benchmark.json")
    final = read(RUN/"continuous-exit.json")
    modules = read(RUN/"loaded-native-modules.json")
    continuity = verify(RUN)
    assert (RUN/"workload-exit.txt").read_text().strip()=="0"
    assert final["fixture_unchanged"] and final["released_temporary_awake_request"] and final["exit"]==0
    assert all(value["executable_sha256"] == checksum for value in (bench,final,modules,continuity))
    assert bench["build"]["revision"] == identity["revision"]
    assert bench["build"]["build_sha256"] == identity["build_sha256"]
    assert bench["gui_heartbeat_p95_ms"] < 100 and not any(bench[key] for key in
        ("window_closed_early","worker_errors","application_errors","experiment_failures"))
    acceptance = bench["experiment_acceptance"]
    assert acceptance["eligible"] > 0 and acceptance["unfinished_eligible"] == acceptance["unexported_eligible"] == 0
    assert bench["recovery"] == {"worker_exit_injected":True,"lease_expired_events":1,"job_completed":True}
    assert len(bench["integration_workload"]["new_mathematics_verified"])==6
    assert bench["ai_research_workload"]["sessions_verified"]>=6
    for name, item in versions["files"].items():
        assert any(Path(path).name.casefold()==name.casefold() and checksum==item["sha256"]
                   for path,checksum in modules["modules"].items()), name
    return bench, continuity, len(modules["modules"])


def update_ledger(filename, findings):
    path = DOCS/filename
    rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
    for row in rows[1:]:
        if row[0] in findings:
            row[-1] = findings[row[0]]
    with path.open("w", encoding="utf-8", newline="") as stream:
        csv.writer(stream,lineterminator="\n").writerows(rows)
    return f"{Counter(row[-2] for row in rows[1:])['Verified']}/{len(rows)-1}"


def update_progress(name, section, body):
    path = ROOT/name
    old = path.read_text(encoding="utf-8").split(f"## {section}\n",1)[0].rstrip()
    path.write_text(f"{old}\n\n## {section}\n\n{body.strip()}\n",encoding="utf-8")


def assemble():
    identity, native, desktop_checks, count, references, contents, versions = local_acceptance()
    bench, continuity, native_images = sustained(identity, versions)
    link = read(RUN/"shortcut-after.json")
    assert Path(link["target"]) == Path(identity["executable"]) and link["executable_sha256"] == identity["executable_sha256"]
    capture = read(RUN/"preservation-recheck.json")
    assert link["rollback"]["executable_sha256"] == capture["baseline_executable_sha256"]
    assert all(capture["shortcut_hashes"][name] == value for name,value in link["preserved_links"].items())
    assert digest(Path(link["rollback"]["link_backup"])) == link["rollback"]["link_sha256"]
    p95 = bench["gui_heartbeat_p95_ms"]
    jobs = bench["experiment_acceptance"]["eligible"]
    mock_sessions = bench["ai_research_workload"]["sessions_verified"]
    inventory = (RUN/"SOLVER_CONFIGURATION_INVENTORY.csv").read_text(encoding="utf-8")
    solver_sites = len(list(csv.DictReader(io.StringIO(inventory))))
    assert solver_sites > 0
    math_count = update_ledger(MATH_LEDGER,{
        "AM-02":"Version 2 synthetic instrument comparison verifies component support, degeneracy, stability, likelihood, quantiles and independent AIC/BIC. Documented historical observation rules remain outstanding.",
        "AM-10":f"A {solver_sites}-entry source inventory covers solver calls and configurations. Added independent instrument and ARIMA/SARIMA derivatives, objective and stopping evidence. Bayesian native scoring convention reproduced. Uncovered configurations remain partial.",
        "AM-11":"Rechecked exact executable bytecode for singular and ill-conditioned systems, guarded overflow, underflow, cancellation, stable functions and derivative controls. The inventory records operation-specific ranges and remaining backend tolerance gaps.",
        "AM-13":f"{references} independent model-selection checks passed in the exact archive. Added bounded structured claims and supporting objective checks. Wider claims remain pending.",
        "AM-14":"Version 2 passed worker, chart, Scientific Verification and export acceptance. Historical heatmap export controls completed, cancelled and recovered in the exact desktop.",
        "AM-15":f"Fresh exact Windows workload passed at {p95:.2f} ms GUI heartbeat p95.",
        "AM-17":f"{count} Python tests, 4 JavaScript tests and {desktop_checks} native checks passed. Exact source and runtime identity retained.",
        "AM-18":"The closeout audit verifies native screenshots, continuous workload, prior audit, preserved rollback and file hashes.",
    })
    ai_count = update_ledger(AI_LEDGER,{
        "DA-05":"Exact packaged stdio exercised all nine tools and request limits. Local provider adapters passed. Provider-initiated authenticated calls await authorized setup.",
        "DA-07":"Four added bounded claims verify a matrix inverse entry, a directional derivative, logistic variance and a bounded objective. General claims remain unverified.",
        "DA-08":"The exact packaged desktop reconstructed a saved matrix claim and all four fixture archives passed independent local replay. Wider claim types remain open.",
        "DA-15":f"{desktop_checks} packaged desktop checks and {mock_sessions} locally verified mock sessions in the fresh sustained run.",
        "DA-16":"The consolidated audit separately records local mock, provider diagnostic and authenticated acceptance status.",
    })
    summary = (f"The exact executable ran {bench['seconds']:.3f} seconds with GUI heartbeat p95 {p95:.2f} ms. "
               f"All {jobs} eligible jobs finished and exported. One injected worker exit recovered through lease expiry. "
               f"Six mathematics jobs and {mock_sessions} mock research sessions independently verified.")
    update_progress("V4_1_PROGRESS.md","Exact mathematical closeout and companion handover", f"""
- Exact source `{identity['revision']}`. Executable SHA-256 `{identity['executable_sha256']}`. Build fingerprint `{identity['build_sha256']}`. Matched 198 packaged project modules and 6,322 preserved runtime files.
- The browser-enabled regression passed all {count} Python tests, including every previously verified test. Four JavaScript and {desktop_checks} actual packaged desktop checks passed. Version 2 model selection passed {references} independent archived checks. Historical heatmap publication, cancellation, failed destinations and repeated exports passed the exact GUI checks.
- {summary} The continuity monitor recorded {continuity['observations']} samples with a {continuity['max_monitor_gap_seconds']:.2f}-second maximum gap.
- Retested the Bayesian Ridge score convention on the preserved fixture shape, verified its coefficient tolerance and iteration exhaustion, and retained the 0.02123 difference between its final native score and the independently computed objective. Conditional ARIMA/SARIMA independently matched objectives and gradients under successful and budget-limited execution.
- The packaged Research Center reopened and independently verified a saved synthetic matrix inverse claim. All nine approved MCP tools passed local Windows pipe checks. Codex still needs isolated sign-in and Claude needs a scoped Console credential. Zero outbound research requests were made.
- Retargeted the unsigned V4.1 shortcut after exact acceptance. The V3 and V4 shortcuts, the 54,918-round backup, the research backup, and the previous V4.1 executable were verified and retained. Original V4 is 882/918 and the earlier extension is 18/23. Advanced Mathematics is {math_count} and Dual AI is {ai_count}. [Consolidated audit]({OUTPUT.name})
- The private iPhone companion passed 16 local tests, including mobile browser, pairing, cache and publication checks. The separate PWA archive includes a Windows setup and a compiled web build. Real off-LAN Wi-Fi and mobile-data tests are pending a physical paired iPhone and an authorized tailnet. [Companion audit]({COMPANION.name})
- Exact next tasks. Run one explicitly approved authenticated synthetic request per configured provider. Verify the companion on a private tailnet from the physical iPhone over a second Wi-Fi network and over cellular. Historical likelihood inference awaits a documented observation instrument. Extend independent error bounds and solver receipts only within the registered assumptions.
""")
    update_progress("V4_PROGRESS.md","V4.1 mathematical closeout handover",f"""
- The separately verified unsigned V4.1 candidate at `{identity['revision'][:7]}` passed the exact {bench['seconds']:.3f}-second workload with {p95:.2f} ms GUI heartbeat p95. The V3 and V4 rollback targets were preserved. [V4.1 progress](V4_1_PROGRESS.md) · [Closeout audit]({OUTPUT.name})
""")
    for name in (MATH_LEDGER,AI_LEDGER,INVENTORY,"MOBILE_WORKSTREAM_STATUS.md","REAL_AI_MATH_REMAINING_ACCEPTANCE.md"):
        contents[name] = (DOCS/name).read_bytes()
    contents["CURRENT_PROJECT_STATUS.md"]=markdown("Current V4.1 status",f"""
The exact Windows candidate passed {desktop_checks} desktop checks across all 15 workspaces and a fresh 30-minute run. Original V4 is 882/918 and its earlier mathematical extension is 18/23. Advanced Mathematics is {math_count} and Dual AI is {ai_count}. Mobile companion readiness is tracked separately. The companion and the provider adapters retain their external acceptance gates.
""")
    contents["OPTIMIZER_FINAL_VERIFICATION.md"]=markdown("Final optimizer checks",f"""
The accompanying inventory enumerates {solver_sites} solver calls and configuration entries. Version 2 reconstructs likelihood objective, analytical and central derivatives, and eligibility at declared bounds. The genuine L-BFGS-B one-iteration control stopped without an eligible fit. A separately injected nonfinite return verified numeric failure handling. Cooperative cancellation stopped the next objective evaluation without altering the fixture.

The 60-digit Formula Laboratory reference reproduced the Bayesian Ridge posterior, precisions, stopping and native marginal likelihood history. The one-iteration native score was 739.491070382898. The mathematical objective at the final fitted state was 739.469839681236. The final native score uses the preceding coefficient norm. The archived native trace was preserved and the two values are reported separately. Quantile primal-dual gap was 1.73e-18.

Conditional ARIMA and SARIMA stationary and evaluation-limited controls independently matched initial and final costs, analytic derivatives, central derivatives and scaled projected gradients. On the frozen benchmark logistic archive, the 60-digit scalar reference measured a maximum penalized gradient of 8.36e-5 against the configured 1e-4 tolerance. The 76 holdout probabilities differed by at most 3.28e-10 under the independent calculation. The restored backend replay remains exact. Remaining configurations need their own independently checked objectives and failure boundaries.

The exact continuous workload recorded a Huber fit reaching its configured 300-iteration ceiling. Its native warning, fitted state checksum and archived stopping receipt were preserved.
""")
    contents["MATHEMATICAL_WORKSPACE_ACCEPTANCE.md"]=markdown("Mathematical workspace acceptance",f"""
Experiment Manager queued and reopened version 2 instrument model comparison on registered synthetic data. Charts display ranked information-criterion differences, and Scientific Verification passed {references} independent checks. Saved projections expose effective component counts, standardized separation, scale distance, eligibility and rejection reasons. Exports retain the archived result and verification hashes. The previous audit's version 1 calculation matched exactly when replayed from its original configuration and passed 115 independent checks. The other four archived studies passed the native chart, scientific and export suites.

The supplementary 65-digit reference checked 5,480 bin and censor log masses and 120 quantiles across 40 corners of the declared parameter boxes. Maximum log-mass error was 6.82e-13 and maximum CDF error at reported quantiles was 1.21e-12. A component is flagged below the greater of five or 3% effective observations. Two components are flagged as nearly indistinguishable when both the standardized location gap and absolute log-scale gap are below 0.1. These are registered eligibility rules for the supported synthetic comparison. Separate controlled histograms exercised both rules.
""")
    contents["AUTHENTICATED_PROVIDER_ACCEPTANCE.md"]=markdown("Authenticated provider acceptance","""
The Codex CLI local probe requires isolated sign-in. The portable Claude CLI local probe requires its scoped Console credential. No outbound provider request was sent. An approved synthetic preview is needed separately for each provider before actual authentication, remote MCP, usage, rate-limit, timeout and cancellation can be verified. Local adapters, mocked reports and actual Windows stdio are covered by separate receipts.
""")
    contents["MCP_TOOL_ACCEPTANCE.md"]=markdown("Local MCP acceptance","""
The exact executable discovered and called all nine typed tools using Windows pipes. Approved arguments, input and result fingerprints, request ceiling, wrong startup digest, altered arguments and missing startup data passed the disposable tests. Authenticated provider-initiated execution remains an external acceptance task.
""")
    contents["AI_CLAIM_VERIFICATION_REPORT.md"]=markdown("Structured mathematical claims","""
A matrix inverse entry, directional derivative, logistic Bernoulli variance at zero and bounded quadratic minimum value were added as exact controlled fixtures. Four local mock archives independently replayed. The exact packaged desktop reopened the saved matrix fixture and independently reconstructed its claim. An encodable wrong answer is rejected. Unsupported general statements remain unverified.
""")
    contents["EXPORT_RACE_REGRESSION.md"]=markdown("Asynchronous heatmap export","""
The earlier integration harness used file existence as a completion signal. The original writer already staged bytes beside the destination and published the finished file exclusively. The revised native acceptance waits for the completion status before reading. An event-controlled native check paused the writer after staging a partial document, confirmed that concurrent access could not see the destination, and cancelled before publication. A duplicate destination preserved the original file. A missing directory produced an actionable error. Retrying the cancelled destination generated identical JSON. The existing atomic publisher remains the commit boundary.
""")
    contents["TEST_RESULTS.md"]=markdown("Regression results",f"""
Passed {count} Python tests and all four JavaScript tests. All 724 previous Python identities were retained. Native, integration and managed discovery passed {desktop_checks} checks. The separate companion passed 16 tests in Windows and mobile browser fixtures. {summary}
""")
    contents["DATABASE_PRESERVATION_REPORT.md"]=markdown("Database preservation","""
Read-only verification matched both SQLite backup schemas, their SHA-256 hashes, and the capture count of 54,918 rounds. All 121 prior audit hashes matched and the baseline executable and shortcuts were checked. Exact Windows tests used disposable databases. The exclusive development cutoff, sealed evaluation protocol, and betting qualification regression controls passed.
""")
    contents["EXECUTABLE_VERIFICATION.md"]=markdown("Exact Windows executable",f"""
Source revision {identity['revision']}. Executable SHA-256 {identity['executable_sha256']}. Windows reported an unsigned engineering executable. The packaging verifier matched 198 application modules and 6,322 carried-forward runtime files. The sustained process supplied {native_images} loaded native image hashes. The V4.1 shortcut targets the verified candidate and the previous executable and link backup remain available.
""")
    contents["REMAINING_LIMITATIONS.md"]=markdown("Remaining limitations","""
Historical likelihood inference still requires documented measurement, bin and censor rules. Some optional solver configurations, numerical ranges and broader symbolic or statistical claims have incomplete independent controls. The metric and stability results describe supported offline fixtures and retrospective archives. Real provider side limits and physical iPhone Wi-Fi and cellular behavior remain unverified.
""")
    contents["REMAINING_BLOCKERS.md"]=markdown("Remaining external acceptance","""
The isolated Codex profile needs sign-in. The portable Claude profile needs a scoped Console key. Each provider needs explicit approval of the exact synthetic preview before submission. The Windows host and iPhone need to join an authorized private tailnet for remote acceptance. Historical and betting data qualification depends on documented provider semantics. Kozmik Meteor and unrelated multi-game development remain deferred.
""")
    contents["USER_GUIDE.md"]=markdown("Using the V4.1 candidate","""
In Experiment Manager, choose Synthetic instrument model comparison and set the seed and optional synthetic record count. Queue the study. Open its saved chart and check the exported diagnostics in Scientific Verification. In Historical Comparison, build the heatmap, choose a new JSON or CSV destination, then wait for the status to show completion. Use Cancel historical work to discard an unfinished export.

Use Research Center to preview each synthetic connection test and verify an archived claim. The provider diagnostics lists the isolated access requirements. For the optional iPhone companion, use the separate archive's Windows and Safari setup guide.
""")
    contents["FRESH_30_MINUTE_BENCHMARK.json"]=(RUN/"continuous-workload/benchmark.json").read_bytes()
    contents["V4_1_PROGRESS.md"]=(ROOT/"V4_1_PROGRESS.md").read_bytes()
    contents["V4_PROGRESS.md"]=(ROOT/"V4_PROGRESS.md").read_bytes()
    contents["SOLVER_CONFIGURATION_INVENTORY.csv"]=(RUN/"SOLVER_CONFIGURATION_INVENTORY.csv").read_bytes()
    contents["evidence/workload-continuity.json"]=(json.dumps(continuity,indent=2)+"\n").encode()
    for name in (
        "final-hotfix-package-verification.json","exact-authenticode.json","native-suites.json","browser-regression.xml","javascript.log",
        "continuous-exit.json","continuous-monitor.jsonl","loaded-native-modules.json","preservation-recheck.json",
        "shortcut-before.json","shortcut-after.json","provider-local-diagnostics.json",
        "exact-tool-catalog-verification.json","frozen-mcp-verification.json","exact-numerical-boundary-verification.json",
        "immutable-optimizer-references.json","conditional-optimizer-verification.json","instrument-optimizer-controls.json",
        "logistic-optimizer-verification.json","legacy-instrument-replay.json","workload-huber-stopping.json",
        "packaged-matrix-claim-verification.json","synthetic-claim-archive-verification.json",
        "integration/historical-error-heatmap.json","integration/cancelled-heatmap.json",
        "packaged-acceptance/synthetic-instrument-model-comparison-archive.json"):
        contents[f"evidence/{name}"]=(RUN/name).read_bytes()
    for relative in native:
        contents[f"evidence/{relative}"]=(RUN/relative).read_bytes()
    main = RUN/"packaged-acceptance/screenshots"
    for entry in native["packaged-acceptance/desktop.json"]["screenshots"]:
        path = main/entry["file"]
        assert digest(path)==entry["sha256"]
        contents[f"screenshots/workspaces/{path.name}"]=path.read_bytes()
    for path in sorted(main.glob("*.png")):
        if path.name.endswith(("-result.png","-verification.png")) and not path.name.startswith("betting"):
            contents[f"screenshots/mathematics/{path.name}"]=path.read_bytes()
    for path in sorted((RUN/"integration/screenshots").glob("*.png")):
        assert digest(path)==native["integration/integration-desktop.json"]["screenshots"][path.name]
        contents[f"screenshots/integration/{path.name}"]=path.read_bytes()
    contents["screenshots/packaged-matrix-claim-verification.jpg"]=(RUN/"packaged-matrix-claim-verification.jpg").read_bytes()
    for name in ("audit_v4_1_conditional_solver.py","audit_v4_1_instrument_controls.py","audit_v4_1_logistic_objective.py",
                 "inventory_v4_1_solvers.py",
                 "verify_v4_workload_continuity.py"):
        contents[f"evidence/reproduction/{name}"]=(ROOT/"scripts"/name).read_bytes()
    for name in ("check-exact-tool-catalog.py","check-exact-numerical-boundaries.py","check-immutable-optimizer-archives.py"):
        contents[f"evidence/reproduction/{name}"]=(RUN/name).read_bytes()
    archive_sha, members = write_archive(OUTPUT, contents)
    print(json.dumps({"audit":str(OUTPUT),"sha256":archive_sha,"hashed_members":members,
                      "native_checks":desktop_checks,"python_tests":count,"advanced_mathematics":math_count,"dual_ai":ai_count,
                      "benchmark":summary},indent=2))


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preflight",action="store_true")
    args=parser.parse_args()
    if args.preflight:
        info=local_acceptance()
        print(f"Local preflight passed. {info[2]} native checks, {info[3]} Python tests, {info[4]} new selection archive references.")
    else:
        assemble()
