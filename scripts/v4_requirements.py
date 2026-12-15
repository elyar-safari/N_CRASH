"""Trace individual master-prompt lines to release evidence and open scope."""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Scope:
    source: str
    tests: str
    evidence: str
    limitation: str
    verified: str = ""
    missing: str = ""
    blocked: str = ""
    default: str = "Partially implemented"


DATA = "n_crash/datasets.py; n_crash/v4_store.py"
DATA_TEST = "tests/test_v4_datasets.py"
MATH = "n_crash/v4_math.py; n_crash/research_statistics.py"
MATH_TEST = "tests/test_v4_math.py; tests/test_v4_verification.py"
FORMULAS = "n_crash/formula_expression.py; n_crash/formula_builder.py; n_crash/formula_registry.py"
FORMULA_TEST = "tests/test_v4_formula_builder.py; tests/test_formula_lab.py"
JOBS = "n_crash/experiments.py; n_crash/v4_store.py"
JOB_TEST = "tests/test_v4_experiments.py"
SCIENCE = "n_crash/v4_verification.py; n_crash/scientific_verification.py"
SCIENCE_TEST = "tests/test_v4_verification.py"
AI = "n_crash/ai_assistant.py; n_crash/studio/v4_services.py"
AI_TEST = "tests/test_v4_ai.py"
HEALTH = "n_crash/v4_health.py; n_crash/reliability.py"
HEALTH_TEST = "tests/test_v4_health.py; tests/test_windows_final.py"
DESKTOP = "n_crash/gui.py; n_crash/studio/v4_desktop.py; n_crash/studio/v4_acceptance.py"
DESKTOP_TEST = "evidence/desktop.json; tests/test_gui.py"
SECURITY = "N_CRASH_STUDIO_V3.spec; n_crash/ai_assistant.py; n_crash/embedded_engine.py"
PACKAGING = "N_CRASH_STUDIO_V3.spec; scripts/audit_windows_package.py"
LIMIT = "See REMAINING_LIMITATIONS.md."


