"""Offline replay, integrity checks and independently calculated controls."""

from contextlib import closing
from dataclasses import fields
import json
from math import isclose, log2
from uuid import uuid4

from scipy.stats import nct, t

from .bayesian_bands import METHOD as BAYESIAN_BANDS, band_references, training_purge
from .datasets import DEVELOPMENT_END, load_dataset
from .extreme_values import METHOD as EXTREME_VALUES
from .historical_coverage import METHOD as HISTORICAL_COVERAGE
from .registry_eval import Configuration as RegistryConfiguration, METHOD as REGISTRY_METHOD
from .tail_uncertainty import METHOD as TAIL_UNCERTAINTY
from .temporal_ablation import METHOD as TEMPORAL_ABLATION
from .temporal_research import METHOD as TEMPORAL_RESEARCH
from .experiments import Configuration, _lease, _lookup, _transition, calculate, read, study_inputs
from .leakage import canonical
from .hierarchical_bayes_sampling import METHOD as HIERARCHY_SAMPLING
from .parametric_copula import METHOD as PARAMETRIC_COPULA
from .historical_regimes import METHOD as HISTORICAL_REGIMES
from .recurrence_study import METHOD as RECURRENCE
from .observation_likelihood import METHOD as OBSERVATION_LIKELIHOOD, SELECTION_METHOD
from .model_provenance import RUNTIME_PACKAGES, runtime_versions, software_identity, state_digest
from .power_study import independent_serial_controls, power_study
from .research_control import check_cancelled
from .research_data import microseconds
from .research_statistics import randomness_limitations
from .storage import connect, utc
from .statistical_references import (information_archive_references, posterior_references, predictive_count_references,
                                     randomness_diagnostics_references, wilson_references)
from .v4_math import SIMULATION_METHODS, compute, synthetic
from .v4_diagnostics import (distribution_fit_checks, information_repeatability, information_uncertainty,
                             observed_assumptions, predictive_count_checks, serial_dependence_check,
                             supplementary_references, uncertainty)
from .v4_store import initialize, transaction
from .v4_simulation import EXACT_SIMULATIONS, simulation_references


PROTOCOL_SHA256 = "b9edd4c5bc718c457f29b164b32070d854485f9786e2ec5954a324b1b7efa602"
VERSION = "v4-verification-2"

CHECK_DESCRIPTIONS = {
    "dataset_identity": "The replay cohort matches the archived cohort and fingerprint.",
    "configuration_identity": "The saved and replayed experiment configurations agree.",
    "reproduced_calculation": "The replayed calculation agrees with the saved result under its verification policy.",
    "exclusive_observation_cutoff": "Every development observation arrived before the exclusive cutoff.",
    "independent_references": "Independent numerical reference checks pass within their stated tolerances.",
    "bayesian_band_marginals": "Fixed-prior marginal count probabilities, intervals and observed count coverage match independent references.",
    "bayesian_band_hierarchy": "Training-only concentration weights and held-out mixture probabilities match independent references.",
    "extreme_value_references": "Tail membership, blocks, Hill estimates, L-moment fits and eligible intervals match independent references.",
    "tail_uncertainty_references": "Historical thresholds, complete session maxima, bootstrap fits and return levels match independent references.",
    "historical_coverage_references": "Frozen intervals, holdout coverage and within-session block draws match independent references.",
    "instrument_selection_references": "All eligible likelihood, AIC and BIC comparisons share the frozen observation instrument.",
    "instrument_likelihood_references": "Independent high-precision bin masses, fit scores and quantiles match the archived synthetic instrument.",
    "parametric_copula_references": "Independent ranks, radial tail integrals and within-session bounds match the archived fit.",
    "hierarchical_sampling_references": "Exact finite-mixture probabilities and independent sampled-chain diagnostics match the archive.",
    "temporal_recurrence_references": "Scalar recurrence, phase effects and local-level innovations match the frozen archive.",
    "historical_regime_references": "Independent window, distribution, resampling and detector references match the archive.",
    "distribution_fit_references": "Fit availability, fixed-location parameters, KS distances and AIC match independent references.",
    "positive_distribution_references": "The versioned Gamma and Weibull fits match independent profile, probability and model score references.",
    "log_student_t_references": "The fixed-degree log-Student-t fit matches independent probabilities, likelihood and optimizer references.",
    "log_gaussian_mixture_references": "The log-Gaussian mixture matches independent probabilities, likelihood and sequential optimizer references.",
    "distribution_rank_references": "Chronological Mann–Whitney and Kruskal–Wallis statistics and p-values match independent rank references.",
    "distribution_archive_references": "Archived distribution diagnostics and multiple-comparison adjustments match independent references.",
    "information_reference_estimates": "The five-bin information measures match the original saved estimates.",
    "information_archived_references": "Saved information estimates match independent counts and log ratios.",
    "posterior_predictive_count_references": "Exact predictive probabilities, moments and quantiles match independent mass reconstruction.",
    "archived_pacf": "The archived partial autocorrelations match independent Yule–Walker references.",
    "archived_change_point": "The archived CUSUM boundary, score and seeded probability match independent references.",
}


