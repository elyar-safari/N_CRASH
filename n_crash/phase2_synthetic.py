"""Controlled outcomes and capture faults for verification fixtures."""

from dataclasses import replace

import numpy as np

from .leakage import audit_training
from .phase2_statistics import signal_report
from .replay import ReplayEvent, simulate
from .research_data import FEATURES, Round, make_features, split_indices
from .research_models import FITTING


def synthetic_report(seed, threshold):
    rng = np.random.default_rng(seed)
    cases = {
        "independent": rng.random(1200) < .5,
        "alternating": np.arange(1200) % 2 == 0,
        "shifted": rng.random(1200) < np.repeat([.30, .72], 600),
    }
    report = {}
    for name, values in cases.items():
        clean = [Round(str(i), i * 8_000_000, i * 8_000_000 + 1_000_000,
                       i * 8_000_000 + 2_000_000, threshold * 1.25 if high else 1., 1)
                 for i, high in enumerate(values)]
        events = [ReplayEvent(i, row.available, "fixture", "incoming", None) for i, row in enumerate(clean)]
        faulted = simulate(events, delay_every=11, delay_us=25_000_000,
                           drop_every=17, duplicate_every=13, outage=(400_000_000, 500_000_000))
        delivered = {}
        duplicates = 0
        for event in faulted:
            if event.kind != "message":
                continue
            if event.ordinal in delivered:
                duplicates += 1
            delivered.setdefault(event.ordinal, event.elapsed_us)
        rows = [replace(row, available=delivered[index]) for index, row in enumerate(clean) if index in delivered]
        matrix, times = make_features(rows, threshold)
        labels = np.asarray([row.multiplier >= threshold for row in rows])
        partitions, _ = split_indices(rows)
        inputs = dict(feature_names=FEATURES, allowed_features=FEATURES, fit_dependencies=FITTING)
        audit = audit_training(rows, times, partitions, **inputs)
        contamination = list(times)
        contamination[5] = rows[5].available
        future = audit_training(rows, contamination, partitions, **inputs)
        injected = dict(inputs, feature_names=(*FEATURES, "direct_outcome"))
        unregistered = audit_training(rows, times, partitions, **injected)
        signal = signal_report(matrix, labels, threshold, seed, draws=99)
        report[name] = {
            "generated": len(clean), "delivered_unique": len(rows), "duplicate_events": duplicates,
            "missing": len(clean) - len(rows),
            "delayed": sum(row.available - row.crash > 1_000_000 for row in rows),
            "rate_by_half": [float(values[:600].mean()), float(values[600:].mean())],
            "clean_audit_passed": audit["passed"],
            "future_leakage_rejected": not future["passed"], "contaminated_feature_rejected": not unregistered["passed"],
            "signal": signal["tests"]["observed"],
        }
    return report
