"""Reconcile the built-in Formula Registry and advanced mathematics audit inventory."""
import argparse
from collections import Counter
import csv
from pathlib import Path

from n_crash.formula_registry import definitions, registry_record
from n_crash.registry_eval import capability
from n_crash.v4_math import METHODS


COLUMNS = ("area", "method", "key", "version", "implementation_status", "verification_status", "entry_point",
           "evidence", "remaining_scope")
EXPERIMENT_STATUS = {
    "automatic-discovery": ("Independent references for supported synthetic expressions", "Real-domain equivalence and coefficient references vary by grammar and backend."),
    "formula-registry": ("Independent, contract-specific fitted-state and holdout replay", "Reference coverage and numerical limits vary by family."),
    "temporal-feature-ablation": ("Independent archived holdout references", "Prospective validation and broader uncertainty remain separate."),
    "distribution": ("Independent descriptors ranks distribution likelihoods and probabilities", "Legacy fits are preserved. Gamma and Weibull use a versioned bounded profile. Rounding censoring Student-t and mixtures remain open."),
    "bayesian": ("Conjugate posterior, seeded checks and independently normalized exact predictive counts", "Hierarchical models and sampling diagnostics remain open."),
    "bayesian_bands": ("Independent chronological Dirichlet–multinomial references, exact fixed-prior marginals and discrete concentration mixture", "The concentration grid is fixed. Historical exchangeability and prospective coverage remain separate."),
    "information": ("Original archived estimates and versioned joint entropy, normalized mutual information, directed KL and sample entropy", "Sample entropy uses log multipliers and at most 2,048 observations. Binned measures retain finite-sample and exchangeability limits."),
    "randomness": ("Independent ACF, PACF, CUSUM, runs and Ljung–Box references", "Broader calibration under dependent sampling remains open."),
    "spectral": ("Direct DFT and wall-clock projection for archived spectra", "Chronological window comparison also has an independent peak and leakage reference."),
    "extreme-values": ("Strict exceedances, threshold sensitivity, complete-block GEV, Hill estimates and independent numerical checks", "Historical tails are descriptive. The conditional interval applies to the seeded IID Pareto design."),
    "simulation": ("Independent Wilson interval reference", "Generic simulated t-test trials use deterministic replay."),
    "simulation_binomial": ("Independent exact mass and Wilson interval reference", "Inference applies to the registered generating design."),
    "simulation_paired_sign": ("Independent exact mass and Wilson interval reference", "Inference applies to the registered generating design."),
}