def verification_summary(result):
    checks = result.get("checks", {})
    assumptions = result.get("assumptions")
    scope = result.get("assumption_evidence", {})
    lines = ["Verification passed." if result["passed"] else "Verification rejected this result."]
    if scope.get("design"):
        lines.append(scope["design"])
    if assumptions:
        lines.extend(("", "Statistical assumptions", str(assumptions)))
    if scope.get("statistical_assumptions"):
        lines.append(scope["statistical_assumptions"])
    if serial := scope.get("serial_dependence"):
        labels = {"dependence_detected": "Serial correlation was detected at the measured lags.",
                  "inconclusive": "The serial correlation test was inconclusive.",
                  "unavailable": "The series lacked sufficient variation or observations for the serial correlation test."}
        lines.append(labels[serial["status"]])
    if information := result.get("information_repeatability"):
        labels = {"repeated_on_two_development_blocks": "Binned dependence repeated in two development blocks.",
                  "repetition_not_demonstrated": "The development blocks did not demonstrate repeatable binned dependence.",
                  "insufficient_variation_or_pairs": "The sample lacks sufficient variation or pairs for repeatability checks."}
        lines.append(labels[information["status"]])
        if information.get("scope"):
            lines.append(information["scope"])
    if estimates := result.get("information_uncertainty"):
        rows = estimates["binning_sensitivity"]
        lines.extend(("", "Information measures · finite-sample uncertainty and binning sensitivity",
                      f"{estimates['draws']} resamples at {', '.join(str(row['requested_bins']) for row in rows)} requested bins",
                      estimates["scope"]))
    if extended := result.get("information_archived_references", {}).get("extended_metrics"):
        lines.extend(("", "Versioned information measures · joint entropy, normalized mutual information, directed KL and sample entropy",
                      f"{extended['reference_checks']} independent checks · {'passed' if extended['passed'] else 'failed'}",
                      "Sample entropy has a 2,048-observation reference bound."))
    if battery := result.get("randomness_simulation"):
        lines.extend(("", f"Synthetic operating characteristics for {len(battery['curves'])} named tests",
                      f"{battery['repetitions_per_point']} trials per point · {battery['sample_size']} observations per trial",
                      battery["scope"]))
    if controls := result.get("randomness_serial_controls"):
        lines.extend(("", "Independent Gaussian and Laplace controls", controls["scope"]))
        for generator in controls["generators"]:
            lag_one = generator["tests"][0]
            lines.append(f"{generator['marginal']} lag-one rejection rates · independent "
                         f"{lag_one['iid_rejection']['rate']:.1%} · dependent {lag_one['dependent_rejection']['rate']:.1%}")
    if bands := result.get("bayesian_band_holdout"):
        lines.extend(("", f"Bayesian multiplier bands · {bands['fitting_observations']} training observations · "
                      f"{bands['holdout_observations']} holdout observations", bands["scope"]))
        if hierarchy := bands.get("hierarchical_prediction"):
            lines.extend(("Finite concentration hierarchy · exact Dirichlet–multinomial mixture", hierarchy["scope"]))
    for field in ("observations", "chronology_known", "maximum_start_gap_seconds", "lag_one_log_correlation"):
        if field in scope and scope[field] is not None:
            lines.append(f"{field.replace('_', ' ').capitalize()} · {scope[field]}")
    if checks:
        lines.extend(("", "Expected checks"))
        lines.extend(f"{'Passed' if observed else 'Failed'} · {CHECK_DESCRIPTIONS.get(key, key.replace('_', ' '))}"
                     for key, observed in checks.items())
    if result.get("failure"):
        lines.extend(("", result["failure"]))
    lines.extend(("", "Historical fit and independent controls do not establish future performance."))
    return "\n".join(lines)


