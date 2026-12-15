from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import sys
from threading import Event

import numpy as np
import pytest

from n_crash import automatic_discovery as discovery, pysr_source as source
from n_crash.formula_expression import evaluate, parse
from n_crash.research_control import ResearchCancelled
from n_crash.symbolic_reference import review


def worker_output(expression):
    return {"version": "1.5.9", "settings": dict(source.SETTINGS, random_state=42, timeout_in_seconds=10),
            "environment": {"julia": source.JULIA, "versions": source.VERSIONS, "offline": True,
                            "numpy": "2.1.0", "sympy": "1.14.0", "manifest_sha256": sha256(b"fixture").hexdigest()},
            "expressions": [expression], "diagnostics": {"equations": [{"complexity": 3, "loss": 0., "score": None}]}}


def test_result_is_bounded_and_filters_untrusted_fields(tmp_path):
    artifact = tmp_path / "result.json"
    output = worker_output("x * 2.5")
    output["diagnostics"]["private"] = "fixture-secret"
    output["environment"]["private"] = "fixture-secret"
    artifact.write_text(json.dumps(output))
    trees, evidence = source.result(artifact, 42, 10, ("x",))
    assert trees == [("mul", ("var", "x"), ("const", 2.5))]
    assert evidence["environment"]["offline"] and "fixture-secret" not in json.dumps(evidence)
    assert evidence["diagnostics"]["status"] == "worker_returned_backend_stop_unreported"
    artifact.write_bytes(b" " * 65537)
    with pytest.raises(ValueError, match="protocol limit"):
        source.result(artifact, 42, 10, ("x",))


@pytest.mark.parametrize("bad", ["__import__('os')", "x.__class__", "other * 2.5"])
def test_result_rejects_nonexecutable_expressions(tmp_path, bad):
    artifact = tmp_path / "result.json"
    artifact.write_text(json.dumps(worker_output(bad)))
    with pytest.raises(ValueError, match="grammar"):
        source.result(artifact, 42, 10, ("x",))


def test_managed_profile_is_validated_and_unavailable_for_history(tmp_path, monkeypatch):
    monkeypatch.setattr(source, "DATA", tmp_path)
    project = tmp_path / "project"
    project.mkdir()
    for name in ("Project.toml", "Manifest.toml"):
        (project / name).touch()
    julia = tmp_path / "julia.exe"
    julia.touch()
    profile = source.Profile(sys.executable, str(julia), str(project), str(tmp_path), (str(tmp_path),))
    assert source.load() == (None, None)
    if sys.platform == "win32":
        source.save(profile)
        assert source.load() == (profile.checked(), None)
        assert not discovery.backend_info("PySR", synthetic=False, managed=source.load())["available"]
    path = source.profile_path()
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(dict(asdict(profile), python="relative-python.exe")))
    assert source.load() == (None, "profile_invalid")
    result = discovery.execute(None, None, discovery.Configuration(engine="PySR"))["calculation"]["findings"]
    assert result["backend"]["status"] == "unavailable" and result["attempted"] == 0


def test_training_fit_independent_reference_rejects_optimizer_and_coefficient_changes():
    from n_crash.discovery_archive import independent_fit

    config = discovery.Configuration()
    _, columns, partitions, _, _ = discovery.prepare(None, None, config, lambda: None)
    candidate = discovery.candidate((("var", "x"),), partitions, columns)
    verified = independent_fit(candidate, partitions[0], columns, None)
    assert verified["passed"] and verified["rank"] == 2
    assert verified["training_rows"] == 132 and verified["maximum_estimate_delta"] < 1e-10
    candidate["fit"]["settings"]["effective_rcond"] = .05
    assert not independent_fit(candidate, partitions[0], columns, None)["checks"]["solver_settings"]
    candidate["coefficients"][0] += .1
    assert not independent_fit(candidate, partitions[0], columns, None)["checks"]["estimate_agreement"]


@pytest.mark.parametrize("expression,policy,guarded", [
    ("x * 2 + 5", "arithmetic", 0), ("1 / x", "division", 1),
    ("log(x) + cos(x)", "transcendental", 2),
    ("sqrt(x)", "transcendental", 1), ("x^2", "transcendental", 2),
    ("exp(x*20)", "transcendental", 2), ("max(x, min(0.5, abs(x)))", "arithmetic", 0),
])
def test_independent_precision_policy_and_mathematical_domain(expression, policy, guarded):
    design = np.array([[-2.], [0.], [.5], [1.5]])
    tree = parse(expression, ("x",))
    estimates, flags = evaluate(tree, design, ("x",))
    receipt = review(tree, ("x",), design, estimates, flags)
    assert receipt["passed"] and receipt["precision_policy"] == policy and receipt["domain_excluded"] == guarded
    invalid = estimates.copy()
    invalid[np.flatnonzero(~flags)[-1]] += 1e-4
    assert not review(tree, ("x",), design, invalid, flags)["passed"]
    stop = Event()
    stop.set()
    with pytest.raises(ResearchCancelled):
        review(tree, ("x",), design, estimates, flags, stop)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process tree and Job Object checks")
def test_source_started_only_after_job_gate_and_cleanup(tmp_path, monkeypatch):
    program = tmp_path / "worker.py"
    program.write_text("""
from pathlib import Path
import subprocess
import sys
import time
directory = Path(sys.argv[1])
while not (directory / 'start').exists():
    time.sleep(.02)
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
with open(sys.argv[0] + '.pid', 'w') as target:
    target.write(str(child.pid))
(Path(sys.argv[0] + '.scratch')).write_text(str(directory))
(directory / 'startup.json').write_text('{"code": "searching"}')
time.sleep(60)
""")
    import psutil

    monkeypatch.setattr(source, "entry_point", lambda: program)
    profile = source.Profile(sys.executable, sys.executable, str(tmp_path), str(tmp_path), (str(tmp_path),))
    receipt = {}
    matrix, target, columns = discovery.synthetic_fixture("linear", 42)
    before = sha256(matrix.tobytes() + target.tobytes()).hexdigest()
    stop = Event()

    def cancel_when_running(_progress, detail):
        if detail == "Searching with PySR":
            stop.set()

    def wait_for_child_exit():
        child = int(Path(str(program) + ".pid").read_text())
        try:
            psutil.Process(child).wait(timeout=5)
        except psutil.NoSuchProcess:
            pass
        assert not psutil.pid_exists(child)
        assert not Path(Path(str(program) + ".scratch").read_text()).exists()

    with pytest.raises(ResearchCancelled):
        source.search(profile, matrix, target, columns, 42, discovery.Control(8, cancel_when_running, stop), receipt)
    wait_for_child_exit()
    assert receipt["job_limit_applied"] and sha256(matrix.tobytes() + target.tobytes()).hexdigest() == before
    trees, _ = source.search(profile, matrix, target, columns, 42, discovery.Control(4, None, None), receipt)
    assert not trees and receipt["status"] == "time_limit"
    wait_for_child_exit()