# Method-level audit of the requested capability families beyond the Registry and job entry points.
# The recorded status is scoped explicitly for operations with multiple implementations.
FAMILIES = (
    ("Distributions", "Pareto", "Fully implemented", "Independently verified", "n_crash.v4_math:distribution", "Fixed location MLE, KS distance and AIC", "Independent support, quantiles and derived BIC pass. Rounding and censoring models remain open."),
    ("Distributions", "Generalized Pareto", "Fully implemented", "Independently verified", "n_crash.extreme_values:fit_extreme", "Strict excess-domain L-moment parameters, support, quantiles, KS and fitted likelihood", "Likelihood is evaluated at an L-moment fit. Rounding, censoring and likelihood-based model comparisons remain open."),
    ("Distributions", "Lognormal", "Fully implemented", "Independently verified", "n_crash.v4_math:distribution", "Fixed location MLE, KS distance and AIC", "Independent support, quantiles and derived BIC pass. Rounding and censoring models remain open."),
    ("Distributions", "Weibull", "Fully implemented", "Independently verified", "n_crash.positive_distributions:fit_profiled", "Zero-location shape profile support CDF fitted KS likelihood AIC and BIC", "Shape bracket 0.05 to 512. No rounding or censoring adjustment."),
    ("Distributions", "Gamma", "Fully implemented", "Independently verified", "n_crash.positive_distributions:fit_profiled", "Zero-location shape profile and independent incomplete Gamma probabilities", "Shape bracket 0.05 to 512. No rounding or censoring adjustment."),
    ("Distributions", "Exponential", "Fully implemented", "Independently verified", "n_crash.v4_math:distribution", "Fixed location MLE, KS distance and AIC", "Independent support, quantiles and derived BIC pass. Rounding and censoring models remain open."),
    ("Distributions", "Student-t", "Partially implemented", "Missing mathematical reference", "n_crash.v4_verification:reference_checks", "Student-t test/reference calculations", "No fitted retrospective Student-t distribution report."),
    ("Distributions", "Mixture distributions", "Partially implemented", "Missing mathematical reference", "n_crash.formula_library:fit_method", "Catalog mixture regression is separate from a distribution likelihood fit", "General finite probability-mixture fitting remains open."),
    ("Distributions", "Empirical cumulative distribution", "Fully implemented", "Independently verified", "n_crash.numerical_references:distribution_references", "Archived empirical counts, ties and coordinates", "Observation rounding remains visible in the empirical jumps."),
    ("Extreme value", "Block maxima and generalized extreme value", "Fully implemented", "Independently verified", "n_crash.extreme_values:tail_study", "Complete chronological blocks and independent bounded GEV L-moment fit", "Blocks represent retained observation counts. Endpoints and synthetic uncertainty remain sensitive to the block design."),
    ("Extreme value", "Peaks over threshold and tail uncertainty", "Partially implemented", "Independently verified", "n_crash.extreme_references:extreme_references", "Fixed threshold grid with strict exceedances and an exact conditional IID Pareto interval", "Real-series tail uncertainty remains unavailable under unresolved dependence and censoring."),
    ("Extreme value", "Hill tail index", "Fully implemented", "Independently verified", "n_crash.extreme_references:extreme_references", "5%, 10% and 20% Hill curve, tie counts and verified floors", "Fixed-threshold Pareto uncertainty has a separate estimand. Hill uncertainty under dependence remains open."),
    ("Bayesian", "Conjugate posterior, credible intervals and predictive checks", "Fully implemented", "Independently verified", "n_crash.statistical_references:posterior_references", "Threshold counts, Beta endpoints and seeded predictive evidence", "Closed forms require no chain convergence or effective sample size."),
    ("Bayesian", "Hierarchical Bayesian models", "Partially implemented", "Independently verified", "n_crash.bayesian_bands:hierarchical_counts", "Exact trained concentration weights and chronological predictive count mixture", "Finite symmetric concentration grid. Broader hierarchies and sampled-model diagnostics remain open."),
    ("Bayesian", "Adaptive posterior state and prior sensitivity", "Fully implemented", "Independently verified", "n_crash.registry_eval:references", "Frozen adaptive-date posterior, holdout uncertainty and fixed-prior sensitivity", "Hierarchical inference and sampled-chain diagnostics remain open."),
    ("Robust statistics", "Huber loss and scaling", "Fully implemented", "Independently verified", "n_crash.linear_fit_references:huber_objective", "Frozen objective scale bound and projected first derivatives", "The receipt reports the actual gradient and backend stopping. Broader influence and covariance remain open."),
    ("Robust statistics", "MAD, interquartile range and robust outlier counts", "Fully implemented", "Independently verified", "n_crash.statistical_references:distribution_archive_references", "Scalar median ranks and absolute deviations", "Flags are descriptive and cannot establish record corruption."),
    ("Robust statistics", "Trimmed and winsorized rolling statistics", "Fully implemented", "Independently verified", "n_crash.registry_rolling", "Frozen settings and causal holdout reconstruction", "No general contamination model is inferred."),
    ("Robust statistics", "Robust covariance and influence diagnostics", "Fully implemented", "Independently verified", "n_crash.robust_covariance:robust_reference", "Winsorized covariance and fixed-preprocessing delete-one influence on retained pairs", "Other multivariate estimators and confidence intervals remain outside this contract."),
    ("Information theory", "Shannon, conditional, joint entropy and mutual information", "Fully implemented", "Independently verified", "n_crash.v4_math:information", "Archived estimates and independent joint entropy exposed in the verification receipt", "Joint entropy is reconstructed from the consecutive-pair contingency."),
    ("Information theory", "Normalized mutual information and KL divergence", "Fully implemented", "Independently verified", "n_crash.statistical_references:extended_information_references", "Geometric normalization and directed KL with explicit disjoint support", "Uses the shared empirical grid and plug-in frequencies. No pseudocount or historical inference."),
    ("Information theory", "Jensen–Shannon and permutation entropy", "Fully implemented", "Independently verified", "n_crash.v4_math:information", "Chronological-half divergence and order-3 entropy excluding ties", "Ties are excluded and counts are verified. Scope remains order-3 on adjacent released values."),
    ("Information theory", "Sample entropy", "Fully implemented", "Independently verified", "n_crash.information_metrics:sample_entropy", "Exact unordered pair counts and independent direct matching", "Uses dimension two, log-scale Chebyshev radius of 0.2 population standard deviations and a 2,048-observation work bound."),
    ("Dependence", "Pearson, Spearman and Kendall dependence", "Partially implemented", "Independently verified", "n_crash.dependence_references:dependence_reference", "Matched covariance and scalar tied-rank and concordance checks", "Only Spearman has chronological resampling and Holm adjustment."),
    ("Dependence", "Distance correlation and copula distributions", "Partially implemented", "Independently verified", "n_crash.dependence_references:distance_squared_reference", "Biased distance correlation on up to 512 paired observations", "Copula fits and dependence-aware uncertainty remain open."),
    ("Dependence", "Conditional distributions and rank tests", "Fully implemented", "Independently verified", "n_crash.statistical_references:two_sample_references", "Chronological ranks, comparative ECDF and named multiplicity adjustments", "Historical groups are descriptive under unresolved serial dependence."),
    ("Dependence", "ACF and PACF", "Fully implemented", "Independently verified", "n_crash.sequence_references:pacf_references", "Direct lagged products and Levinson–Durbin", "Retrospective ordinal-round interpretation."),
    ("Temporal", "Fourier, PSD and chronological window comparison", "Fully implemented", "Independently verified", "n_crash.v4_diagnostics:spectral_leakage", "Experiment spectrum checks DFT bins and wall-clock projections", "Small cohorts use a direct DFT. Larger cohorts use all FFT bins after independent windowing."),
    ("Temporal", "Haar wavelet", "Partially implemented", "Independently verified", "n_crash.registry_lab_fixed", "Fixed causal Haar feature recipe for the registered model", "General wavelet decomposition diagnostics remain open."),
    ("Temporal", "Seasonal decomposition and recurrence analysis", "Partially implemented", "Missing mathematical reference", "n_crash.registry_rolling", "Calendar and seasonal model contracts", "No general registered seasonal decomposition or recurrence report."),
    ("Temporal", "Change-point and stationarity", "Fully implemented", "Independently verified", "n_crash.sequence_references:chronological_change_references", "CUSUM, ADF and KPSS checks on frozen cohorts in development source", "Limited local and asymptotic interpretation."),
    ("Temporal", "State-space diagnostics", "Partially implemented", "Independently verified", "n_crash.registry_level", "Frozen state and causal holdout replay for the registered method", "Broader residual calibration and numerical stress remain open."),
    ("Symbolic", "Native, gplearn and managed PySR", "Fully implemented", "Independently verified", "n_crash.automatic_discovery", "Accepted exact discovery, random controls and selected SymPy holdouts", "Additional rational and piecewise operator-equivalence evidence. Managed PySR remains synthetic."),
    ("Optimization", "Gradient descent, BFGS, L-BFGS-B and least squares", "Partially implemented", "Missing optimizer evidence", "n_crash.optimizer_evidence", "Selected archived estimator settings and stopping receipts", "Verify method-specific objective, gradients, stopping and degeneracy."),
    ("Optimization", "Newton, trust region, Ridge and constrained solvers", "Partially implemented", "Missing optimizer evidence", "n_crash.linear_fit_references:ridge_references", "Independent Polynomial Ridge fit and first-order residual. Other methods have selected solver receipts.", "Additional Newton trust-region and constrained-solver objective and failure evidence remains open."),
    ("Optimization", "Linear programming", "Unsupported", "Missing mathematical reference", "", "", "No registered generic linear programming research workflow."),
    ("Numerical precision", "Binary64 error, guarded operations and derivatives", "Partially implemented", "Missing numerical stability verification", "n_crash.formula_expression", "Domain exclusions and selected independent arithmetic tolerances", "Extend stress evidence for underflow, cancellation, singular or ill-conditioned systems and derivatives."),
    ("Uncertainty", "Bootstrap, credible and predictive intervals", "Partially implemented", "Independently verified", "n_crash.v4_diagnostics:uncertainty", "IID median bootstrap, Beta, Bayesian bands, Wilson and matched error intervals", "Broader non-IID, parameter and distribution intervals remain open."),
    ("Uncertainty", "Conformal and historical interval coverage", "Partially implemented", "Missing uncertainty verification", "n_crash.phase2_statistics:conformal_report", "Chronological conformity scores and held-out coverage", "Coverage guarantees under dependence require their own assumptions and validation."),
    ("Research integrity", "Betting amount, count, currency and association", "Externally blocked", "Missing mathematical reference", "n_crash.betting_activity:activity_report", "Zero qualified features in the audited development cohort", "Requires a documented and authorized provider field contract."),
)


