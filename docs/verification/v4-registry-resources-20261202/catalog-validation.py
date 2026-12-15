from collections import Counter, defaultdict
from contextlib import closing
from hashlib import file_digest
import json
from pathlib import Path
import sqlite3
from time import perf_counter

from n_crash.datasets import load_dataset
from n_crash.formula_builder import Formula, Parameter
from n_crash.formula_registry import registry_records, save_user_formula
from n_crash.model_provenance import software_identity
from n_crash.registry_eval import Configuration, capability, evaluate

base = Path("build/v4-closeout-acceptance-20261202")
root = Path("build/v4-closeout-20261202/clock-catalog")
old_sidecar = root / "research.sqlite3"
sidecar = base / "immutable-catalog-sweep.sqlite3"
if sidecar.exists():
    raise FileExistsError(sidecar)
original = old_sidecar.resolve().as_uri() + "?mode=ro"
with closing(sqlite3.connect(original, uri=True)) as db, closing(sqlite3.connect(sidecar)) as target:
    db.backup(target)
receipt = json.loads((root / "receipt.json").read_bytes())
archive = receipt["fixture"]
save_user_formula(sidecar, Formula("Fixture lag offset", "x + a", parameters=(Parameter("a", 0., 1., .25),)))
def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream,"sha256").hexdigest()
before = digest(sidecar)
manifest, rounds = load_dataset(sidecar, archive)
groups = defaultdict(list)
for item in registry_records(sidecar):
    groups[capability(item)].append(item)
available = []
time = []
for kind, formulas in groups.items():
    if kind is None:
        continue
    for offset in range(0, len(formulas), 12):
        chosen = formulas[offset:offset+12]
        options=Configuration(tuple((r["key"],r["version"]) for r in chosen), threshold=2.2, seed=23)
        clock=perf_counter()
        experiment=evaluate(sidecar,manifest,rounds,options)
        rows={r["live_key"]:r for group in experiment["findings"]["comparisons"].values() for r in group["candidates"]}
        time.append({"kind":kind,"selection_count":len(chosen),"seconds":perf_counter()-clock})
        for item in chosen:
            row=rows[item["key"]]
            trace=row.get("holdout",{}).get("point_estimates",())
            available.append({"key":item["key"],"name":item["name"],"formula_version":item["version"],
                              "input_count":len(item["input_definitions"]),
                              "typed_settings":all(p.get("type") and (p.get("unit") or kind=="authored")
                                                   for p in item.get("parameter_settings", item["parameter_definitions"])),
                              "scored_rounds":sum(value is not None for value in trace),
                              "status":row["status"],"reason":row["reason"],
                              "fit_input_receipt":bool(row.get("training_inputs"))})
        print(kind,offset,Counter(row["scored_rounds"]>0 for row in available[-len(chosen):]),flush=True)
assert digest(sidecar)==before
assert len(available)==66 and all(row["typed_settings"] and row["scored_rounds"] for row in available)
result={"scope":"All supported definitions on a disposable eight-day immutable dataset",
        "source":software_identity(),"dataset":archive,"rounds":len(rounds),"source_was_unchanged":True,
        "available_definitions":len(available),"archive_only_definitions":len(groups.get(None,())),
        "scored_definitions":sum(row["scored_rounds"]>0 for row in available),"runs":time,"formulas":available}
(base/"catalog-validation.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
