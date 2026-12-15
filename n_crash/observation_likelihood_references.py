"""Multiprecision references for synthetic observation-model likelihood receipts."""

from collections import Counter
from math import isfinite

from .numerical_references import check
from .observation_likelihood import (JOINT_VERSION, LEFT_BIN, MAX_EVALUATIONS, MAX_JOINT_ITERATIONS, METHOD,
                                     MODELS, QUANTILES, RESOLUTION, RIGHT_BIN, SCORE_LIMIT, SETTINGS, SINGLE_GAUSSIAN, digest)
from .research_control import check_cancelled


def reference(calculation, data, cancel=None):
    import mpmath as mp

    records = []

    def require(name, condition):
        records.append(check(METHOD, name, int(bool(condition)), 1))

    def compare(name, actual, expected, tolerance):
        require(name, type(actual) in (int, float) and isfinite(actual) and abs(actual-float(expected)) <= tolerance)

    require("Versioned synthetic instrument", calculation["version"] == JOINT_VERSION)
    require("Frozen instrument row count", calculation["sample_size"] == sum(map(len, data.values())))
    with mp.workdps(55):
        def normal_tail(z):
            return mp.erfc(z / mp.sqrt(2)) / 2

        def student_tail(z):
            half = mp.betainc(mp.mpf("2.5"), mp.mpf(".5"), 0, 5/(5+z*z), regularized=True) / 2
            return half if z >= 0 else 1-half

        def parts(model, parameters):
            if model == MODELS[0]:
                mean, ln_scale = parameters
                return [(1, mean, mp.exp(ln_scale), student_tail)]
            if model == SINGLE_GAUSSIAN:
                mean, ln_scale = parameters
                return [(1, mean, mp.exp(ln_scale), normal_tail)]
            mean, gap, left, right, weight = parameters
            return [(weight, mean, mp.exp(left), normal_tail),
                    (1-weight, mean+gap, mp.exp(right), normal_tail)]

        edges = {code: mp.log(mp.mpf(code)/RESOLUTION) for code in range(LEFT_BIN, RIGHT_BIN+1)}

        def masses(model, parameters):
            result = []
            components = parts(model, parameters)
            for code in range(LEFT_BIN-1, RIGHT_BIN+1):
                check_cancelled(cancel)
                terms = []
                for weight, location, scale, tail in components:
                    lo = (edges[code]-location)/scale if code >= LEFT_BIN else -mp.inf
                    hi = (edges[code+1]-location)/scale if code < RIGHT_BIN else mp.inf
                    probability = tail(lo)-tail(hi) if lo >= 0 else tail(-hi)-tail(-lo)
                    terms.append(weight*probability)
                result.append(mp.fsum(terms))
            return result

        diagnostic = calculation.get("diagnostic_selection_fit", False)
        for model, rows in data.items():
            saved = calculation["findings"]["fits"][model]
            counts = Counter(rows)
            require(f"{model} input code fingerprint", saved["data_sha256"] == digest(rows)
                    and saved["sample_size"] == len(rows))
            if len(counts) < (6 if model == MODELS[1] else 3):
                require(f"{model} degenerate instrument codes", saved["status"] == "insufficient_distinct_instrument_codes")
                continue
            if diagnostic:
                optimization = saved["optimization"]
                settings = SETTINGS[model]
                attempts = optimization["attempts"]
                require(f"{model} diagnostic starts and constraints",
                        optimization["bounds"] == list(map(list, settings["bounds"]))
                        and optimization["iteration_budget"] == MAX_JOINT_ITERATIONS
                        and optimization["objective_call_budget"] == MAX_EVALUATIONS
                        and optimization["gradient_limit"] == SCORE_LIMIT
                        and [entry["initial"] for entry in attempts] == list(map(list, settings["starts"])))
                for index, entry in enumerate(attempts, 1):
                    stored, slopes, obj = entry["parameters"], entry["gradient"], entry["objective"]
                    finite = None not in (*stored, *slopes, obj)
                    interior = all(value is not None and lo+1e-5 < value < hi-1e-5
                                   for value, (lo, hi) in zip(stored, settings["bounds"], strict=True))
                    expected = []
                    if not finite:
                        expected.append("nonfinite_result")
                    if not entry["converged"]:
                        expected.append("backend_stopped")
                    if not interior:
                        expected.append("parameter_boundary")
                    if None in slopes or max(map(abs, slopes)) > SCORE_LIMIT:
                        expected.append("stationarity")
                    if entry["objective_calls"] > MAX_EVALUATIONS:
                        expected.append("objective_budget")
                    projection = entry["mixture_diagnostics"]
                    tag = f"{model} attempt {index}"
                    if finite and model == MODELS[1]:
                        location, gap, ln_a, ln_b, weight = map(mp.mpf, stored)
                        sig_a, sig_b = mp.exp(ln_a), mp.exp(ln_b)
                        effective = [mp.mpf(0), mp.mpf(0)]
                        for code, count in counts.items():
                            check_cancelled(cancel)
                            probabilities = []
                            for mean, scale, unit in ((location, sig_a, weight), (location+gap, sig_b, 1-weight)):
                                left = (edges[code]-mean)/scale if code >= LEFT_BIN else -mp.inf
                                right = (edges[code+1]-mean)/scale if code < RIGHT_BIN else mp.inf
                                probability = normal_tail(left)-normal_tail(right) if left >= 0 else (
                                    normal_tail(-right)-normal_tail(-left))
                                probabilities.append(unit*probability)
                            total = mp.fsum(probabilities)
                            for component, probability in enumerate(probabilities):
                                effective[component] += count * probability / total
                        separation = gap / mp.sqrt((sig_a*sig_a+sig_b*sig_b)/2)
                        minimum = max(5, 3*mp.mpf(len(rows))/100)
                        similar = separation < mp.mpf(".1") and abs(ln_a-ln_b) < mp.mpf(".1")
                        low_support = min(effective) < minimum
                        for component, count in enumerate(effective):
                            compare(f"{tag} effective component {component+1} count",
                                    projection["effective_counts"][component], count, 1e-8)
                        compare(f"{tag} standardized separation", projection["standardized_separation"], separation, 1e-12)
                        compare(f"{tag} allowed component support", projection["minimum_effective_count"], minimum, 1e-12)
                        compare(f"{tag} log-scale distance", projection["log_scale_distance"], abs(ln_a-ln_b), 1e-12)
                        require(f"{tag} component flags", projection["low_component_support"] == low_support
                                and projection["nearly_indistinguishable"] == similar)
                        if low_support:
                            expected.append("low_component_support")
                        if similar:
                            expected.append("nearly_indistinguishable_components")
                    else:
                        require(f"{tag} no mixture diagnostic expected", projection is None)
                    require(f"{tag} eligibility and stopping",
                            entry["interior"] == interior and entry["rejected_for"] == expected
                            and entry["eligible"] == (not expected)
                            and 0 <= entry["iterations"] <= MAX_JOINT_ITERATIONS and entry["objective_calls"] > 0)
            if saved["status"] != "fitted" and calculation.get("selection_fit"):
                optimization = saved.get("optimization", {})
                attempts = optimization.get("attempts", ())
                require(f"{model} recorded a non-interior or unconverged candidate",
                        saved["status"] == "no_verified_interior_fit"
                        and len(attempts) == len(SETTINGS[model]["starts"])
                        and not any(entry["eligible"] for entry in attempts)
                        and (diagnostic or not any(
                            entry["converged"] and entry["interior"] and entry["objective_calls"] <= MAX_EVALUATIONS
                            and max(map(abs, entry["gradient"])) <= SCORE_LIMIT for entry in attempts)))
                continue
            require(f"{model} interior fit verified", saved["status"] == "fitted")
            if saved["status"] != "fitted":
                continue
            params = list(map(mp.mpf, saved["parameters"]))
            k = len(SETTINGS[model]["bounds"])
            require(f"{model} parameter admissibility", len(params) == k and all(
                lo < value < hi for value, (lo, hi) in zip(params, SETTINGS[model]["bounds"], strict=True)))
            summary = saved["fitted"]
            reconstructed = parts(model, params)
            if model != MODELS[1]:
                (_, mean, scale, _), = reconstructed
                if model == MODELS[0]:
                    require(f"{model} fixed degrees of freedom", summary["degrees_of_freedom"] == 5)
                compare(f"{model} displayed location", summary["location"], mean, 1e-12)
                compare(f"{model} displayed scale", summary["scale"], scale, 1e-12)
            else:
                for index, (weight, mean, scale, _) in enumerate(reconstructed):
                    compare(f"{model} component {index+1} weight", summary["weights"][index], weight, 1e-12)
                    compare(f"{model} component {index+1} location", summary["locations"][index], mean, 1e-12)
                    compare(f"{model} component {index+1} scale", summary["scales"][index], scale, 1e-12)
            probabilities = masses(model, params)
            require(f"{model} finite positive bins including both tails", min(probabilities) > 0)
            require(f"{model} normalized observation model", abs(mp.fsum(probabilities)-1) < mp.mpf("1e-48"))

            def ll(probabilities):
                return mp.fsum(count * mp.log(probabilities[code-LEFT_BIN+1]) for code, count in counts.items())

            expected = ll(probabilities)
            compare(f"{model} independently reconstructed log likelihood", saved["log_likelihood"], expected, 2e-8)
            require(f"{model} estimated parameter count", saved["free_parameters"] == k)
            compare(f"{model} AIC", saved["aic"], 2*k-2*expected, 4e-8)
            compare(f"{model} BIC", saved["bic"], k*mp.log(len(rows))-2*expected, 4e-8)
            require(f"{model} registered probability quantiles", saved["quantile_probabilities"] == list(QUANTILES))
            for p, quantile in zip(QUANTILES, saved["fitted"]["quantiles"], strict=True):
                cdf = mp.fsum(w*tail((location-mp.log(quantile))/scale)
                              for w, location, scale, tail in parts(model, params))
                require(f"{model} CDF at {p:g} quantile", abs(cdf-p) <= 1e-10)
            opt = saved["optimization"]
            starts = SETTINGS[model]["starts"]
            attempts = opt["attempts"]
            require(f"{model} optimizer settings and budgets",
                    opt["bounds"] == list(map(list, SETTINGS[model]["bounds"]))
                    and opt["objective_call_budget"] == MAX_EVALUATIONS
                    and opt["iteration_budget"] == MAX_JOINT_ITERATIONS and opt["gradient_limit"] == SCORE_LIMIT
                    and len(attempts) == len(starts)
                    and all(row["initial"] == list(initial) and 0 <= row["iterations"] <= MAX_JOINT_ITERATIONS
                            and row["objective_calls"] > 0 for row, initial in zip(attempts, starts, strict=True)))
            accepted = [row for row in attempts if row["eligible"]]
            require(f"{model} selected from eligible attempts", accepted and
                    saved["parameters"] == min(accepted, key=lambda row: row["objective"])["parameters"]
                    and all(row["objective_calls"] <= MAX_EVALUATIONS and row["converged"] is True
                            and row["interior"] is True and max(map(abs, row["gradient"])) <= SCORE_LIMIT
                            for row in accepted))
            step = mp.mpf("0.000001")
            slopes = []
            for index in range(k):
                minus, plus = list(params), list(params)
                minus[index] -= step
                plus[index] += step
                slopes.append((ll(masses(model, plus))-ll(masses(model, minus)))/(2*step*len(rows)))
            require(f"{model} independent finite-difference stationarity", max(map(abs, slopes)) <= SCORE_LIMIT)
            if diagnostic:
                selected = min(accepted, key=lambda row: row["objective"])
                compare(f"{model} recorded objective", selected["objective"], -expected/len(rows), 2e-10)
                analytic = [mp.mpf(0) for _ in params]
                for code, count in counts.items():
                    component_values = []
                    for unit, location, scale, _ in reconstructed:
                        low = (edges[code]-location)/scale if code >= LEFT_BIN else -mp.inf
                        high = (edges[code+1]-location)/scale if code < RIGHT_BIN else mp.inf
                        def density(z):
                            if model == MODELS[0]:
                                return 8/(3*mp.pi*mp.sqrt(5))*(1+z*z/5)**-3
                            return mp.exp(-z*z/2)/mp.sqrt(2*mp.pi)
                        dl, dh = density(low), density(high)
                        dz = (dl-dh)/scale
                        ds = (low*dl if mp.isfinite(low) else 0) - (high*dh if mp.isfinite(high) else 0)
                        component_values.append((unit*dz, unit*ds))
                    (dz, ds), *other = component_values
                    derivative = [dz, ds]
                    mass = probabilities[code-LEFT_BIN+1]
                    if other:
                        (other_dz, other_ds), = other
                        weight = params[-1]
                        (_, a, sa, _), (_, b, sb, _) = reconstructed
                        lower = edges.get(code, -mp.inf)
                        upper = edges.get(code+1, mp.inf)
                        def bin_mass(center, scale):
                            lo, hi = (lower-center)/scale, (upper-center)/scale
                            return normal_tail(lo)-normal_tail(hi) if lo >= 0 else normal_tail(-hi)-normal_tail(-lo)
                        derivative = [dz+other_dz, other_dz, ds, other_ds, bin_mass(a, sa)-bin_mass(b, sb)]
                    for index, item in enumerate(derivative):
                        analytic[index] += count*item/(mass*len(rows))
                for index, (observed, slope) in enumerate(zip(selected["gradient"], slopes, strict=True)):
                    compare(f"{model} optimizer derivative {index+1}", observed, -slope, 4e-6)
                    compare(f"{model} analytical versus central derivative {index+1}", float(analytic[index]), slope, 1e-8)
    return records