SCOPES = {
    1: Scope("", "", "IMPLEMENTATION_REPORT.md", "Role and assignment framing.", default="Not applicable"),
    2: Scope("n_crash/storage.py", "V4 preflight", "BASELINE_VERIFICATION.md", "", r".*"),
    3: Scope(HEALTH, "scripts/benchmark_v4.py", "RESOURCE_MANAGEMENT_REPORT.md", "Benchmarks describe measured devices.",
             r".*core application works without cloud.*|windows 11|existing .*|google chrome|32 gb ram|8 cpu cores and 12 threads"),
    4: Scope("", "Git source inventory", "DEFERRED_REQUIREMENTS.md", "Windows N_CRASH only.",
             r".*preserve.*mobile.*|.*develop only.*|.*do not spend.*"),
    5: Scope("", "V3 audit and fresh baseline", "BASELINE_VERIFICATION.md", "Historical baseline statements are context.",
             r".*inspect.*actual current baseline.*|.*read all available.*|n_crash_.*|.*identify.*features.*|.*improve existing.*",
             default="Not applicable"),
    6: Scope("chrome_extension/; n_crash/storage.py; n_crash/research.py", "V3 regression plus preservation query",
             "DATABASE_VERIFICATION.md", "Real-provider stability remains externally scoped.", r".*",
             blocked=r".*provider stability.*"),
    7: Scope("V4_PROGRESS.md", "Local phase checkpoints", "IMPLEMENTATION_REPORT.md",
             "Phase checkpoint tests and limitations are recorded in V4_PROGRESS.md.",
             r"phase \d+.*|run relevant regression tests|record changed source files|document implementation limitations|create a git checkpoint"),
    8: Scope(DATA + "; " + DESKTOP, DESKTOP_TEST, "PROJECT_ARCHITECTURE.md", LIMIT,
             r".*browser integration.*|observation collection|protocol normalization|database persistence|"
             r"offline experiment execution|.*keep gui logic separate.*|.*avoid unnecessary architectural rewrites.*"),
    9: Scope(DATA, DATA_TEST, "DATABASE_INTELLIGENCE_REPORT.md", "Quality rules cover the development cutoff.",
             r"duplicate round identifiers|duplicate observations|missing completed observations|invalid multipliers|"
             r"incorrect event ordering|timestamp inconsistencies|historical gaps|.*configurable data quality rules.*|"
             r"verified|valid with limitations|incomplete|duplicate|invalid|quarantined|unverified|"
             r".*preserve original records.*|.*silently modify historical observations.*"),
    10: Scope(DATA, DATA_TEST + "; scripts/benchmark_v4.py", "DATASET_VERSIONING_REPORT.md", "",
              r".*unique dataset identifier.*|dataset version|source database revision|creation timestamp|"
              r"included observation identifiers|historical date range|eligibility rules|excluded record counts|"
              r"feature schema version|dataset fingerprint|data quality summary|research cutoff|provenance information|"
              r".*immutable dataset manifests.*|.*exact dataset.*|.*deterministic dataset reconstruction.*|.*incompatible.*"),
    11: Scope(DATA + "; n_crash/storage.py", "scripts/benchmark_v4.py", "PERFORMANCE_REPORT.md",
              "Capture schema stays at 13. Sidecar migrations are additive. No pool across threads.",
              r".*explain query plan.*|.*destructive migrations.*|database integrity checking|backup restoration",
              r".*connection pooling.*"),
    12: Scope(MATH + "; " + FORMULAS, MATH_TEST + "; " + FORMULA_TEST, "MATHEMATICAL_ENGINE_REPORT.md",
              "Limits and supported methods are enumerated in the reports.",
              r"algebraic expressions|polynomial functions|rational functions|piecewise functions|splines|numerical optimization|"
              r"distribution fitting|statistical inference|bayesian inference|monte carlo simulation|information theory|"
              r"time-series diagnostics|randomness analysis|.*do not install every library blindly.*"),
    13: Scope(FORMULAS, FORMULA_TEST, "SYMBOLIC_MATHEMATICS_REPORT.md", "Symbolic work is bounded. General integrals are outside available support.",
              r"expression parsing|algebraic expansion|factorization|symbolic differentiation|numerical differentiation|"
              r"symbolic integration where supported|singularity detection|expression complexity measurement|"
              r"structural expression hashing|parameter substitution|numerical evaluation|"
              r".*ordinary and protected.*|.*invalid expressions gracefully.*|.*eval or exec.*|.*restricted mathematical expression grammar.*"),
    14: Scope(MATH, MATH_TEST, "STATISTICAL_RESEARCH_REPORT.md", "Intervals have documented IID or exchangeability assumptions.",
              r"descriptive statistics|empirical cumulative distributions|quantile analysis|distribution fitting|"
              r"bootstrap estimation|effect size estimation|robust statistics|outlier diagnostics|multiple-comparison corrections|"
              r".*mann.whitney.*|.*kruskal.wallis.*|.*holm.*|.*benjamini.hochberg.*|.*document statistical assumptions.*"),
    15: Scope(MATH, MATH_TEST, "BAYESIAN_RESEARCH_REPORT.md", "Conjugate threshold-rate inference uses no MCMC.",
              r"prior distributions|posterior distributions|credible intervals|sensitivity to prior assumptions|"
              r".*lightweight analytical.*|.*predicted future outcomes.*", r"convergence diagnostics"),
    16: Scope(MATH, MATH_TEST, "INFORMATION_THEORY_REPORT.md", "Finite-bin estimates and ordinal tie exclusions are reported.",
              r"shannon entropy|conditional entropy|mutual information|permutation entropy|jensen.shannon divergence|"
              r"information redundancy|estimator bias diagnostics|.*synthetic independent and dependent.*"),
    17: Scope(MATH, MATH_TEST, "RANDOMNESS_ANALYSIS_REPORT.md", "Reference checks cover named controls and specific lags.",
              r"autocorrelation diagnostics|partial autocorrelation diagnostics|.*reference datasets.*|.*historical randomness assessment.*"),
    18: Scope(MATH, MATH_TEST, "SPECTRAL_ANALYSIS_REPORT.md", "Wall-clock analysis uses Lomb–Scargle on source timestamps.",
              r"fourier transforms|power spectral density|periodograms|windowing functions|.*irregular timestamps.*|"
              r".*round.index.*wall.clock.*|.*europe/istanbul.*|.*utc timestamps.*"),
    19: Scope(MATH + "; " + JOBS, MATH_TEST + "; " + JOB_TEST, "MONTE_CARLO_VERIFICATION.md",
              "The Monte Carlo inference design is a seeded one-sample t-test.",
              r"independent random sequences|heavy.tailed synthetic distributions|synthetic dependent sequences|"
              r"known mathematical relationships|controlled distribution changes|statistical power experiments|"
              r"false.positive rate estimation|confidence interval coverage testing|.*configurable random seeds.*|"
              r".*repeatable experiments.*|.*store simulation configurations and results.*"),
    20: Scope(FORMULAS + "; n_crash/studio/v4_data.py", FORMULA_TEST + "; " + DESKTOP_TEST, "FORMULA_BUILDER_REPORT.md",
              "Supported LaTeX is rendered. Other expressions display source notation.",
              r".*dedicated formula builder.*|mathematical expression editor|syntax highlighting|variable definitions|"
              r"parameter definitions|adjustable parameter sliders|derivative visualization|function plotting|"
              r"singularity warnings|numerical stability diagnostics|expression complexity|historical offline evaluation|"
              r"synthetic dataset evaluation|.*saving, loading, duplicating and versioning.*|.*existing mathematical registry.*|"
              r".*incompatible second registry.*"),
    21: Scope(FORMULAS, FORMULA_TEST, "FORMULA_REGISTRY.json", "Existing historical missing parameters stay unavailable.",
              r".*existing registry.*|stable identifier|formula name|formula version|mathematical family|implementation reference|"
              r"provenance|.*preserve historical formula versions.*|.*fabricate missing.*"),
    22: Scope(JOBS + "; n_crash/v4_reports.py", JOB_TEST + "; " + DESKTOP_TEST, "EXPERIMENT_MANAGER_REPORT.md",
              "Other methods resume at their deterministic calculation stage.",
              r"experiment creation|experiment configuration|dataset selection|research method selection|experiment queues|"
              r"scheduled offline execution|pause and resume|cancellation|checkpointing|failure recovery|result archiving|"
              r"experiment comparison|reproducibility verification|automatic research reports|.*unique identifier.*|"
              r".*persist experiment state.*|.*application restart.*|.*separate from the live observation collector.*"),
    23: Scope(JOBS, JOB_TEST + "; " + SCIENCE_TEST, "EXPERIMENT_MANAGER_REPORT.md", "",
              r".*explicit experiment states.*|draft|queued|preparing|running|paused|cancelling|cancelled|failed|"
              r"completed|verification pending|verified|rejected|archived|.*invalid state transitions.*|"
              r".*recover interrupted jobs.*|.*state transitions with timestamps.*|.*explanations for failures.*"),
    24: Scope(SCIENCE, SCIENCE_TEST, "SCIENTIFIC_VERIFICATION_REPORT.md", "The verification receipts scope each property.",
              r"independent reference calculations|manually calculated fixtures|synthetic ground.truth datasets|"
              r"numerical precision tests|reproducibility checks|timestamp cutoff verification|.*separate reference kernels.*"),
    25: Scope(DATA + "; docs/STABILIZATION_RESEARCH_PROTOCOL.md", DATA_TEST + "; " + SCIENCE_TEST, "RESEARCH_PROTOCOL_STATUS.md",
              "Prospective cohorts stay sealed. Authorized provider stability needs external evidence.",
              r".*preserve the existing preregistered.*|.*reuse evaluation observations.*|.*manufacture missing observations.*|"
              r".*discard unsuccessful.*|.*silently alter archived.*|.*advertised.*|.*automated wagering.*|"
              r".*keep offline mathematical research separate.*|.*acceptable scientific result.*"),
    26: Scope(JOBS + "; n_crash/model_provenance.py", JOB_TEST + "; tests/test_fit_reconstruction.py", "REPRODUCIBILITY_REPORT.md",
              "Fitted-state fields depend on the method family. Older fit parameters are irrecoverable.",
              r"dataset fingerprints|random seeds|dependency versions|software revision|hardware configuration|"
              r"research configuration|execution timestamps|verification hashes|.*deterministic reconstruction.*|"
              r".*preserve older historical records.*|.*fabricate missing historical fitted states.*"),
    27: Scope("n_crash/studio/comparison.py; n_crash/point_tolerance.py; n_crash/studio/v4_desktop.py",
              "tests/test_gui.py; tests/test_point_tolerance.py", "GUI_VERIFICATION_REPORT.md", "Intervals are pointwise.",
              r"actual historical observations|archived experimental estimates|historical replay|multiple formula selection|"
              r"date range selection|matched historical cohorts|absolute error|relative error|tolerance bands|linear scales|"
              r"logarithmic scales|zoom|panning|crosshair inspection|csv export"),
    28: Scope("n_crash/point_tolerance.py; n_crash/studio/comparison.py", "tests/test_point_tolerance.py; tests/test_gui.py",
              "MATHEMATICAL_ENGINE_REPORT.md", "Coverage intervals assume independent observations.",
              r"±0[.,]05×|±0[.,]10×|±0[.,]20×|±0[.,]50×|±1[.,]00×|custom absolute tolerance|"
              r"percentage.based tolerance|tolerance sensitivity curves|sample.size reporting|"
              r"matched.cohort comparisons|.*must never change archived.*|.*guarantee of future performance.*"),
    29: Scope(MATH + "; n_crash/studio/v4_widgets.py", DESKTOP_TEST, "GUI_VERIFICATION_REPORT.md",
              "Some diagnostics are shown in report tables and bounded plots.",
              r".*downsampling.*|.*avoid rendering millions.*", r"violin plots|correlation matrices"),
    30: Scope(AI, AI_TEST, "AI_ASSISTANT_REPORT.md", "Compatibility was tested with a local protocol fixture.",
              r".*optional ai assistant.*|provider name|base url|model identifier|api key|request timeout|"
              r"maximum response length|connection testing|.*ai is disabled.*|.*paid ai services.*"),
    31: Scope(AI, AI_TEST, "AI_ASSISTANT_REPORT.md", "Assistive text comes from the configured model and needs review.",
              r".*structured summaries.*|.*reference its underlying.*"),
    32: Scope(AI, AI_TEST, "AI_SECURITY_REPORT.md", "The transport accepts authorized HTTPS and loopback inference.",
              r".*read.only.*|.*shell execution.*|.*powershell execution.*|.*python execution.*|.*sql execution.*|"
              r"file modification|browser control|credential access|provider account access|.*explicit user authorization.*|"
              r".*windows credential manager.*|.*never expose credentials.*|.*untrusted data.*|.*sanitize research context.*"),
    33: Scope("n_crash/v4_reports.py", JOB_TEST, "EXPERIMENT_MANAGER_REPORT.md", "Portable text exports include structured results.",
              r"experiment identity|dataset information|configuration|statistical assumptions|results|verification results|"
              r"reproducibility information|markdown|html|json|csv|.*actual stored results.*", r"pdf.*"),
    34: Scope(JOBS + "; " + HEALTH, HEALTH_TEST + "; scripts/benchmark_v4.py", "PERFORMANCE_REPORT.md",
              "Single spawned process applies numerical thread limits.",
              r"vectorized operations|background task scheduling|efficient numpy operations|process.based execution.*|"
              r"cooperative cancellation|thread oversubscription prevention|.*benchmark important.*"),
    35: Scope(HEALTH, HEALTH_TEST + "; scripts/benchmark_v4.py", "CPU_GPU_BENCHMARKS.csv",
              "GPU selection needs a representative benefit. Runtime defaults to CPU.",
              r"gpu availability|nvidia driver availability|available vram|.*cpu fallback.*|.*do not require cuda.*|"
              r".*do not install unnecessary.*"),
    36: Scope(HEALTH, HEALTH_TEST, "RESOURCE_MANAGEMENT_REPORT.md", "Cache and GPU budgets are metadata. One concurrent job.",
              r".*configurable execution profiles.*|.*conservative background worker.*|reduced worker count|"
              r"user.configurable cpu workers|ram budget|.*measured hardware availability.*|.*apply safe defaults.*"),
    37: Scope(HEALTH, HEALTH_TEST + "; " + DESKTOP_TEST, "RESOURCE_MANAGEMENT_REPORT.md", "Sampling is per process.",
              r"application cpu usage|application ram usage|worker cpu usage|worker memory usage|gpu utilization.*|"
              r"gpu memory usage|database size|disk space|database latency|worker queue depth|gui heartbeat latency|"
              r"browser child.process usage|collector connection status|application uptime|error history|backup status"),
    38: Scope(HEALTH, HEALTH_TEST, "BACKUP_RECOVERY_REPORT.md", "Automatic jobs run while Studio is open.",
              r".*configurable automatic backups.*|daily backups|weekly backups|manual backups|backup retention|"
              r"integrity verification|backup fingerprints|restore verification|recovery documentation|.*sqlite.compatible.*|"
              r".*actively changing database.*|.*disposable databases.*|.*overwrite the production database.*"),
    39: Scope(HEALTH, HEALTH_TEST + "; tests/test_tab_capture.py", "OBSERVATION_RELIABILITY_REPORT.md",
              "Provider activity outside observed receipts remains unknown.",
              r"application uptime|completed observations|missing observations|duplicate observations|"
              r"connection interruptions|historical gaps|resource utilization|gui responsiveness|.*daily and weekly.*|.*authorized observation.*",
              blocked=r".*provider stability.*"),
    40: Scope(SECURITY, AI_TEST + "; Windows dependency review", "SECURITY_REPORT.md",
              "Publisher advisories still cover carried native dependencies.",
              r".*check whether compatible security updates.*|.*software bill of materials.*|"
              r".*do not disable tls verification.*|.*synthetic credential canaries.*|.*document security limitations.*",
              blocked=r"qt webengine|openssl"),
    41: Scope(DESKTOP, DESKTOP_TEST, "GUI_VERIFICATION_REPORT.md", "",
              r".*existing visual identity.*|.*#[0-9a-f]{6}.*|.*integrate.*active gui entry point.*|.*unnecessarily rewrite working.*"),
    42: Scope(DESKTOP, DESKTOP_TEST, "GUI_VERIFICATION_REPORT.md", "",
              r"dashboard|browser|live monitor|formula laboratory|formula comparison|leaderboard|temporal analysis|database|"
              r"settings|formula builder|data intelligence|experiment manager|scientific verification|ai assistant|system health|"
              r".*preserve the existing nine.*|.*add six integrated.*|.*connected to actual application functionality.*"),
    43: Scope(DESKTOP, DESKTOP_TEST, "GUI_VERIFICATION_REPORT.md", "Quality summaries appear after an audit.",
              r"application status|collector status|latest completed observation|historical database statistics|"
              r"active offline experiments|completed experiments|scientific verification status|cpu usage|ram usage|gpu status|"
              r"database health|backup status"),
    44: Scope(DATA + "; n_crash/studio/v4_data.py", DATA_TEST + "; " + DESKTOP_TEST, "DATABASE_INTELLIGENCE_REPORT.md",
              "Evidence table is paginated. Gaps table shows the first 500 rows.",
              r"overall dataset quality summary|historical gap timeline|duplicate record analysis|invalid record analysis|"
              r"session quality|dataset versions|feature integrity|quarantined record browser|data quality rule configuration|"
              r"exportable quality reports|.*inspection of the evidence.*|.*silently alter production.*"),
    45: Scope(JOBS + "; n_crash/studio/v4_experiments.py", JOB_TEST + "; " + DESKTOP_TEST,
              "EXPERIMENT_MANAGER_REPORT.md", "The configuration uses a form.",
              r"dataset selector|research method selector|configuration editor|experiment queue|progress indicators|"
              r"pause and resume controls|cancellation controls|experiment history|result comparison|verification status|report export"),
    46: Scope(SCIENCE + "; n_crash/studio/v4_experiments.py", SCIENCE_TEST + "; " + DESKTOP_TEST,
              "SCIENTIFIC_VERIFICATION_REPORT.md", "Evidence is scoped to tested conditions.",
              r"mathematical correctness results|independent reference test results|synthetic control results|reproducibility status|"
              r"statistical assumptions|research protocol compliance|failed verification details"),
    47: Scope(DESKTOP, "scripts/stress_v4.py", "PERFORMANCE_REPORT.md", "Sustained fixture covers historical replay, writes and jobs.",
              r".*background workers.*|.*batch frequent ui updates.*|.*measure actual performance.*|.*without comparable benchmarks.*"),
    48: Scope("tests/", "TEST_RESULTS.md", "TEST_RESULTS.md", "The full source regression is separately recorded.",
              r".*run all python and javascript tests.*|.*remove failing tests.*|database integrity|dataset versioning|"
              r"experiment state transitions|experiment checkpointing|experiment recovery|mathematical reproducibility|"
              r"gui navigation|ai connection handling|ai credential security|backup restoration"),
    49: Scope(DESKTOP, DESKTOP_TEST, "ACCEPTANCE_TEST_RESULTS.md", "Real provider or external AI availability requires separate tests.",
              r".*separate acceptance verification suite.*|.*disposable fixtures.*|.*new workspaces.*|"
              r".*mathematical reference tests.*|.*data quality detection.*|.*checkpoint recovery.*|"
              r".*gpu absence.*|.*database restoration.*|.*packaged executable starts.*"),
    50: Scope("scripts/benchmark_v4.py; scripts/stress_v4.py", "evidence/microbenchmarks.json; evidence/stress-1800.json",
              "PERFORMANCE_REPORT.md", "Before and after pairs are available for the stated comparable paths.",
              r".*30.minute representative workload.*|.*synthetic workloads.*|historical database queries|gui heartbeat|chart rendering"),
    51: Scope(PACKAGING, "evidence/source-consistency.json; evidence/desktop.json", "EXECUTABLE_VERIFICATION.md",
              "The security review still covers the candidate runtime. Shortcut promotion is pending.",
              r".*n_crash_research_studio_v4.exe.*|unique visible build fingerprint|source.to.executable consistency|"
              r"working application startup|working database connection|working existing workspaces|working new workspaces|"
              r"working mathematical laboratory|working experiment manager|working optional ai integration|"
              r".*launch the exact packaged executable.*|.*capture actual screenshots.*|.*preserve the previous verified release.*",
              blocked=r".*update the windows desktop shortcut.*"),
    52: Scope("scripts/v4_requirements.py; scripts/v4_audit.py", "V4 audit generation checks",
              "REQUIREMENT_TRACEABILITY_MATRIX.csv", "", r".*"),
    53: Scope("scripts/v4_audit.py", "ZIP manifest verification", "CONTENTS_SHA256.json",
              "Candidate evidence is scoped in each report.", r".*"),
    54: Scope(DESKTOP, DESKTOP_TEST, "EXECUTIVE_SUMMARY.md", LIMIT,
              r".*historical database records remain intact.*|.*dataset versioning is implemented.*|"
              r".*advanced mathematical research tools are implemented.*|.*formula builder is implemented.*|"
              r".*experiment manager is implemented.*|.*optional ai assistant is implemented.*|"
              r".*backup and recovery are verified.*|.*performance is measured.*|.*regression tests are executed.*|"
              r".*final executable is built and launched.*|.*audit package is generated.*|.*do not claim.*predict.*|"
              r".*do not hide external blockers.*|.*artificially inflate.*"),
    55: Scope("", "V4 release receipts", "EXECUTIVE_SUMMARY.md", "Final reporting obligation.", default="Not applicable"),
    56: Scope("V4_PROGRESS.md", "Git checkpoints", "IMPLEMENTATION_REPORT.md", LIMIT,
              r".*do not stop after creating a plan.*|.*do not rebuild the entire project.*|"
              r".*do not develop meteor.*|.*do not replace the existing chrome extension.*|"
              r".*do not delete historical research.*|.*do not fabricate mathematical evidence.*"),
}


