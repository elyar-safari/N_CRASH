"""Render a paginated experiment report from archived V4 results."""

from html import escape
from io import BytesIO
import json

from matplotlib import get_data_path
from pathlib import Path


def display_value(value):
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(", ", ": "))


def selected_fields(data, prefix=""):
    """Flatten metadata and compact summaries, leaving large series to the chart and data exports."""
    for key, value in data.items():
        name = f"{prefix} / {key.replace('_', ' ')}" if prefix else key.replace("_", " ")
        if isinstance(value, dict):
            yield from selected_fields(value, name)
        elif isinstance(value, list) and value and all(isinstance(item, dict) for item in value):
            for index, item in enumerate(value[:12], 1):
                yield from selected_fields(item, f"{name} {index}")
        else:
            content = display_value(value)
            if len(content) <= 360:
                yield name, content


def pdf_report(output):
    try:
        from reportlab.lib import colors
        from reportlab.lib.enums import TA_RIGHT
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.platypus import Image, LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle
    except ImportError as error:
        raise ValueError("PDF export requires a ReportLab installation.") from error

    from .v4_visuals import render_saved

    fonts = Path(get_data_path()) / "fonts" / "ttf"
    for name, file in (("StudioSans", "DejaVuSans.ttf"), ("StudioSansBold", "DejaVuSans-Bold.ttf")):
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, fonts / file))
    ink = colors.HexColor("#172640")
    quiet = colors.HexColor("#4A5B70")
    body = ParagraphStyle("Data", fontName="StudioSans", fontSize=9, leading=13, textColor=ink)
    field = ParagraphStyle("Field", parent=body, fontName="StudioSansBold")
    subtitle = ParagraphStyle("Studio", parent=field, fontSize=9, textColor=quiet, spaceAfter=10)
    title = ParagraphStyle("Title", parent=field, fontSize=21, leading=27, spaceAfter=13)
    section = ParagraphStyle("Section", parent=field, fontSize=12, leading=16, keepWithNext=True)
    section_cell = ParagraphStyle("SectionCell", parent=section, keepWithNext=False)
    foot = ParagraphStyle("Footer", parent=body, fontSize=8, textColor=quiet, alignment=TA_RIGHT)
    result, stream = output["result"], BytesIO()
    doc = SimpleDocTemplate(stream, pagesize=A4, leftMargin=46, rightMargin=46, topMargin=44, bottomMargin=47,
                            title=f"N_CRASH research report - {output['id']}", author="N_CRASH Research Studio")
    story = []

    def para(value, style=body):
        cleaned = "".join(character if ord(character) >= 32 or character in "\n\t" else " " for character in value)
        return Paragraph(escape(cleaned).replace("\n", "<br/>"), style)

    def details(heading, entries):
        grid = [[para(heading, section_cell), ""]]
        grid.extend([para(key, field), para(value)] for key, value in entries)
        if len(grid) == 1:
            grid.append([para("Status", field), para("No details were recorded.")])
        table = LongTable(grid, colWidths=(doc.width * .36, doc.width * .64), hAlign="LEFT", repeatRows=1,
                          spaceBefore=9, spaceAfter=6,
                          style=TableStyle([("SPAN", (0, 0), (1, 0)),
                                            ("BACKGROUND", (0, 0), (1, 0), colors.HexColor("#DBE7F4")),
                                            ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                            ("LEFTPADDING", (0, 0), (-1, -1), 8),
                                            ("TOPPADDING", (0, 0), (-1, -1), 4),
                                            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                                            ("ROWBACKGROUNDS", (0, 1), (-1, -1),
                                             (colors.HexColor("#F0F4F8"), colors.white))]))
        story.append(table)

    story.extend((para("N_CRASH RESEARCH STUDIO", subtitle), para(output["name"], title)))
    calc = result["calculation"]
    details("Experiment", (("Run ID", output["id"]), ("State", output["status"]),
                           ("Receipt SHA-256", output["result_sha256"]), ("Method", calc["method"]),
                           ("Assumptions", calc["assumptions"])))
    details("Dataset and cohort", selected_fields(result["dataset"]))
    chart = render_saved(calc)
    if chart:
        story.append(para("Result chart", section))
        story.append(Image(BytesIO(chart), width=doc.width * .92, height=doc.width * .92 * 3.1 / 6.6))
    details("Stored findings", selected_fields(calc["findings"]))
    if assumptions := output["summary"].get("test_assumptions"):
        details("Randomness test assumptions and limitations", selected_fields(assumptions))
    story += [Spacer(1, 7), para("The JSON export contains full-length arrays and detailed diagnostics.")]
    details("Configuration and reproducibility", selected_fields({
        "configuration": result["configuration"], "software": result["software"], "runtime": result["runtime"]}))
    details("Verification", selected_fields(output["verification"] or {}))

    def footer(canvas, template):
        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor("#CFD8E3"))
        canvas.line(template.leftMargin, 37, A4[0] - template.rightMargin, 37)
        mark = para(f"N_CRASH Research Studio | {template.page}", foot)
        mark.wrap(doc.width, 20)
        mark.drawOn(canvas, template.leftMargin, 20)
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return stream.getvalue()
