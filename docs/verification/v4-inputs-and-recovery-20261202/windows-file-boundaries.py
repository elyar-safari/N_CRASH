from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from unittest.mock import patch

from PySide6 import QtWidgets

from n_crash import benchmark_features, comparison_diagnostics, datasets, experiments, exporting, storage, v4_health, v4_reports
from n_crash.model_provenance import software_identity
from n_crash.registry_eval import matched
from n_crash.studio.comparison import FormulaComparison
from n_crash.studio.v4_widgets import export_target, write_data


build = Path("build/v4-closeout-acceptance-20261202")
assets = build / "packaged-acceptance"
snapshot = build / "packaged-acceptance-data/databases"
base = build / "file-boundary-20261203"


def load(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def main():
    base.mkdir()
    captured = snapshot / "capture.sqlite3"
    sidecar = snapshot / "capture.research-v4.sqlite3"
    capture = base / "capture-fixture.sqlite3"
    research = base / "research-fixture.sqlite3"
    for source, target in ((captured, capture), (sidecar, research)):
        with closing(storage.connect(source, read_only=True)) as existing, closing(sqlite3.connect(target)) as disposable:
            existing.backup(disposable)
    before = {path.name: digest(path) for path in (capture, research)}
    selected = load(assets / "interactive-registry.json")["job_id"]
    run = json.loads((assets / "benchmark-training-features.jsonl").read_text(encoding="utf-8").splitlines()[0])["run_id"]
    residual = load(assets / "registry-residual-diagnostics.json")
    record = experiments.read(research, selected)["result"]["calculation"]["findings"]["comparisons"]["multiplier"]
    app = QtWidgets.QApplication([])
    panel = FormulaComparison(lambda: None, lambda: None, lambda *args, **kwargs: None)
    panel.load(record, matched(record, "multiplier"))
    tested = {}

    def boundaries(key, suffix, action):
        target = base / f"{key}{suffix}"
        assert target.resolve().parent == base.resolve()
        action(target)
        assert target.is_file() and target.stat().st_size > 0
        checksum = digest(target)
        for destination, expected in ((target, FileExistsError), (base / f"{key}<invalid{suffix}", OSError)):
            try:
                action(destination)
            except expected:
                pass
            else:
                raise AssertionError(f"{key} accepted an existing or malformed destination")
        assert digest(target) == checksum
        tested[key] = {"new_file": True, "existing_target_unchanged": True, "malformed_name_rejected": True,
                       "output_sha256": checksum}

    try:
        for suffix in (".json", ".csv", ".parquet"):
            boundaries("messages-" + suffix[1:], suffix, lambda path: exporting.export(capture, path, ("",)*6))
        for suffix in (".json", ".csv", ".md", ".html", ".pdf"):
            boundaries("experiment-" + suffix[1:], suffix, lambda path: v4_reports.export(research, selected, path))
        for suffix in (".json", ".csv"):
            boundaries("workspace-" + suffix[1:], suffix,
                       lambda path: write_data(path, {"fixture": True}, columns=("observation",), rows=((2.5,),)))
        boundaries("formula-comparison", ".csv", panel.export_csv)
        boundaries("verified-residual", ".json",
                   lambda path: comparison_diagnostics.export_receipt(capture, path, residual, research=research))
        boundaries("ingress-normalization", ".jsonl", lambda path: datasets.export_ingress_receipts(capture, path))
        boundaries("fitted-feature-lineage", ".jsonl", lambda path: benchmark_features.export_training_features(capture, run, path))
        boundaries("legacy-backup", ".sqlite3", lambda path: storage.backup(capture, path))
        with patch.object(QtWidgets.QFileDialog, "getSaveFileName", return_value=(str((base / "draft-name").resolve()), "JSON (*.json)")):
            assert export_target(panel, "Test save", "report.json", "JSON (*.json)") == (base / "draft-name.json").resolve()
        with patch.object(QtWidgets.QFileDialog, "getSaveFileName", return_value=("", "")):
            assert export_target(panel, "Test cancel", "report.json", "JSON (*.json)") is None
        backups = base / "backups"
        first = v4_health.create_backup(backups, capture, research)
        second = v4_health.create_backup(backups, capture, research)
        assert first["id"] != second["id"] and v4_health.sha256(backups / first["id"] / "capture.sqlite3") == first["databases"]["capture"]["sha256"]
        for kind in ("capture", "research"):
            boundaries(f"restore-{kind}", ".sqlite3", lambda path: v4_health.restore(backups, first["id"], kind, path))
        for restore_id in ("../fixture", "invalid-backup-name"):
            try:
                v4_health.restore(backups, restore_id, "capture", base / "refused.sqlite3")
            except ValueError:
                pass
            else:
                raise AssertionError("Malformed managed backup identity was accepted")
        assert not (base / "refused.sqlite3").exists()
        assert before == {path.name: digest(path) for path in (capture, research)}
        report = {"build": software_identity(), "scope": "Disposable capture and sidecar copied from exact desktop fixtures",
                  "output_checks": tested, "workspace_dialog_suffix_and_cancel": True,
                  "separate_managed_backup_ids": True, "invalid_managed_backup_id_refused": True,
                  "immutable_inputs": before}
        (base / "receipt.json").write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")
        print(f"{len(tested)} write paths created a new output, refused overwrite and rejected a malformed Windows name.")
    finally:
        panel.close()
        app.processEvents()


if __name__ == "__main__":
    main()
