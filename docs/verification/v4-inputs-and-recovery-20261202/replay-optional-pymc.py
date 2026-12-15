from hashlib import sha256
import json
from importlib.metadata import version
from pathlib import Path
from statistics import median
import sys
from time import perf_counter

import numpy as np


base = Path("build/v4-engineering-next-20261203/pymc-evaluation")
observations, hits = 240, 80
values = np.array([2.5] * hits + [1.4] * (observations-hits), dtype="<f8")
fixture = sha256(values.tobytes()).hexdigest()

if sys.argv[1] == "analytic":
    from n_crash.v4_math import bayesian

    times = []
    for trial in range(25):
        begin = perf_counter()
        exact = bayesian(values, 2., 199, 42, (1., 1.))
        times.append(perf_counter()-begin)
    fitted = exact["priors"][0]
    receipt = {"observations": observations, "hits": hits, "fixture_sha256": fixture,
               "mean": fitted["mean"], "interval_95": fitted["credible_95"],
               "posterior": fitted["posterior"], "median_seconds": median(times[1:]),
               "scipy": version("scipy"), "repeat_count": len(times)-1}
    (base / "analytic.json").write_text(json.dumps(receipt, indent=2)+"\n", encoding="utf-8")
else:
    import_start = perf_counter()
    import arviz as az
    import pymc as pm

    import_elapsed = perf_counter() - import_start
    expected = json.loads((base / "analytic.json").read_bytes())
    assert expected["fixture_sha256"] == fixture
    with pm.Model() as model:
        probability = pm.Beta("p", alpha=1., beta=1.)
        pm.Binomial("hits", n=observations, p=probability, observed=hits)
        started = perf_counter()
        fitted = pm.sample(draws=1200, tune=600, chains=4, cores=1, random_seed=42, progressbar=False)
        elapsed = perf_counter() - started
    traced = fitted.posterior["p"].values
    interval = np.quantile(traced, [.025, .975])
    estimate = float(traced.mean())
    rhat = float(az.rhat(fitted, var_names=["p"])["p"])
    ess = float(az.ess(fitted, var_names=["p"])["p"])
    divergences = int(fitted.sample_stats["diverging"].values.sum())
    mean_delta = abs(estimate - expected["mean"])
    interval_delta = float(max(abs(interval - np.asarray(expected["interval_95"]))))
    passed = mean_delta <= .005 and interval_delta <= .012 and rhat < 1.02 and ess > 800 and divergences == 0
    wheels = json.loads((base / "wheels.json").read_bytes())["install"]
    result = {"scope": "Synthetic Beta(1,1) prior and 80 equally specified hits among 240 observations",
              "analytic": expected, "package_versions": {item["metadata"]["name"]: item["metadata"]["version"] for item in wheels},
              "pymc": pm.__version__, "chain_count": 4, "draws_per_chain": 1200, "tune_per_chain": 600,
              "seed": 42, "sampler": "PyMC NUTS", "cores": 1, "harness_fixture_sha256": fixture,
              "mean": estimate, "interval_95": interval.tolist(), "mean_absolute_difference": mean_delta,
              "maximum_interval_endpoint_difference": interval_delta, "r_hat": rhat, "bulk_effective_sample_size": ess,
              "divergences": divergences, "import_seconds": import_elapsed, "sample_seconds": elapsed,
              "isolated_site_bytes": sum(item.stat().st_size for item in (base / "site").rglob("*") if item.is_file()),
              "passed": passed, "dependency_decision": "Retain the analytical conjugate estimator in the Windows package."}
    (base / "receipt.json").write_text(json.dumps(result, indent=2)+"\n", encoding="utf-8")
    print(json.dumps(result), flush=True)
    assert passed
