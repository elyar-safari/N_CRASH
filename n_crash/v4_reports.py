"""Export actual saved experiment results as portable reports."""

import csv
from html import escape
import json
import re

from .experiments import read
from .export_io import open_export
from .research_statistics import randomness_limitations
from .v4_diagnostics import uncertainty
from .v4_math import METHODS

MARKDOWN_MARKUP = re.compile(r"[\\`*_{}\[\]<>()#+!|~]")


def _fields(value, path=()):
    if isinstance(value, dict):
        for name, child in value.items():
            yield from _fields(child, (*path, name))
    else:
        yield ".".join(path), json.dumps(value, ensure_ascii=False)


def compare(path, left, right):
    return compare_archives(read(path, left), read(path, right))


def compare_archives(first, second):
    if any(report["result"] is None for report in (first, second)):
        raise ValueError("Choose two experiments with archived results.")
    a, b = (report["result"] for report in (first, second))
    x, y = a["calculation"], b["calculation"]
    if (x["method"], x["version"], a["dataset"].get("fingerprint"), x["sample_size"]) != (
            y["method"], y["version"], b["dataset"].get("fingerprint"), y["sample_size"]):
        raise ValueError("Matched comparison requires the same method version and dataset.")
    return {"left": first["result_sha256"], "right": second["result_sha256"],
            "same_configuration": a["configuration"] == b["configuration"],
            "left_findings": x["findings"], "right_findings": y["findings"]}


def export(path, identifier, target, *, verification=None):
    report = read(path, identifier)
    if report["result"] is None:
        raise ValueError("Complete the experiment before exporting its results.")
    if verification is None:
        from .v4_verification import receipt

        verification = receipt(path, identifier)
    experiment = report["experiment"]
    calculation = report["result"]["calculation"]
    dataset = report["result"]["dataset"]
    output = {"id": identifier, "name": experiment["name"], "status": experiment["state"],
              "result_sha256": report["result_sha256"], "result": report["result"],
              "verification": verification,
              "summary": {"objective": report["result"]["configuration"].get("objective") or METHODS[calculation["method"]].title,
                          "cohort": dataset.get("kind"), "observations": calculation["sample_size"],
                          "quality": dataset.get("quality"), "method_version": calculation["version"],
                          "assumptions": calculation["assumptions"], "interval_estimates": uncertainty(calculation),
                          "limitations": "Retrospective or synthetic research. Historical association does not establish "
                                         "prospective predictive performance."}}
    if intervals := uncertainty(calculation, hierarchical=True):
        output["summary"]["hierarchical_interval_estimates"] = intervals
    if calculation["method"] == "randomness":
        output["summary"]["test_assumptions"] = randomness_limitations(calculation["findings"])
    suffix = target.suffix.lower()
    if suffix == ".json":
        with open_export(target, "x", encoding="utf-8") as stream:
            json.dump(output, stream, indent=2, ensure_ascii=False, allow_nan=False)
    elif suffix == ".csv":
        with open_export(target, "x", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(("Field", "JSON value"))
            writer.writerows(_fields(output))
    elif suffix in (".md", ".html"):
        encoded = json.dumps(output, indent=2, ensure_ascii=False, allow_nan=False)
        summary = output["summary"]
        sections = (("Research objective", summary["objective"]), ("Assumptions", summary["assumptions"]),
                    ("Limitations", summary["limitations"]))
        if suffix == ".md":
            objective = MARKDOWN_MARKUP.sub(lambda match: "\\" + match[0], summary["objective"])
            narrative = "".join(f"## {title}\n\n{body}\n\n"
                                for title, body in ((sections[0][0], objective), *sections[1:]))
            body = "# N_CRASH research report\n\n" + narrative + "## Archived evidence\n\n" + "".join(
                f"    {line}\n" for line in encoded.splitlines())
        else:
            narrative = "".join(f"<h2>{escape(title)}</h2><p>{escape(body)}</p>" for title, body in sections)
            body = ("<!doctype html><meta charset=utf-8><title>N_CRASH research report</title>"
                    "<h1>N_CRASH research report</h1>" + narrative + "<h2>Archived evidence</h2><pre>" + escape(encoded) + "</pre>")
        with open_export(target, "x", encoding="utf-8") as stream:
            stream.write(body)
    elif suffix == ".pdf":
        from .v4_pdf import pdf_report

        payload = pdf_report(output)
        with open_export(target, "xb") as stream:
            stream.write(payload)
    else:
        raise ValueError("Choose a Markdown, HTML, JSON, CSV or PDF destination.")
