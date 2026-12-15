"""Narrative scope and interpretation for the V4 release evidence."""


REPORTS = {
    "PROJECT_ARCHITECTURE.md": (
        "Project architecture",
        "The Windows entry point creates the existing Qt shell and attaches the six V4 workspaces. "
        "Chrome MV3, Playwright and Qt WebEngine retain the existing observation boundaries. Capture writes schema 13 via the "
        "normalizer and collector. V4 freezes development rows through a read-only capture transaction and commits manifests, "
        "formula versions, job transitions and receipts into a separate WAL-enabled research database.\n\n"
        "A spawned process claims scheduled research. Qt uses separate bounded workers for SQLite/UI data, verification, "
        "health and AI. The optional AI transport receives only allowlisted fields and user-approved context. "
        "The source module inventory and matched Windows bytecode identify the packaged code. "
        "[Source manifest](SOURCE_CHANGE_MANIFEST.json)"),
    "IMPLEMENTATION_REPORT.md": (
        "Implementation and checkpoints",
        "The preflight checkpoint records the original worktree. Phase commits add the sidecar and datasets, statistical "
        "methods, formula versions, job control, verification, AI, recovery and desktop integration. "
        "The pre-existing companion source changes have their own checkpoint to make the frozen source reproducible. "
        "[Phase record](V4_PROGRESS.md)"),
    "DATABASE_INTELLIGENCE_REPORT.md": (
        "Database intelligence",
        "Verified development observations require an exact incoming OnCrash receipt, valid identity and score, ordered "
        "timestamps and receipt before the cutoff. Duplicate receipts, conflicting identities, overlaps, missing data, "
        "invalid multipliers, and delayed or unavailable events produce separate evidence. Gap and lateness thresholds are "
        "configurable. Historical gaps indicate time between known rows. Session status and feature provenance checks "
        "are reported with the cutoff. The observation table remains read-only. "
        "[Benchmark and quality counts](evidence/microbenchmarks.json)"),
    "DATASET_VERSIONING_REPORT.md": (
        "Dataset versioning",
        "A content-addressed manifest stores the capture schema revision, development evidence digest, feature schema, "
        "rules, exclusions, cutoff and the exact observation values and identities. The research database guards manifests "
        "against updates, deletes and replacements. Reopening validates payload SHA-256, duplicate IDs, chronological "
        "order and the registered cutoff. Reproduction uses the exact stored cohort if later capture corrections occur. "
        "[Dataset benchmark](evidence/microbenchmarks.json)"),
    "MATHEMATICAL_ENGINE_REPORT.md": (
        "Mathematical engine",
        "The existing protected expression engine, historical estimators and tolerance system remain available. "
        "New modules add ordinary expression arithmetic, distributions and rank tests, analytical Bayesian inference, "
        "information theory, randomness diagnostics, round/wall-clock spectra and simulation. "
        "Historical replay calculates residuals and sensitivity on the same matched observations. Values in the replay "
        "remain those of the saved estimates. "
        "[Reference evidence](evidence/numerical-references.json)"),
    "SYMBOLIC_MATHEMATICS_REPORT.md": (
        "Symbolic and numerical expression work",
        "The AST grammar permits named numeric variables and registered arithmetic. Ordinary domains preserve undefined "
        "values. Historic protected operators preserve their guard behavior. Bounded SymPy operations produce derivatives, "
        "LaTeX, polynomial expansion, factoring and integration. Polynomial denominator roots identify rational pole "
        "candidates. Numerical differences compare two stencils and directional slopes. General symbolic domains, "
        "certain high-cost powers and general symbolic integration remain outside the bounded operation set."),
    "STATISTICAL_RESEARCH_REPORT.md": (
        "Statistical research",
        "The distribution study displays quantiles, an empirical distribution, log histogram, scale estimates, robust "
        "outliers and Pareto-tail diagnostics. Bootstrap intervals assume IID observations. "
        "Chronological groups use Mann–Whitney, KS, Anderson–Darling, Kruskal–Wallis and a median permutation diagnostic "
        "with Holm and Benjamini–Hochberg adjustment. Exchangeability and dependence affect interpretation. "
        "Fitted model KS distances remain descriptive. The reference kernels checked exact sample moments, ranking and fit parameters."),
    "BAYESIAN_RESEARCH_REPORT.md": (
        "Bayesian research",
        "The Beta-binomial study reports prior sensitivity, analytical posterior means and credible intervals, "
        "sampled posterior predictive checks, and posterior densities. A 2/4 threshold fixture with Beta(2,4) prior "
        "gave Beta(4,6) and mean 0.4. Exchangeability is a model assumption. MCMC convergence diagnostics are outside this "
        "closed-form analysis."),
    "INFORMATION_THEORY_REPORT.md": (
        "Information theory",
        "The lab measures entropy, conditional entropy, lag-one mutual information, finite-sample bias, "
        "Jensen–Shannon divergence, redundancy and permutation entropy with tie exclusions. "
        "Seeded independent and alternating binary controls distinguish chance binning effects from known dependence. "
        "Intervals describe the permutation null under exchangeability."),
    "RANDOMNESS_ANALYSIS_REPORT.md": (
        "Randomness and independence",
        "The established routines report runs, ACF, PACF, Ljung–Box, shuffled dependence, distribution stability and CUSUM "
        "diagnostics. A deterministic alternating control verifies its exact lag-one ACF and PACF. "
        "The tests characterize observed sequences. Provider security and forecasting claims require separate evidence."),
    "SPECTRAL_ANALYSIS_REPORT.md": (
        "Spectrum and chronology",
        "Hann and rectangular windows illustrate leakage sensitivity in a round-index periodogram. "
        "Lomb–Scargle estimates power on original, irregular wall-clock timestamps. Chronological research uses UTC "
        "storage and Istanbul calendar display. A known 16-round period verifies the independent frequency scale. "
        "An irregular-timestamp fixture independently checks the wall-clock peak."),
    "MONTE_CARLO_VERIFICATION.md": (
        "Monte Carlo",
        "SeedSequence defines independent trials. The experiment records confidence-interval coverage, false positive rate "
        "and power for a one-sample t-test with a configurable sample size and number of draws. "
        "The independent noncentral-t comparison and nominal null-rate checks passed. "
        "Monte Carlo checkpoints resume at the next incomplete trial batch. "
        "Synthetic IID, dependent, shifted and periodic controls are clearly identified."),
    "FORMULA_BUILDER_REPORT.md": (
        "Formula Builder",
        "The editor supports bounded parameter definitions and sliders, real/protected evaluation, function and derivative "
        "plots, numerical stability, domain and pole evidence, LaTeX rendering for supported notation, and local numeric "
        "minimization and cubic interpolation. It exports exact sample values. "
        "Archive versions share the existing formula catalog interface. "
        "Historical input uses an immutable development dataset selected by the user. "
        "A closed-form quadratic verifies the optimizer and cubic spline."),
    "EXPERIMENT_MANAGER_REPORT.md": (
        "Experiment Manager",
        "Scheduled drafts enter a persisted queue. Transactional claims use leases; pending work recovers from interrupted "
        "worker state. Monte Carlo retains completed batches. Expired, paused and cancelled state paths were exercised "
        "with local fixtures. Final results remain immutable. The desktop opens diagnostic charts and supports matched "
        "comparison and Markdown, HTML, JSON and CSV export. Other numerical work resumes at a calculation boundary."),
    "SCIENTIFIC_VERIFICATION_REPORT.md": (
        "Scientific verification",
        "Saved configurations, immutable input identities and full calculation receipts are checked during replay. "
        "Separate hand-derived and analytical references exercise the six study types. "
        "Two different kinds of evidence are recorded: reproducibility replay and independent numerical controls. "
        "A tampered archive digest failed and received a rejection receipt. "
        "[Nine reference comparisons](evidence/numerical-references.json)"),
    "REPRODUCIBILITY_REPORT.md": (
        "Reproducibility",
        "New V4 runs persist method and dataset versions, seed and full configuration, software fingerprint, dependency "
        "versions, timestamps, hardware identity, numerical results and immutable hashes. "
        "Legacy registered fits continue to use their existing fitted-state and preprocessing receipts where available. "
        "Historical missing parameters and discarded optimizer steps remain unavailable. "
        "Model and runtime changes can affect floating-point results."),
    "RESEARCH_PROTOCOL_STATUS.md": (
        "Preregistered protocol status",
        "The installed protocol SHA-256 is `b9edd4c5bc718c457f29b164b32070d854485f9786e2ec5954a324b1b7efa602`. "
        "The V4 development cutoff is exclusive at 27 November 2026 21:00 UTC, 28 November at midnight Istanbul. "
        "Both independent evaluation cohorts remain sealed. Preflight and preservation use counts and digest comparisons. "
        "The work supplies no independent forecasting evidence. "
        "[Protocol](STABILIZATION_RESEARCH_PROTOCOL.md)"),
    "AI_ASSISTANT_REPORT.md": (
        "Optional AI Assistant",
        "The optional connection supports a user-configured OpenAI-compatible base URL, model, timeout and context/output "
        "limits. The local fixture verified disabled operation and a successful request with a cited method. "
        "Context consists of registered method facts and selected numeric summaries and reference IDs from stored experiments. "
        "Local and remote service compatibility beyond the tested response schema depends on the configured provider."),
    "AI_SECURITY_REPORT.md": (
        "AI security",
        "External requests require explicit approval each time. TLS uses the verified platform defaults. Redirects are "
        "refused. The AI owns no commands or write interfaces. Credentials use Windows Credential Manager. "
        "Canary tests excluded credentials, arbitrary saved titles and local paths from the evidence sent to inference. "
        "An Authorization header is sent only to the selected endpoint. "
        "[AI tests](TEST_RESULTS.md)"),
    "RESOURCE_MANAGEMENT_REPORT.md": (
        "Resource management",
        "The Windows worker applies the selected numerical thread limit and checks available memory at job start. "
        "One experiment executes at a time. The health page samples process and browser metrics, storage, worker state, "
        "GUI heartbeat and supported NVIDIA telemetry. GPU execution itself is not selected by the new methods. "
        "Cache and GPU quotas are recorded as profile metadata. "
        "[CPU and GPU measurements](CPU_GPU_BENCHMARKS.csv)"),
    "BACKUP_RECOVERY_REPORT.md": (
        "Backup and recovery",
        "The SQLite online backup snapshots live WAL safely. The preflight retained a full capture copy that was read, "
        "restored and reopened independently with equal table counts. V4 supplies verified SHA-256 manifests, optional "
        "daily/weekly cadence and retention, and restores to a newly named database after digest verification. "
        "Capture and sidecar backups are independently consistent and record their own snapshot moments. "
        "[Preflight receipt](evidence/preflight.json)"),
    "OBSERVATION_RELIABILITY_REPORT.md": (
        "Observation and collector reliability",
        "V4 retains the Chrome extension and collector path and surfaces local observation summaries, disconnections, "
        "errors, observed counts, known gaps, uptime and responsiveness. Provider coverage during unobserved intervals "
        "remains indeterminate. Browser smoke and relay tests use isolated fixtures. Authorized real-provider stability "
        "requires a provider session."),
    "SECURITY_REPORT.md": (
        "Security review",
        "The candidate retains browser sandboxing and verified TLS settings. It uses a restricted expression AST, "
        "no-overwrite restore, immutable archive digests and optional AI controls. "
        "Qt's 26 November advisory lists CVE-2026-111497 for the bundled Qt WebEngine 6.11.3. A patched, compatible "
        "PySide Windows runtime was not verified. The available standalone PySide WebEngine wheel predates that advisory. "
        "OpenSSL lists 3.5.9 as its current compatible LTS release and November advisories remain documented. "
        "Desktop shortcut promotion is on hold. [Qt advisory](https://www.qt.io/blog/security-advisory-cve-2026-111497-qt-webengine) · "
        "[PySide wheel](https://pypi.org/project/PySide6-WebEngine/) · [OpenSSL release index](https://openssl-library.org/source/)"),
    "DEFERRED_REQUIREMENTS.md": (
        "Deferred project scope",
        "Kozmik Meteor, multi-game integration, native iOS, Android, PWA development, the mobile companion server, "
        "and mobile synchronization remain deferred. The existing companion source was checkpointed as received. "
        "Real-provider acquisition evidence and the preregistered prospective study are separate open conditions."),
    "REMAINING_LIMITATIONS.md": (
        "Remaining limitations",
        "The certified release remains pending native dependency remediation, V4 coverage expansion and separately "
        "authorized provider-session evidence. The quality audit uses the development cutoff. "
        "Symbolic tools cover a restricted grammar and bounded transformations. Some historical feature and mathematical "
        "provenance remains absent. Some visualization types, PDF export and enforced memory/cache quotas remain open. "
        "Only Monte Carlo resumes within a method; remaining methods restart their deterministic stage. "
        "The new engine uses CPU execution. Prospective scientific conclusions require untouched cohorts, preregistered "
        "evaluation and independent replication. See per-item dispositions in the traceability matrix."),
    "USER_GUIDE.md": (
        "User guide",
        "The release candidate is built as a Windows folder with `N_CRASH_RESEARCH_STUDIO_V4.exe` and its `_internal` "
        "runtime together. The executable has a visible fingerprint in the Studio header. "
        "The standard V3 shortcut still selects the audited V3 executable.\n\n"
        "In Data Intelligence, choose the development cutoff, run a quality audit and freeze a dataset. "
        "In Formula Builder, choose ordinary or protected arithmetic, set parameter bounds and evaluate an expression. "
        "Dataset evaluation uses the saved multipliers as the single input coordinate. "
        "In Experiment Manager, configure a method and select a saved dataset or synthetic generator. "
        "Create a draft or queue it, then inspect or export results. "
        "In Scientific Verification, reload the history, select a completed study and verify it. "
        "Keep AI disabled unless an inference endpoint is configured. "
        "In System Health, set resource and backup policies or restore to a newly named file."),
}
