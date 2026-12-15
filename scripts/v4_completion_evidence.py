"""Supplementary controls for the frozen completion candidate."""

import argparse
import ast
from pathlib import Path

import numpy as np
from scipy.stats import binomtest

from n_crash.v4_diagnostics import distribution_fit_checks
from n_crash.v4_math import distribution
from scripts.v4_audit import ROOT, write_csv, write_json


def calibration(output):
    rng = np.random.default_rng(301024)
    count = 48
    size = 80
    designs = {
        "lognormal": lambda: rng.lognormal(.6, .35, size),
        "exponential": lambda: rng.exponential(3., size),
        "pareto": lambda: 1.2 * (1. + rng.pareto(2.3, size)),
    }
    results = {}
    for name, draw in designs.items():
        probs = []
        for index in range(count):
            sample = draw()
            data = {"findings": distribution(sample, 454 + index, 20)}
            fitted = distribution_fit_checks(data, sample, 2100 + index)[name]
            if not fitted["parameters_match"]:
                raise ValueError(f"Independent MLE or CDF reference failed for {name}.")
            probs.append(fitted["goodness_of_fit"]["p_value"])
        rejected = sum(p <= .05 for p in probs)
        interval = binomtest(rejected, count).proportion_ci(confidence_level=.95)
        results[name] = {"trials": count, "size": size, "bootstrap_refits_per_trial": 99,
                         "nominal_alpha": .05, "rejected": rejected, "empirical_rejection": rejected / count,
                         "exact_binomial_95": [interval.low, interval.high], "p_values": probs,
                         "contains_nominal_rate": interval.low <= .05 <= interval.high}
    write_json(output / "distribution-calibration.json",
               {"controls_passed": all(row["contains_nominal_rate"] for row in results.values()),
                "seed": 301024, "families": results,
                "scope": "Synthetic continuous IID fixtures under the explicitly fixed-location families. "
                         "Application data has its own support and temporal validity constraints."})


