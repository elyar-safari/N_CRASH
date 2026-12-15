"""Independent scalar checks of archived spectra and distribution evidence."""

from bisect import bisect_left, bisect_right
from itertools import accumulate, combinations, groupby
from math import comb, cos, erfc, exp, expm1, fsum, isclose, isfinite, log, log1p, pi, sin, sqrt, tau, ulp
from statistics import median


def check(method, description, actual, expected, *, absolute=0., relative=0.):
    return {"method": method, "check": description, "actual": actual, "reference": expected,
            "absolute_tolerance": absolute, "relative_tolerance": relative,
            "passed": isclose(actual, expected, abs_tol=absolute, rel_tol=relative)}


def sample_positions(size):
    count = min(12, size)
    return tuple(i * (size - 1) // (count - 1) for i in range(count)) if count > 1 else tuple(range(count))


def distribution_references(values, findings, cancel):
    ordered = sorted(map(float, values))
    count = len(ordered)
    middle = median(ordered)
    mean = fsum(ordered) / count
    spread = sqrt(fsum((value - mean) ** 2 for value in ordered) / (count - 1))
    mad = median(abs(value - middle) for value in ordered)

    def compare(label, actual, expected, *, absolute=2e-12, relative=2e-13):
        return check("distribution", label, actual, expected, absolute=absolute, relative=relative)

    rows = [compare("Frozen cohort mean", findings["mean"], mean),
            compare("Frozen cohort sample standard deviation", findings["std"], spread),
            compare("Frozen cohort median", findings["median"], middle),
            compare("Frozen cohort median absolute deviation", findings["median_absolute_deviation"], mad)]
    for q, actual in zip((0, .1, .25, .5, .75, .9, .99, 1), findings["quantiles"], strict=True):
        position = q * (count - 1)
        lower = int(position)
        upper = min(lower + 1, count - 1)
        expected = ordered[lower] + (position - lower) * (ordered[upper] - ordered[lower])
        rows.append(compare(f"Frozen cohort quantile {q:g}", actual, expected))
    archived = findings["ecdf"]
    displayed_count = min(256, count)
    step = (count - 1) / (displayed_count - 1)
    displayed = [ordered[int(index * step)] for index in range(displayed_count - 1)] + [ordered[-1]]
    coordinates_match = archived["value"] == displayed
    rows.append(compare("Empirical CDF coordinates match the frozen sampled order statistics",
                        int(coordinates_match), 1, absolute=0., relative=0.))
    probabilities = [bisect_right(ordered, value) / count for value in archived["value"]]
    ecdf_passed = len(probabilities) == len(archived["probability"]) == displayed_count and all(
        isclose(actual, expected, abs_tol=1e-14, rel_tol=0.) for actual, expected in
        zip(archived["probability"], probabilities))
    rows.append(compare("Right-continuous empirical CDF at saved coordinates", int(ecdf_passed), 1, absolute=0., relative=0.))
    cancel()
    tail = findings["tail"]
    floor = ordered[-max(3, count // 10)]
    exceedances = ordered[bisect_left(ordered, floor):]
    rows.extend((compare("Upper-tail floor", tail["floor"], floor),
                 compare("Upper-tail count including ties", tail["n"], len(exceedances),
                         absolute=0., relative=0.)))
    log_excess = fsum(log(value / floor) for value in exceedances)
    if tail["pareto_index"] is None or log_excess == 0.:
        rows.append(compare("Pareto index availability", int(tail["pareto_index"] is not None), int(log_excess > 0.),
                            absolute=0., relative=0.))
    else:
        rows.append(compare("Upper-tail Pareto index", tail["pareto_index"], len(exceedances) / log_excess))
    return rows


def fixed_location_fit(name, ordered):
    """Fit a positive nonconstant cohort with location fixed at zero."""
    count = len(ordered)
    if name == "exponential":
        scale = fsum(ordered) / count
        parameters = (0., scale)
        cdf = (-expm1(-value / scale) for value in ordered)
        log_likelihood = -count * (log(scale) + 1.)
    else:
        floor = ordered[0]
        offsets = [log1p((value - floor) / floor) for value in ordered]
        total = fsum(offsets)
        if name == "pareto":
            shape = count / total
            parameters = (shape, 0., floor)
            cdf = (-expm1(-shape * offset) for offset in offsets)
            log_likelihood = count * (log(shape) - log(floor)) - (shape + 1.) * total
        elif name == "lognormal":
            center = total / count
            shape = sqrt(fsum((offset - center) ** 2 for offset in offsets) / count)
            log_scale = log(floor) + center
            parameters = (shape, 0., exp(log_scale))
            cdf = (.5 * erfc((center - offset) / (shape * sqrt(2.))) for offset in offsets)
            log_likelihood = -count * (log_scale + log(shape) + .5 * log(tau) + .5)
        else:
            raise ValueError("Unknown fixed-location distribution.")

    # Equal observations share the same modeled CDF. The outer ranks of each
    # tie then capture the full jump of the empirical CDF.
    ks_distance = max(max(probability - index / count, (index + 1) / count - probability)
                      for index, probability in enumerate(cdf))
    return parameters, ks_distance, log_likelihood


def doubled_midranks(values):
    """Return exact half-integer ranks in chronological order, scaled by two."""
    key = values.__getitem__
    ranks = [0] * len(values)
    offset = ties = tie_sum = 0
    for _, indices in groupby(sorted(range(len(values)), key=key), key=key):
        group = tuple(indices)
        width = len(group)
        for index in group:
            ranks[index] = 2 * offset + width + 1
        offset += width
        ties += width > 1
        tie_sum += width**3 - width
    return ranks, ties, tie_sum


def chronological_rank_sums(ranks, blocks):
    width, remainder = divmod(len(ranks), blocks)
    sizes = [width + (index < remainder) for index in range(blocks)]
    edges = (0, *accumulate(sizes))
    return sizes, [sum(ranks[start:end]) for start, end in zip(edges, edges[1:])]


def chi_square_three_tail(statistic):
    if statistic == 0.:
        return 1.
    # Half-integer incomplete gamma recurrence, evaluated on the log scale for the second term.
    return min(1., erfc(sqrt(statistic / 2)) + exp(.5 * log(2 * statistic / pi) - statistic / 2))


def rank_references(values, comparisons, cancel):
    """Independently verify the two archived chronological rank tests."""
    count = len(values)
    ranks, tie_groups, tie_sum = doubled_midranks(values)
    cancel()
    denominator = count**3 - count
    correction = (denominator - tie_sum) / denominator
    evidence = {"observations": count, "tie_groups": tie_groups, "tie_sum": tie_sum, "tie_correction": correction}
    names = ("Mann–Whitney", "Kruskal–Wallis")
    tests = comparisons if isinstance(comparisons, dict) else {}
    available = correction > 0.
    expected_names = set(names) if available else set()
    rows = [check("distribution", "Archived rank-test availability", int(isinstance(comparisons, dict)
                  and expected_names == set(names).intersection(tests)), 1)]
    if not available:
        return dict(evidence, status="constant_cohort"), rows

    def compare(name, field, label, expected, *, absolute=0., relative=0.):
        test = tests.get(name)
        actual = test.get(field) if isinstance(test, dict) else None
        if type(actual) not in (float, int) or not isfinite(actual):
            return check("distribution", f"{label} is finite", 0, 1)
        return check("distribution", label, actual, expected, absolute=absolute, relative=relative)

    mann, kruskal = names
    halves, half_ranks = chronological_rank_sums(ranks, 2)
    first, second = halves
    pairs = first * second
    u = (half_ranks[0] - first * (first + 1)) / 2
    biserial = 2 * u / pairs - 1
    variance = pairs * (count + 1) * correction / 12
    if not tie_groups and min(halves) <= 8:
        inclusive_rank_limit = int(min(u, pairs - u)) + first * (first + 1) // 2
        tail_count = sum(sum(group) <= inclusive_rank_limit for group in combinations(range(1, count + 1), first))
        mann_p = min(1., 2 * tail_count / comb(count, first))
        mann_method = "exact rank allocations"
    else:
        mann_p = min(1., erfc((abs(u - pairs / 2) - .5) / sqrt(2 * variance)))
        mann_method = "tie-corrected normal with continuity correction"
    cancel()

    quarters, quarter_ranks = chronological_rank_sums(ranks, 4)
    deviations = ((rank - size * (count + 1)) ** 2 / size for size, rank in zip(quarters, quarter_ranks, strict=True))
    raw_h = 3 * fsum(deviations) / (count * (count + 1))
    h = raw_h / correction
    kw_p = chi_square_three_tail(h)
    # The archived H subtracts two terms of order 3N. Allow for their rounding, amplified by ties.
    h_roundoff = 8 * ulp(3. * (count + 1)) / correction
    p_roundoff = max(chi_square_three_tail(max(0., h - h_roundoff)) - kw_p,
                     kw_p - chi_square_three_tail(h + h_roundoff), 1e-300)
    rows.extend((compare(mann, "statistic", "Mann–Whitney first-half U", u),
                 compare(mann, "rank_biserial", "Mann–Whitney rank-biserial", biserial, absolute=1e-14),
                 compare(mann, "p", "Mann–Whitney two-sided p-value", mann_p, absolute=1e-300, relative=1e-10),
                 compare(kruskal, "statistic", "Kruskal–Wallis tie-corrected H", h, absolute=h_roundoff, relative=2e-12),
                 compare(kruskal, "p", "Kruskal–Wallis p-value", kw_p, absolute=p_roundoff, relative=1e-10)))
    evidence.update(status="available",
                    mann_whitney={"group_sizes": halves, "statistic": u, "rank_biserial": biserial,
                                  "null_variance": variance, "p": mann_p, "p_method": mann_method},
                    kruskal_wallis={"group_sizes": quarters, "uncorrected_h": raw_h, "statistic": h,
                                    "degrees_of_freedom": 3, "p": kw_p})
    return evidence, rows


def density(weighted, index, energy):
    count = len(weighted)
    angles = tuple(tau * ((index * j) % count) / count for j in range(count))
    real = fsum(value * cos(angle) for value, angle in zip(weighted, angles, strict=True))
    imaginary = fsum(value * sin(angle) for value, angle in zip(weighted, angles, strict=True))
    factor = 1 if index == 0 or 2 * index == count else 2
    return factor * (real * real + imaginary * imaginary) / energy


def projection(values, seconds, frequency, energy):
    """Project centered values onto independently orthogonalized cosine and sine."""
    angles = [tau * frequency * time for time in seconds]
    a, b = tuple(map(cos, angles)), tuple(map(sin, angles))
    norm = fsum(x * x for x in a)
    if norm <= len(a) * 1e-14:
        return None
    overlap = fsum(x * y for x, y in zip(a, b, strict=True)) / norm
    orthogonal = [y - overlap * x for x, y in zip(a, b, strict=True)]
    second = fsum(x * x for x in orthogonal)
    if second <= len(a) * 1e-14:
        return None
    cosine = fsum(x * y for x, y in zip(a, values, strict=True))
    sine = fsum(x * y for x, y in zip(orthogonal, values, strict=True))
    return (cosine * cosine / norm + sine * sine / second) / energy


def spectral_references(values, timestamps, findings, cancel):
    count = len(values)
    logged = tuple(map(log, values))
    mean = fsum(logged) / count
    centered = tuple(value - mean for value in logged)
    varies = max(logged) > min(logged)
    window = [.5 * (1 - cos(tau * j / count)) for j in range(count)]
    hann = [value * weight for value, weight in zip(centered, window, strict=True)]
    window_energy = fsum(weight * weight for weight in window)
    round_index = findings["round_index"]
    frequencies = round_index["frequency"]
    bins = [round(value * count) for value in frequencies]
    peak = round_index["peak_frequency"]
    peak_index = None if peak is None else round(peak * count)

    def compare(label, actual, expected, *, absolute=0., relative=0.):
        return check("spectral", label, actual, expected, absolute=absolute, relative=relative)

    valid_grid = bool(bins and bins[0] == 0 and bins[-1] == count // 2
                      and bins == sorted(set(bins))
                      and all(isclose(value, index / count, abs_tol=1e-14, rel_tol=0.)
                              for value, index in zip(frequencies, bins, strict=True))
                      and (not varies and peak is None or varies and peak_index in bins[1:]
                           and isclose(peak, peak_index / count, abs_tol=1e-14, rel_tol=0.)))
    rows = [compare("One-sided DFT frequency grid, endpoints and peak coordinate", int(valid_grid), 1)]
    if len(bins) != len(round_index["hann_psd"]) or len(bins) != len(round_index["rectangular_psd"]):
        rows.append(compare("Archived spectrum dimensions", 0, 1))
        return rows
    positions = set(sample_positions(len(bins)))
    if peak_index in bins:
        positions.add(bins.index(peak_index))
    for i in sorted(positions):
        cancel()
        label = f"DFT bin {bins[i]}"
        for key, weighted, energy in (("hann_psd", hann, window_energy), ("rectangular_psd", centered, count)):
            estimate = density(weighted, bins[i], energy)
            rows.append(compare(f"{label} {key}", round_index[key][i], estimate, absolute=2e-11, relative=2e-9))
    if varies and len(bins) <= 65 and bins == list(range(count // 2 + 1)):
        maxima = [density(hann, index, window_energy) for index in bins[1:]]
        rows.append(compare("Independent strongest nonzero Hann bin within tolerance",
                            maxima[bins[1:].index(peak_index)] if peak_index in bins[1:] else -1., max(maxima),
                            absolute=2e-11, relative=2e-9))
    wall = findings.get("wall_clock")
    if timestamps is None:
        rows.append(compare("Wall-clock spectrum requires timestamps", int(wall is None), 1))
        return rows
    if wall is None:
        rows.append(compare("Wall-clock receipt for supplied timestamps", 0, 1))
        return rows
    seconds = [(stamp - timestamps[0]) / 1e6 for stamp in timestamps]
    elapsed = [(b - a) / 1e6 for a, b in zip(timestamps, timestamps[1:])]
    if any(interval <= 0 for interval in elapsed):
        rows.append(compare("Strict wall-clock domain", 0, 1))
        return rows
    interval = median(elapsed)
    rows.extend((compare("Median wall-clock interval", wall["median_interval_seconds"], interval, absolute=1e-10, relative=1e-13),
                 compare("Largest wall-clock gap", wall["maximum_gap_seconds"], max(elapsed), absolute=1e-10, relative=1e-13)))
    low, high = 1 / seconds[-1], .5 / interval
    grid, powers = wall.get("frequency", ()), wall.get("normalized_power", ())
    active = varies and high > low
    valid = (len(grid) == len(powers) == 256 and all(isclose(
        value, low + i * (high - low) / 255, abs_tol=1e-14, rel_tol=1e-12) for i, value in enumerate(grid))
        if active else not grid and not powers)
    rows.append(compare("Wall-clock search grid and availability", int(valid), 1))
    if active and valid:
        energy = fsum(value * value for value in centered)
        compared = 0
        for i in sample_positions(256):
            cancel()
            reference = projection(centered, seconds, grid[i], energy)
            if reference is not None and isfinite(reference):
                rows.append(compare(f"Independent sine-cosine projection at grid index {i}", powers[i], reference,
                                    absolute=2e-10, relative=1e-8))
                compared += 1
        rows.append(compare("Independent nondegenerate projection availability", int(compared > 0), 1))
    return rows