def reference_checks():
    """Compare production methods to hand-derived or analytical values."""
    output = []

    def check(method, description, actual, expected, tolerance):
        output.append({"method": method, "check": description, "actual": actual, "reference": expected,
                       "absolute_tolerance": tolerance,
                       "passed": isclose(actual, expected, rel_tol=0, abs_tol=tolerance)})

    distribution = compute("distribution", list(range(1, 25)), draws=24)["findings"]
    check("distribution", "Mean of the integers 1–24", distribution["mean"], (1 + 24) / 2, 1e-12)
    check("distribution", "Standard deviation of the consecutive integer sample", distribution["std"],
          (24 * 25 / 12) ** .5, 1e-12)
    beta = compute("bayesian", (1, 2, 3, 4), prior=(2., 4.), draws=24)["findings"]
    check("bayesian", "Beta(4,6) conjugate mean", beta["priors"][0]["mean"], 4 / 10, 1e-12)
    sequence = [1., 2.] * 128
    info = compute("information", sequence, draws=24)["findings"]
    p = 128 / 255
    check("information", "Deterministic alternation carries the binary marginal entropy",
          info["mutual_information_bits"], -p * log2(p) - (1 - p) * log2(1 - p), 1e-12)
    random = compute("randomness", sequence, draws=24)["findings"]
    check("randomness", "Alternating lag-one centered products", random["acf"][0], -255 / 256, 1e-12)
    check("randomness", "Alternating lag-one null squared signal", random["pacf"][0], -255 / 256, 1e-12)
    wave = compute("spectral", synthetic("periodic", 0, 128))["findings"]
    check("spectral", "Seeded sinusoid with period sixteen", wave["round_index"]["peak_frequency"], 1 / 16, 1e-12)
    trial = compute("simulation", seed=72, size=64, draws=240)["findings"]
    cutoff = t.ppf(.975, 63)
    analytical = nct.cdf(-cutoff, 63, .35 * 8) + nct.sf(cutoff, 63, .35 * 8)
    check("simulation", "Two-sided one-sample t-test power under the noncentral t distribution",
          trial["power_at_shift_0_35"]["rate"], float(analytical), .10)
    check("simulation", "Nominal false-positive rate", trial["false_positive_rate"]["rate"], .05, .06)
    return output


