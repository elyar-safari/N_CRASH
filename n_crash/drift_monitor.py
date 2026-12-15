"""Detect sustained held-out calibration and scoring changes."""

import numpy as np

from .research_statistics import adjusted_pvalues


def drift_alerts(actual, probability, seed=42, *, draws=999):
    if len(actual) < 256:
        return {"status": "insufficient data", "minimum_holdout": 256}
    rng = np.random.default_rng(seed)
    residuals = actual.astype(float) - probability
    metrics = {"calibration_bias": (residuals, .02), "brier_loss": (residuals ** 2, .01)}
    tests = {}
    for name, (values, minimum) in metrics.items():
        windows = np.array_split(values, 4)
        blocks = [window[:len(window) // 8 * 8].reshape(-1, 8).mean(axis=1) for window in windows]
        reference = blocks[0]
        for index, current in enumerate(blocks[1:], 1):
            difference = float(current.mean() - reference.mean())
            observed = abs(difference) if name == "calibration_bias" else difference
            population = np.concatenate((reference, current))
            exceed = 0
            for _ in range(draws):
                order = rng.permutation(population)
                sample = order[len(reference):].mean() - order[:len(reference)].mean()
                exceed += (abs(sample) if name == "calibration_bias" else sample) >= observed - 1e-12
            tests[f"{name}_{index}"] = {"metric": name, "window": index, "rounds": len(windows[index]),
                                      "change": difference, "p": (1 + exceed) / (draws + 1),
                                      "minimum_change": minimum}
    adjusted = adjusted_pvalues({key: value["p"] for key, value in tests.items()})
    alerts = []
    for key, result in tests.items():
        result["holm_p"] = adjusted[key]
        change = abs(result["change"]) if result["metric"] == "calibration_bias" else result["change"]
        result["flagged"] = bool(change >= result["minimum_change"] and result["holm_p"] < .05)
        previous = tests.get(f'{result["metric"]}_{result["window"] - 1}')
        if (result["flagged"] and previous and previous["flagged"]
                and result["change"] * previous["change"] > 0 and result["metric"] not in alerts):
            alerts.append(result["metric"])
    return {"status": "evaluated", "alerts": alerts, "tests": tests, "draws": draws,
            "reference_window": "First chronological quarter of the holdout",
            "method": "Eight-round block permutation with Holm correction. Two successive flags trigger an alert."}