def inventory():
    for item in definitions().values():
        record = registry_record(item)
        availability = record["research_availability"]
        if availability["typed_contract"]:
            implementation, verification = "Fully implemented", "Contract-specific independent replay"
            if availability["category"] == "Optional dependency unavailable":
                implementation = "Partially implemented"
            evidence = f"{capability(record)} evaluator with versioned historical contract. See contract audit by key."
            remaining = "Validation remains specific to the recorded fit, cohort and verification outcome."
        elif availability["category"] == "External evidence required":
            implementation, verification = "Externally blocked", "Missing mathematical reference"
            evidence, remaining = availability["category"], availability["explanation"]
        else:
            implementation, verification = "Unsupported", "Missing mathematical reference"
            evidence, remaining = availability["category"], availability["explanation"]
        yield ("Formula Registry", record["name"], record["key"], record["version"], implementation,
               verification, record["implementation"], evidence, remaining)
    for key, spec in METHODS.items():
        evidence, remaining = EXPERIMENT_STATUS[key]
        yield ("Experiment Manager", spec.title, key, "v4-math-1", "Fully implemented", "See evidence",
               "n_crash.v4_math:METHODS", evidence, remaining)
    for family, name, implementation, verification, source, evidence, remaining in FAMILIES:
        yield family, name, "", "", implementation, verification, source, evidence, remaining


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rows = list(inventory())
    with args.output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(COLUMNS)
        writer.writerows(rows)
    print(dict(Counter(row[0] for row in rows)))


if __name__ == "__main__":
    main()