def reproduction_differences(archive, configuration, dataset, runtime):
    """Record checked identities without publishing raw user configuration or rows."""
    differences = {}
    known_configuration = {field.name for config_type in (Configuration, RegistryConfiguration) for field in fields(config_type)}
    known_dataset = {"id", "count", "fingerprint", "research_cutoff", "kind", "synthetic", "seed", "date_range"}
    for kind, saved, rebuilt, known in (
        ("configuration", archive["configuration"], configuration, known_configuration),
        ("dataset", archive["dataset"], dataset, known_dataset),
    ):
        if saved != rebuilt:
            differences[kind] = {"archived_sha256": state_digest(saved), "replayed_sha256": state_digest(rebuilt),
                                 "changed_fields": sorted(name for name in known if saved.get(name) != rebuilt.get(name))}
    saved_packages, replayed_packages = archive["runtime"].get("packages"), runtime.get("packages")
    if isinstance(saved_packages, dict) and isinstance(replayed_packages, dict):
        changed = [name for name in RUNTIME_PACKAGES if saved_packages.get(name) != replayed_packages.get(name)]
        if changed:
            differences["packages"] = {"changed_names": changed, "archived_sha256": state_digest(saved_packages),
                                       "replayed_sha256": state_digest(replayed_packages)}
    return differences


