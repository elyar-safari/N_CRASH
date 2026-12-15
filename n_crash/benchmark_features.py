"""Link archived benchmark and Phase 2 training inputs to feature rows."""

from collections import Counter
from contextlib import closing
from hashlib import sha256
from itertools import islice

import numpy as np

from .datasets import DEVELOPMENT_END, research_cutoff
from .feature_store import VERSION, configuration, reference_rows
from .leakage import canonical
from .model_provenance import state_digest
from .research import BENCHMARK_VERSION, PHASE2_VERSION, decode_run
from .research_data import FEATURES, fingerprint, make_features, select_rounds, split_indices
from .storage import connect


RECEIPT_VERSION = "archived-training-features-1"
CACHE_FIELDS = ("available", "value", "evidence", "cutoff", "input_digest", "validation_status")


def training_receipt(rounds, matrix, indices, threshold, direct_fits, *, columns=tuple(FEATURES)):
    selected = [tuple(FEATURES).index(name) for name in columns]
    values = np.ascontiguousarray(matrix[np.ix_(indices, selected)], dtype="<f4")
    values[np.isnan(values)] = np.float32(np.nan)
    return {"version": RECEIPT_VERSION, "feature_schema": VERSION, "columns": list(columns),
            "precision": "little-endian binary32, row-major, canonical NaN", "threshold": float(threshold),
            "training_round_count": len(indices), "training_round_sha256": fingerprint(rounds[index] for index in indices),
            "direct_fits": {name: state_digest(fit) for name, fit in direct_fits.items()},
            "matrix_sha256": sha256(values.tobytes()).hexdigest()}


def training_evidence(db, identifier):
    header = db.execute("SELECT cutoff,model_version FROM research_runs WHERE id=?", (identifier,)).fetchone()
    if header is None or header["model_version"] not in ("offline-research-1", BENCHMARK_VERSION, PHASE2_VERSION):
        raise ValueError("Choose an archived benchmark or Phase 2 experiment.")
    phase2 = header["model_version"] == PHASE2_VERSION
    cutoff = research_cutoff(header["cutoff"])
    row = db.execute("SELECT * FROM research_runs WHERE id=?", (identifier,)).fetchone()
    archive = decode_run(row)
    dataset = archive["dataset"]
    summary = {"type": "fit_training", "run_id": identifier, "record_sha256": row["digest"],
               "model_version": header["model_version"],
               "dataset_sha256": dataset["sha256"], "cutoff": cutoff}
    fitted_inputs = archive.get("fitted_inputs", {})
    receipt = fitted_inputs.get("training_features")
    if receipt is None:
        if origin := archive.get("fixed_model_from"):
            return dict(summary, status="frozen_model_from_prior_run", training_run_id=origin), iter(())
        if phase2 and archive.get("artifact", {}).get("estimator") == "constant-v1":
            return dict(summary, status="constant_fit_without_features"), iter(())
        state = "archive_fit_not_completed" if archive.get("status") != "completed" else "legacy_feature_receipt_unavailable"
        return dict(summary, status=state), iter(())
    if (header["model_version"] == "offline-research-1" or not isinstance(receipt, dict)
            or archive.get("status") != "completed" or dataset["cutoff"] != header["cutoff"]
            or archive.get("fit_provenance", {}).get("fitted_inputs") != fitted_inputs):
        raise ValueError("The training feature receipt disagrees with the archived fit.")
    exclusive = dataset.get("cutoff_exclusive") is True
    if cutoff == DEVELOPMENT_END and not exclusive:
        raise ValueError("This legacy inclusive fit cannot be replayed at the exclusive development boundary.")
    settings = archive["configuration"]
    threshold = settings["threshold"] if phase2 else archive["threshold"]
    session = settings.get("recorded_session")
    _, profile = configuration(threshold, session)
    rounds, _ = select_rounds(db, cutoff, recorded_session=session, since=dataset.get("since", settings.get("since")),
                             cutoff_exclusive=exclusive)
    if phase2:
        rounds = rounds[-settings["max_rounds"]:]
    if len(rounds) != dataset["rounds"] or fingerprint(rounds) != dataset["sha256"]:
        raise ValueError("The original training cohort no longer matches the archive.")
    train = split_indices(rounds)[0]["train"]
    matrix, _ = make_features(rounds, threshold)
    names = receipt.get("direct_fits")
    states = archive.get("fitted_models", {})
    if not isinstance(names, dict) or not names or any(name not in states for name in names):
        raise ValueError("The archived training receipt lacks matching direct fitted states.")
    columns = archive["artifact"]["features"] if phase2 else tuple(FEATURES)
    if (not columns or len(set(columns)) != len(columns) or any(name not in FEATURES for name in columns)
            or (phase2 and set(names) != {"classifier", "classifier_solver"})):
        raise ValueError("The archived training feature selection is incompatible.")
    if (not train or training_receipt(rounds, matrix, train, threshold, {name: states[name] for name in names},
                                      columns=columns) != receipt
            or receipt["training_round_sha256"] != fitted_inputs.get("training_sha256")):
        raise ValueError("The reconstructed training features do not match the archived training receipt.")
    evidence = feature_links(db, profile, rounds, train, matrix, threshold, columns)
    return dict(summary, status="verified_training_design", feature_profile=profile, receipt=receipt), evidence