HEAD = re.compile(r"^(\d+)\. ([A-Z][A-Z /-]+)$")


def rows(master, *, native, sustained):
    active = None
    for line in master.splitlines():
        text = line.strip()
        if not text or text.endswith(":") or text.startswith("MASTER PROMPT"):
            continue
        if heading := HEAD.fullmatch(text):
            active, section = int(heading[1]), heading[2]
            count = 0
            continue
        if active is None:
            continue
        description = re.sub(r"^(?:\*\s+|\d+\.\s+)", "", text)
        area = SCOPES.get(active, Scope("", "", "REMAINING_LIMITATIONS.md", LIMIT, default="Missing"))
        value = description.casefold().rstrip(".")
        status = area.default
        for pattern, outcome in ((area.blocked, "Blocked"), (area.missing, "Missing"), (area.verified, "Verified")):
            if pattern and re.fullmatch(pattern, value):
                status = outcome
                break
        if active == 4 and re.search(r"meteor|multi.game|ios|progressive web app|mobile|android", value) and not value.startswith("preserve"):
            status = "Deferred"
        if not native and active in (42, 49, 51) and status == "Verified":
            status = "Implemented but unverified"
        if not sustained and active == 50 and "30-minute" in value:
            status = "Missing"
        count += 1
        yield {"id": f"V4-{active:02d}-{count:03d}", "section": section, "description": description,
               "source_files": area.source, "test_references": area.tests, "verification_evidence": area.evidence,
               "status": status, "known_limitations": area.limitation if status != "Verified" else ""}