def verify(path, identifier, *, cancel=None, research_plan=None):
    from .automatic_discovery import METHOD as DISCOVERY_METHOD
    from .research_plans import MAX_ATTEMPTS, BudgetExpired, attempts, owning_plan
    from time import perf_counter

    initialize(path)
    worker = uuid4().hex
    clock = perf_counter()
    with transaction(path) as db:
        row = _lookup(db, identifier)
        plan = owning_plan(db, identifier)
        if (plan and (research_plan != plan["plan"] or plan["state"] != "active")) or (research_plan and not plan):
            raise ValueError("Manage verification from the active Research Coordinator plan.")
        if plan and attempts(db, identifier, "verification pending") >= MAX_ATTEMPTS:
            raise ValueError("Independent verification attempt limit exhausted.")
        _transition(db, row, "verification pending", "Independent checks and deterministic replay requested.")
        db.execute("UPDATE v4_experiments SET owner=?,lease=? WHERE id=?", (worker, _lease(), identifier))
    outcome = {"version": VERSION, "experiment": identifier, "software": software_identity(),
               "runtime": runtime_versions(), "protocol_sha256": PROTOCOL_SHA256,
               "development_cutoff": DEVELOPMENT_END}
    try:
        check_cancelled(cancel)
        archive = read(path, identifier)
        result = archive["result"]
        outcome["result_sha256"] = archive["result_sha256"]
        if row["method"] == DISCOVERY_METHOD:
            from .discovery_archive import independent_review

            outcome.update(independent_review(path, archive, json.loads(row["config"]), cancel))
            return _save_receipt(path, identifier, worker, outcome)
        replay = calculate(path, row, cancel=cancel)
        outcome["assumptions"] = result["calculation"]["assumptions"]
        outcome["assumption_evidence"] = {"design": "Archived historical development cohort" if row["dataset"]
                                          else "Seeded synthetic control",
                                          "statistical_assumptions": "Declared model assumptions. Independent controls "
                                                                     "cannot establish them for historical observations."}
        calculations = (replay["calculation"], result["calculation"])
        input_receipts = None
        if row["method"] == REGISTRY_METHOD:
            from .registry_eval import reproduced_calculation

            def fitted_inputs(calculation):
                inputs = {}
                for candidate in calculation["findings"]["comparisons"].get("multiplier", {}).get("candidates", ()):
                    if "training_inputs" in candidate:
                        transformed = (candidate.get("convergence") or {}).get("optimization", {}).get("settings", {})
                        inputs[candidate["id"]] = (candidate["training_inputs"], transformed.get("transformed_fit_inputs"))
                return inputs

            saved_inputs = fitted_inputs(calculations[1])
            if saved_inputs:
                rebuilt_inputs = fitted_inputs(calculations[0])
                input_receipts = all(
                    key in rebuilt_inputs and rebuilt_inputs[key][0] == prepared
                    and (transformed is None or rebuilt_inputs[key][1] == transformed)
                    for key, (prepared, transformed) in saved_inputs.items()
                )
            reproduced = reproduced_calculation(calculations[1], calculations[0])
        else:
            reproduced = state_digest(calculations[0]) == state_digest(calculations[1])
        requested_configuration = json.loads(row["config"])
        outcome["checks"] = {"dataset_identity": replay["dataset"] == result["dataset"],
                             "configuration_identity": requested_configuration == result["configuration"],
                             "reproduced_calculation": reproduced}
        if input_receipts is not None:
            outcome["checks"]["fitted_input_receipts"] = input_receipts
        if row["dataset"]:
            manifest, observations = load_dataset(path, row["dataset"])
            cutoff = microseconds(manifest["research_cutoff"])
            outcome["checks"]["exclusive_observation_cutoff"] = all(
                item.start <= item.crash <= item.available < cutoff for item in observations)
            outcome["assumption_evidence"].update(observations=len(observations), cohort_cutoff=manifest["research_cutoff"])
            values = [item.multiplier for item in observations]
            outcome["assumption_evidence"].update(observed_assumptions(values, [item.start for item in observations]))
        if row["method"] not in (*SIMULATION_METHODS, REGISTRY_METHOD, OBSERVATION_LIKELIHOOD,
                                 HIERARCHY_SAMPLING, PARAMETRIC_COPULA, RECURRENCE, SELECTION_METHOD):
            configuration = Configuration(**json.loads(row["config"]))
            if not row["dataset"]:
                _, values, _ = study_inputs(path, row, configuration)
            outcome["assumption_evidence"]["serial_dependence"] = serial_dependence_check(values)
            if row["method"] == "randomness":
                tests = result["calculation"]["findings"]
                outcome["test_assumptions"] = randomness_limitations(tests)
                outcome["randomness_simulation"] = power_study(len(values), configuration.seed, full_family=True,
                                                               check=lambda: check_cancelled(cancel))
                outcome["randomness_serial_controls"] = independent_serial_controls(
                    len(values), configuration.seed, check=lambda: check_cancelled(cancel))
            if row["method"] == "information":
                findings = result["calculation"]["findings"]
                outcome["assumption_evidence"]["information_sampling"] = {
                    "adjacent_pairs": len(values) - 1, "bins": findings["bins"], "shuffle_draws": configuration.draws,
                    "permutation_p_resolution": 1 / (configuration.draws + 1),
                    "ordinal_ties_excluded": findings["ordinal_ties_excluded"],
                    "uncertainty_scope": "The shuffle interval describes the exchangeable null reference."}
                outcome["information_repeatability"] = information_repeatability(values, configuration.seed)
                estimates = information_uncertainty(values, configuration.seed, check=lambda: check_cancelled(cancel))
                estimates["dataset_fingerprint"] = result["dataset"]["fingerprint"]
                estimates["dataset_id"] = row["dataset"]
                outcome["information_uncertainty"] = estimates
                five_bins = next(row for row in estimates["binning_sensitivity"] if row["requested_bins"] == 5)
                outcome["checks"]["information_reference_estimates"] = all(
                    findings[name] is None if measure["estimate"] is None else
                    findings[name] is not None and isclose(measure["estimate"], findings[name], rel_tol=0., abs_tol=1e-12)
                    for name, measure in five_bins["measurements"].items())
        if row["method"] == REGISTRY_METHOD:
            from .registry_eval import references as registry_references

            references = registry_references(result["calculation"], observations, result["configuration"]["threshold"],
                                              lambda: check_cancelled(cancel), research=path)
        elif row["method"] == TEMPORAL_RESEARCH:
            from .temporal_research_references import references as temporal_research_references

            references = temporal_research_references(result["calculation"], observations,
                                                       requested_configuration["temporal_study"], cancel)
            outcome["checks"]["temporal_research_references"] = all(row["passed"] for row in references)
        elif row["method"] == TEMPORAL_ABLATION:
            from .temporal_ablation import references as temporal_references

            references = temporal_references(result["calculation"], observations, lambda: check_cancelled(cancel))
        elif row["method"] == HISTORICAL_COVERAGE:
            from .historical_coverage_references import reference

            references = reference(result["calculation"], observations, configuration, lambda: check_cancelled(cancel))
            outcome["checks"]["historical_coverage_references"] = all(item["passed"] for item in references)
        elif row["method"] == BAYESIAN_BANDS:
            from .bayesian_band_references import marginal_references

            findings = result["calculation"]["findings"]
            partition = result["dataset"].get("bayesian_band_partition", {})
            references = band_references(values, findings, training_purge(observations) if row["dataset"] else ())
            marginal, mixture = marginal_references(findings, configuration.band_hyperprior_version is not None,
                                                    lambda: check_cancelled(cancel))
            outcome["bayesian_band_marginal_references"] = marginal
            outcome["checks"]["bayesian_band_marginals"] = all(item["passed"] for item in marginal)
            if mixture:
                outcome["bayesian_band_hierarchy_references"] = mixture
                outcome["checks"]["bayesian_band_hierarchy"] = all(item["passed"] for item in mixture)
                outcome["hierarchical_uncertainty"] = uncertainty(result["calculation"], hierarchical=True)
            outcome["bayesian_band_holdout"] = {**findings, "dataset_fingerprint": result["dataset"]["fingerprint"],
                                               "partition": partition}
        elif row["method"] == TAIL_UNCERTAINTY:
            from .tail_uncertainty_references import reference

            references = reference(result["calculation"], observations, configuration, cancel)
            outcome["checks"]["tail_uncertainty_references"] = all(item["passed"] for item in references)
        elif row["method"] in (OBSERVATION_LIKELIHOOD, SELECTION_METHOD):
            from .observation_likelihood import instruments
            from .observation_likelihood_references import compare_references, reference

            instrument_config = Configuration(**requested_configuration)
            manifest, data = instruments(instrument_config.seed, instrument_config.synthetic_count)
            interpret = compare_references if row["method"] == SELECTION_METHOD else reference
            references = interpret(result["calculation"], data, cancel)
            criterion = "instrument_selection_references" if row["method"] == SELECTION_METHOD else "instrument_likelihood_references"
            outcome["checks"][criterion] = manifest == result["dataset"] and all(item["passed"] for item in references)
        elif row["method"] == PARAMETRIC_COPULA:
            from .parametric_copula import instruments
            from .parametric_copula_references import historical_reference_pairs, verify as copula_checks

            settings = Configuration(**requested_configuration)
            if row["dataset"] is None:
                expected, cases = instruments(settings.seed, settings.synthetic_count)
            else:
                expected, cases = manifest, historical_reference_pairs(observations)
            references = copula_checks(result["calculation"], cases, settings, cancel)
            outcome["checks"]["parametric_copula_references"] = expected == result["dataset"] and all(
                item["passed"] for item in references)
        elif row["method"] == HIERARCHY_SAMPLING:
            from .hierarchical_bayes_references import verify as hierarchy_checks
            from .hierarchical_bayes_sampling import instruments

            references = hierarchy_checks(result["calculation"], Configuration(**requested_configuration), cancel)
            outcome["checks"]["hierarchical_sampling_references"] = instruments() == result["dataset"] and all(
                item["passed"] for item in references)
        elif row["method"] == RECURRENCE:
            from .recurrence_references import historical_reference, verify as recurrence_checks
            from .recurrence_study import instruments

            settings = Configuration(**requested_configuration)
            if row["dataset"] is None:
                expected, cases = instruments(settings.seed, settings.synthetic_count, settings.size)
            else:
                expected, cases = manifest, historical_reference(observations)
            references = recurrence_checks(result["calculation"], cases, settings, cancel)
            outcome["checks"]["temporal_recurrence_references"] = expected == result["dataset"] and all(
                item["passed"] for item in references)
        elif row["method"] == HISTORICAL_REGIMES:
            from .regime_references import verify as regime_checks

            references = regime_checks(result["calculation"], observations, Configuration(**requested_configuration),
                                       manifest["research_cutoff"], cancel)
            outcome["checks"]["historical_regime_references"] = all(item["passed"] for item in references)
        elif row["method"] in EXACT_SIMULATIONS:
            references = simulation_references(row["method"], result["calculation"]["findings"])
        elif row["method"] == EXTREME_VALUES:
            from .extreme_references import extreme_references, return_diagnostic_references

            references = extreme_references(values, result["calculation"]["findings"], configuration.threshold,
                                            configuration.size, not row["dataset"] and configuration.synthetic == "iid",
                                            lambda: check_cancelled(cancel))
            references.extend(return_diagnostic_references(values, result["calculation"]["findings"],
                                                           configuration.tail_diagnostics_version is not None,
                                                           lambda: check_cancelled(cancel)))
            outcome["checks"]["extreme_value_references"] = all(item["passed"] for item in references)
        elif row["method"] in ("spectral", "distribution"):
            from .numerical_references import distribution_references, rank_references, spectral_references

            findings = result["calculation"]["findings"]
            check = lambda: check_cancelled(cancel)
            if row["method"] == "spectral":
                timestamps = [item.start for item in observations] if row["dataset"] else None
                references = spectral_references(values, timestamps, findings, check)
            else:
                from .statistical_references import distribution_archive_references

                references = distribution_references(values, findings, check)
                fits, fit_references = distribution_fit_checks(result["calculation"], values, configuration.seed, check)
                outcome["distribution_fit_checks"] = fits
                outcome["checks"]["distribution_fit_references"] = all(item["passed"] for item in fit_references)
                references.extend(fit_references)
                if configuration.distribution_fit_version is not None:
                    from .positive_distribution_references import distribution_references as positive_references

                    positive = positive_references(values, findings.get("extended_fits"), check)
                    outcome["checks"]["positive_distribution_references"] = all(item["passed"] for item in positive)
                    references.extend(positive)
                elif "extended_fits" in findings:
                    outcome["checks"]["positive_distribution_references"] = False
                if configuration.student_t_fit_version is not None:
                    from .student_distribution_references import reference

                    student_t = reference(values, findings.get("log_student_t_fit"), check)
                    outcome["checks"]["log_student_t_references"] = all(item["passed"] for item in student_t)
                    references.extend(student_t)
                elif "log_student_t_fit" in findings:
                    outcome["checks"]["log_student_t_references"] = False
                if configuration.gaussian_mixture_version is not None:
                    from .gaussian_mixture_references import reference

                    mixture = reference(values, findings.get("log_gaussian_mixture"), check)
                    outcome["checks"]["log_gaussian_mixture_references"] = all(item["passed"] for item in mixture)
                    references.extend(mixture)
                elif "log_gaussian_mixture" in findings:
                    outcome["checks"]["log_gaussian_mixture_references"] = False
                ranks, rank_checks = rank_references(values, findings.get("chronological_comparisons"), check)
                outcome["distribution_rank_checks"] = ranks
                outcome["checks"]["distribution_rank_references"] = all(item["passed"] for item in rank_checks)
                references.extend(rank_checks)
                statistics, statistical_checks = distribution_archive_references(
                    values, findings, ranks, configuration.seed, configuration.draws, check)
                outcome["distribution_statistical_checks"] = statistics
                outcome["checks"]["distribution_archive_references"] = all(item["passed"] for item in statistical_checks)
                references.extend(statistical_checks)
        else:
            references = [item for item in reference_checks() + supplementary_references() if item["method"] == row["method"]]
        if row["method"] in SIMULATION_METHODS:
            references.extend(wilson_references(result["calculation"]))
        elif row["method"] == "bayesian":
            references.extend(posterior_references(values, result["calculation"]["findings"], configuration,
                                                  lambda: check_cancelled(cancel)))
            predictive = predictive_count_checks(result["calculation"])
            count_rows = predictive_count_references(values, configuration, predictive, lambda: check_cancelled(cancel))
            outcome["posterior_predictive_checks"] = predictive
            outcome["checks"]["posterior_predictive_count_references"] = all(item["passed"] for item in count_rows)
            references.extend(count_rows)
        elif row["method"] == "randomness":
            evidence, serial, pacf, change = randomness_diagnostics_references(
                values, result["calculation"]["findings"], configuration, lambda: check_cancelled(cancel))
            outcome["randomness_diagnostic_checks"] = evidence
            outcome["checks"]["archived_pacf"] = all(row["passed"] for row in pacf)
            outcome["checks"]["archived_change_point"] = all(row["passed"] for row in change)
            references.extend((*serial, *pacf, *change))
        elif row["method"] == "information":
            evidence, information_rows = information_archive_references(
                values, result["calculation"]["findings"], configuration, lambda: check_cancelled(cancel))
            outcome["information_archived_references"] = evidence
            outcome["checks"]["information_archived_references"] = all(item["passed"] for item in information_rows)
            references.extend(information_rows)
        outcome["references"] = references
        outcome["uncertainty"] = uncertainty(result["calculation"])
        outcome["checks"]["independent_references"] = bool(references) and all(item["passed"] for item in references)
        outcome["same_runtime_packages"] = outcome["runtime"] == result["runtime"]
        differences = reproduction_differences(result, requested_configuration, replay["dataset"], outcome["runtime"])
        if differences:
            outcome["reproduction_differences"] = differences
        outcome["passed"] = all(outcome["checks"].values())
        if research_plan:
            check_cancelled(cancel)
    except BudgetExpired:
        outcome.update(passed=False, failure="Research plan independent verification time budget expired.")
    except (ArithmeticError, AttributeError, KeyError, TypeError, ValueError) as error:
        outcome.update(passed=False, failure=f"Invalid archived inputs or calculation ({type(error).__name__}).")
    except Exception:
        with transaction(path) as db:
            current = _lookup(db, identifier)
            if current["state"] == "verification pending" and current["owner"] == worker:
                _transition(db, current, "completed", "Verification interrupted. Run verification again.", release=True)
        raise
    if research_plan:
        outcome["elapsed_seconds"] = perf_counter() - clock
        with transaction(path) as db:
            plan = owning_plan(db, identifier)
            current = _lookup(db, identifier)
            if current["state"] == "verification pending" and current["owner"] == worker and plan["state"] != "active":
                _transition(db, current, "completed", "Plan interrupted independent verification. The calculation remains archived.",
                            release=True)
                return outcome | {"passed": False}
            return _save_locked(db, identifier, worker, outcome)
    return _save_receipt(path, identifier, worker, outcome)


def _save_receipt(path, identifier, worker, outcome):
    with transaction(path) as db:
        return _save_locked(db, identifier, worker, outcome)


def _save_locked(db, identifier, worker, outcome):
    current = _lookup(db, identifier)
    if current["state"] != "verification pending" or current["owner"] != worker:
        raise ValueError("The verification worker lease expired.")
    created = utc()
    db.execute("INSERT INTO v4_verifications VALUES (?,?,?,?)",
               (identifier, created, canonical(outcome), state_digest([created, outcome])))
    _transition(db, current, "verified" if outcome["passed"] else "rejected",
                "Verification receipt archived.", release=True)
    return outcome


def receipt(path, identifier):
    with closing(connect(path, read_only=True)) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] < 4:
            return None
        row = db.execute("SELECT created,payload,digest FROM v4_verifications WHERE experiment=?",
                         (identifier,)).fetchone()
        if row is None:
            return None
        outcome = json.loads(row["payload"])
        if state_digest([row["created"], outcome]) != row["digest"]:
            raise ValueError("The verification receipt failed its checksum.")
        return dict(outcome, created=row["created"], verification_sha256=row["digest"])