def compare_references(calculation, data, cancel=None):
    from .observation_likelihood import CANDIDATES, DIAGNOSTIC_SELECTION_VERSION, SELECTION_METHOD, SELECTION_VERSION

    entries = []

    def require(name, passed):
        entries.append(check(SELECTION_METHOD, name, int(bool(passed)), 1))

    declared = calculation["findings"]
    require("Selection version, record count and families", calculation["version"] in (SELECTION_VERSION, DIAGNOSTIC_SELECTION_VERSION)
            and calculation["sample_size"] == sum(map(len, data.values()))
            and declared["registered_candidates"] == list(CANDIDATES)
            and set(declared["cases"]) == set(data))
    for case, rows in data.items():
        result = declared["cases"][case]
        fits = result["models"]
        require(f"{case} complete comparison", set(fits) == set(CANDIDATES))
        synthetic = {"version": JOINT_VERSION, "sample_size": len(CANDIDATES)*len(rows),
                     "findings": {"fits": fits}, "selection_fit": True,
                     "diagnostic_selection_fit": calculation["version"] == DIAGNOSTIC_SELECTION_VERSION}
        entries.extend(dict(row, check=f"{case} {row['check']}")
                       for row in reference(synthetic, dict.fromkeys(CANDIDATES, rows), cancel))
        eligible = {name: fits[name] for name in CANDIDATES if fits[name]["status"] == "fitted"}
        require(f"{case} eligible candidate count", result["eligible_count"] == len(eligible))
        for label in ("aic", "bic"):
            expected = sorted(eligible, key=lambda name: (eligible[name][label], name))
            require(f"{case} {label.upper()} ordering", result["ranking"][label] == expected)
            if expected:
                require(f"{case} {label.upper()} difference",
                        all(abs(fit["delta_"+label]-(fit[label]-eligible[expected[0]][label])) <= 1e-10
                            for fit in eligible.values()))
    return entries