PATHS = (
    ("Formula Laboratory", "formula_library.py", "Ridge, Bayesian Ridge, Huber and quantile",
     "Affine parameters, variables and response transform", "Effective estimator settings and available stopping evidence",
     "Bayesian likelihood history only. Native unconstrained successful reasons vary.", "Immutable native refit and raw holdout", "Legacy replay"),
    ("Formula Laboratory", "formula_library.py", "ARIMA and SARIMA", "Conditional coefficient and order state",
     "Least-squares tolerances, bounds, evaluation counts and costs", "Per-evaluation trace unavailable",
     "Known innovations and forced native limit", "Legacy replay"),
    ("Formula Laboratory", "formula_library.py", "Point HMM", "Transition, emission, initial probabilities and representatives",
     "Segment scope, configured EM tolerance, observed objective trace", "Native monitor diagnostics differ by backend",
     "Archived predictions and recorded parameter digest", "Legacy replay"),
    ("Formula Laboratory", "formula_library.py", "Lognormal and shifted exponential points", "Distribution parameters and point median",
     "Fixed-location analytical MLE receipt", "No iterative stop", "Immutable point restorer and distribution reference", "Legacy replay"),
    ("Formula Laboratory", "formula_library.py", "Markov, streak, robust rolling and simple features", "Bounded states and settings",
     "Direct empirical states and registered rules", "No iterative stop", "Registered reconstruction and formula tests", "Legacy replay where state exists"),
    ("Formula Laboratory", "formula_lab.py", "Threshold calibration", "Probability mapping saved with candidate",
     "Partial configuration and archive partition scope", "Versioned stopping receipt open",
     "Candidate metrics and calibration tested", "Legacy mapping reads"),
    ("Symbolic search", "formula_search.py", "Native, differential evolution and Optuna", "Tree, rank and fold coefficients saved",
     "Seed, proposals, scores, caps, workers and terminal status", "Backend objective history differs",
     "Immutable normal and cancelled controls", "Legacy ranking receipts remain readable"),
    ("Symbolic search", "formula_search.py", "gplearn and PySR", "Accepted external program and optional adapter diagnostics",
     "Worker config, time budget and process outcome", "PySR native objective sequence and stopping details limited",
     "Packaged gplearn; isolated PySR evidence inherited", "Legacy symbolic fallback"),
    ("Symbolic fit", "formula_library.py", "Protected robust affine", "Tree, intercept and slope",
     "Direct fitted receipt with protection frequency", "No iterative stop", "Independent held-out symbolic results", "Legacy replay"),
    ("Calendar and regime", "adaptive_time.py", "Spline Ridge and configured RBF plus white Gaussian process", "Knots, weights and kernel",
     "Effective transform and solver or fixed-kernel Cholesky receipt plus subset scope", "No iterative objective history for direct solve",
     "Independent spline basis and covariance solve", "Legacy replay"),
    ("Calendar and regime", "adaptive_time.py", "Markov switching", "Two-regime transition, slopes and variances",
     "Native BFGS settings, selected rows, likelihood and observed status", "Iteration count and trace unavailable",
     "Immutable replay and forced one-iteration stop", "Legacy replay"),
    ("Calendar and regime", "adaptive_time.py", "Linear variants and Kalman local level", "Ridge weights or Kalman prior and noise",
     "Shared Ridge receipts; direct Kalman configuration", "No iterative fit for Kalman",
     "Immutable method reconstruction", "Legacy replay"),
    ("Optional sequence benchmark", "sequence_models.py", "Categorical HMM and PyTorch Adam", "HMM tables and neural weights",
     "Configured EM or Adam state and stopping observations", "GPU device behavior scoped to measured hardware",
     "Probability replay including CPU and CUDA fixtures", "Legacy partial evidence"),
    ("Benchmark ensembles", "research_models.py", "Logistic, forests and external trees", "Fitted artifacts and preprocessing",
     "Solver settings, observations and tree budgets", "Optional providers differ in exposed logs",
     "Independent archived holdout reconstruction", "Legacy fit readers"),
    ("Benchmark diagnostics", "research_models.py", "Isotonic and Isolation Forest", "Calibration and diagnostic scoring evidence",
     "Some effective settings remain implicit", "Full optimizer and anomaly-state reconstruction open",
     "Existing end-to-end independent fixture", "Legacy score archives"),
    ("Phase 2", "phase2_models.py", "Logistic, adversarial Extra Trees and nested selection", "Classifier artifact and search trials",
     "Versioned completed, exhausted and cancelled receipts", "Fixed forest has no objective trace",
     "Immutable independent probabilities and AUC", "Legacy partial evidence"),
    ("Phase 2 interval calibration", "phase2_statistics.py", "Log-median split conformal and Wilson coverage",
     "Log medians, residual radii and reported coverage", "Direct median and bounded finite-sample quantile ranks",
     "Coverage calibration requires applicable exchangeability", "Independent and shifted synthetic controls",
     "Legacy interval summaries remain readable"),
    ("Calendar probability validation", "time_validation.py", "Ensembles and calendar-group probabilities", "Aggregate metrics and mapping",
     "Direct rules documented; complete stacker receipt open", "Full stopping and rollback evidence open",
     "Existing chronological benchmark", "Legacy result archives"),
    ("Context analysis", "round_context.py", "Median and histogram gradient boosting", "Quantile or frozen tree structures",
     "The fitter has settings; plan-level stopping binding still incomplete", "Objective and verified tree replay incomplete",
     "Context regression fixtures only", "Legacy plan state"),
    ("Context model", "context_model.py", "Group medians, smoothed rates and empirical blends",
     "Adjusted group rates and conditional point estimates", "Direct counts and shrinkage",
     "Older subgroup fit receipts have incomplete provenance", "Defined cutoff replay controls", "Legacy scores retained"),
    ("Feed model", "feed_model.py", "Signal aggregation and bounded historical shrinkage",
     "Per-group summaries and combined output", "Direct counting and empirical averaging",
     "Legacy provider-feature provenance varies", "Public event replay and verified feature tests", "Legacy forecasts retained"),
    ("Desktop reference formulas", "formula_forecast.py", "Historical and same-minute medians and fixed-bandwidth density",
     "Source event fingerprints and archived point values", "Empirical rules and fixed bandwidth",
     "No iterative stopping history", "Independent fitted-reference kernels", "Historical formula states remain readable"),
    ("Independent experiment", "v4_math.py", "Fixed-location positive distribution fitting", "Frozen parameters and KS distances",
     "Verification reconstructs MLE and fitted-state digest", "Refit-bootstrap bound of 5,000 values",
     "Analytical reference and null calibration", "Original calculation version unchanged"),
    ("Independent experiment", "v4_math.py", "Exact posterior and inference statistics", "Beta posterior, state references and diagnostics",
     "Analytical or bounded design and seed", "No MCMC; some prior assumptions require separate controls",
     "Analytical independent controls", "Original archives readable"),
    ("Diagnostics", "research_statistics.py", "Least-squares PACF, ranks and ordered tests", "Metrics and design parameters",
     "Direct linear algebra with some parameters implicit", "All-family numerical receipt inventory incomplete",
     "Known alternate sequence controls", "Legacy results readable"),
    ("Diagnostics", "temporal_diagnostics.py", "Optional PELT and spectral statistics", "Change candidates and summaries",
     "Configured model and min size in source", "Fitted search trajectory unavailable in archive",
     "Scoped stationarity, change-point and DFT controls", "Legacy results readable"),
    ("Formula Builder", "formula_builder.py", "Bounded scalar minimizer and spline preview", "Output, objective and sampled support",
     "Bounds and optimizer parameters in preview", "Replay-grade optimization receipt missing",
     "Manual derivative and reference tests", "Authored versions unchanged"),
    ("Compatibility estimators", "high_threshold.py", "Grouped probability baseline and feed estimators", "Bounded archived summaries",
     "Explicit empirical design in source", "Some early states and historical causal provenance unavailable",
     "Existing replay and integrity controls", "Preserved by version and original receipt"),
)


def inventory(output):
    fields = ("path", "source", "method", "fitted_state", "optimizer_and_stopping", "limitations",
              "independent_verification", "legacy_compatibility")
    write_csv(output / "OPTIMIZER_PATH_INVENTORY.csv", fields,
              [dict(zip(fields, row, strict=True)) for row in PATHS])
    names = {"fit", "least_squares", "lstsq", "minimize_scalar", "differential_evolution"}
    rows = []
    for file in sorted((ROOT / "n_crash").rglob("*.py")):
        tree = ast.parse(file.read_text(encoding="utf-8-sig"))
        for node in sorted((item for item in ast.walk(tree) if isinstance(item, ast.Call)), key=lambda item: item.lineno):
            target = node.func
            name = target.attr if isinstance(target, ast.Attribute) else target.id if isinstance(target, ast.Name) else None
            if name in names:
                rows.append({"source": file.relative_to(ROOT).as_posix(), "line": node.lineno, "call": name})
    documented = {row[1] for row in PATHS}
    missing = {Path(row["source"]).name for row in rows} - documented
    if missing:
        raise ValueError(f"Solver calls are missing inventory coverage in {sorted(missing)}.")
    write_csv(output / "OPTIMIZER_CALL_SITES.csv", ("source", "line", "call"), rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("task", choices=("calibration", "inventory"))
    args = parser.parse_args()
    {"calibration": calibration, "inventory": inventory}[args.task](args.output)