def feature_links(db, profile, rounds, train, matrix, threshold, fitted_columns):
    layout = {name: tuple(FEATURES).index(name) for name in fitted_columns}
    identities = {(rounds[index].session, rounds[index].identifier): index for index in train}
    reference = (row for row in reference_rows(rounds[:train[-1] + 1], threshold)
                 if row[:2] in identities and row[2] in layout)
    while batch := list(islice(reference, 128 * len(layout))):
        keys = list(dict.fromkeys(row[:2] for row in batch))
        requested = ",".join("(?,?)" for _ in keys)
        arguments = [item for key in keys for item in key]
        records = db.execute(f"""WITH requested(session, round) AS (VALUES {requested})
            SELECT f.session_id,f.round_id,f.name,f.available,f.value,f.evidence,f.cutoff,f.input_digest,
                   f.validation_status,f.id
            FROM requested q CROSS JOIN candidate_features f
            WHERE f.profile=? AND f.session_id=q.session AND f.round_id=q.round""", (*arguments, profile))
        cached = {tuple(row[:3]): tuple(row[3:]) for row in records}
        for row in batch:
            session, identifier, feature, available, value, _, cutoff, inputs, validation = row
            actual = matrix[identities[session, identifier], layout[feature]]
            if not (np.isnan(actual) if value is None else np.isclose(actual, value, rtol=1e-6, atol=1e-7)):
                raise ValueError("The independently reconstructed feature differs from the archived training matrix.")
            stored = cached.get(row[:3])
            conflicts = ([field for field, observed, expected in zip(CACHE_FIELDS, stored[:-1], row[3:], strict=True)
                          if observed != expected] if stored is not None else [])
            status = "cache_unavailable" if stored is None else "cache_mismatch" if conflicts else "linked"
            yield {"type": "feature", "session": session, "round_id": identifier, "feature": feature,
                   "cutoff": cutoff, "available": available, "expected_input_digest": inputs, "validation_status": validation,
                   "cache_row_id": stored[-1] if stored is not None else None, "status": status, "mismatches": conflicts}


def export_training_features(capture, identifier, target):
    with closing(connect(capture, read_only=True)) as db:
        db.execute("BEGIN")
        summary, rows = training_evidence(db, identifier)
        stream = target.open("x", encoding="utf-8", newline="\n")
        try:
            with stream:
                stream.write(canonical(summary) + "\n")
                counts = Counter()
                digest = sha256()
                for row in rows:
                    line = canonical(row) + "\n"
                    digest.update(line.encode("utf-8"))
                    stream.write(line)
                    counts[row["status"]] += 1
                stream.write(canonical({"type": "counts", "statuses": dict(counts),
                                        "features_sha256": digest.hexdigest()}) + "\n")
        except BaseException:
            target.unlink(missing_ok=True)
            raise
    return summary["status"]
