"""CSV and streaming Excel export for the current historical selection."""

import csv
from decimal import Decimal
import io
import json
from tempfile import TemporaryFile
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from .research_control import check_cancelled
from .round_comparison import SECOND, capture, matching_query, ordered_dates, records, selections

COLUMNS = ("Reference date", "Reference round ID", "Reference start (Istanbul)", "Comparison date",
           "Actual start (Istanbul)", "Difference (seconds)", "Round ID", "Final multiplier",
           "Stop (Istanbul)", "Duration (seconds)", "Crash receipt (Istanbul)", "Verification",
           "Match status", "Tolerance (seconds)", "Original start", "Original stop", "Original crash receipt",
           "Capture session", "Scope", "Comparison metadata", "Round occurrence ID", "Reference occurrence ID")
TYPES = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
SHEET = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"


def numeric_seconds(microseconds):
    return None if microseconds is None else Decimal(microseconds) / SECOND


def values(ref, metadata, entries, cancel):
    yield COLUMNS
    for index, entry in enumerate(entries):
        if index % 256 == 0:
            check_cancelled(cancel)
        row = entry["round"] or {}
        yield (metadata["reference_date"], (ref or {}).get("round_id"), (ref or {}).get("start"), entry["date"],
               row.get("start"), numeric_seconds(entry["difference_us"]), row.get("round_id"), row.get("multiplier"),
               row.get("stop"), numeric_seconds(row.get("duration_us")), row.get("received"), row.get("verification"),
               entry["status"], metadata["tolerance_seconds"], row.get("start_original"), row.get("stop_original"),
               row.get("received_original"), row.get("session_id"), row.get("scope"),
               json.dumps(metadata, separators=(",", ":")) if index == 0 else None,
               row.get("occurrence_id"), (ref or {}).get("occurrence_id"))


def write_csv(output, rows):
    stream = io.TextIOWrapper(output, encoding="utf-8-sig", newline="", write_through=True)
    try:
        csv.writer(stream).writerows(rows)
    finally:
        stream.detach()


def xlsx_row(row):
    return ("<row>" + "".join(
        f"<c><v>{value}</v></c>" if type(value) in (int, float, Decimal) else
        f'<c t="inlineStr"><is><t>{escape(str(value) if value is not None else "")}</t></is></c>'
        for value in row
    ) + "</row>").encode("utf-8")


def write_excel(output, rows):
    with ZipFile(output, "w", ZIP_DEFLATED) as book:
        book.writestr("[Content_Types].xml",
                      '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                      '<Default Extension="xml" ContentType="application/xml"/>'
                      '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                      '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                      "</Types>")
        book.writestr("_rels/.rels", f'<Relationships xmlns="{PACKAGE}"><Relationship Id="rId1" '
                      f'Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        book.writestr("xl/workbook.xml", f'<workbook xmlns="{SHEET}" xmlns:r="{REL}"><sheets>'
                      '<sheet name="Round comparison" sheetId="1" r:id="rId1"/></sheets></workbook>')
        book.writestr("xl/_rels/workbook.xml.rels", f'<Relationships xmlns="{PACKAGE}"><Relationship Id="rId1" '
                      f'Type="{REL}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        with book.open("xl/worksheets/sheet1.xml", "w", force_zip64=True) as sheet:
            sheet.write(f'<worksheet xmlns="{SHEET}"><sheetData>'.encode())
            for index, row in enumerate(rows):
                if index >= 1_048_576:
                    raise ValueError("This comparison exceeds Excel’s worksheet limit. Export to CSV or choose fewer dates.")
                sheet.write(xlsx_row(row))
            sheet.write(b"</sheetData></worksheet>")


def export(path, query, kind, *, as_of=None, cancel=None):
    """Return a seekable, disk-backed document owned by the caller."""
    query = matching_query(query)
    writer = {"csv": write_csv, "xlsx": write_excel}[kind]
    output = TemporaryFile(mode="w+b")
    try:
        with capture(path, as_of, cancel) as db:
            ref, days, metadata = selections(db, query)
            writer(output, values(ref, metadata, records(db, query, ref, ordered_dates(query, days)), cancel))
        output.seek(0)
        return output
    except BaseException:
        output.close()
        raise

