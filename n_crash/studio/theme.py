"""Palette and Qt widget styling for Studio."""

from ..ui_theme import STYLE as WORKSPACE_STYLE

CANVAS = "#0B0F17"
RAIL = "#111827"
CARD = "#151D2B"
BORDER = "#263244"
BLUE = "#3B82F6"
GREEN = "#22C55E"
RED = "#EF4444"
AMBER = "#F59E0B"
TEXT = "#F8FAFC"
MUTED = "#94A3B8"

# Embedded research and capture controls share the Studio palette as well.
STUDIO_STYLE = WORKSPACE_STYLE
for old, new in {
    "#0e1420": CANVAS, "#e9edf6": TEXT, "#151f30": CARD, "#26354d": BORDER, "#a6b3c8": MUTED,
    "#111a28": RAIL, "#121c2b": RAIL, "#314158": BORDER, "#263449": BORDER,
    "#65e6c7": BLUE, "#76e6ca": BLUE, "#102823": "#070E1C", "#142936": "#13274A",
    "#295060": "#254673", "#75ecd0": BLUE, "#69dfc7": BLUE, "#1b2e40": "#192B49",
    "#a1f0df": "#BDDAFF", "#355267": "#2B5086", "#334963": BORDER, "#1d2c40": "#1C2940",
    "#a0f3df": "#78ABFF", "#9af0dd": "#93BDFF", "#254453": "#233C64", "#295c64": "#244B7C",
    "#77e8cb": "#61DD90", "#74ecd0": "#8DBBFF", "#72ebce": "#70E39A", "#17382f": "#153422",
    "#ffdda1": "#FFD386", "#ffb2bd": "#FFADB0", "#172234": "#151F30", "#1c293d": "#182235",
    "#2b3a52": BORDER, "#34435a": BORDER, "#111b2b": RAIL,
}.items():
    STUDIO_STYLE = STUDIO_STYLE.replace(old, new)

STUDIO_STYLE += """
QWidget#studioRail { background:#111827; border-right:1px solid #263244; }
QWidget#studioBrandRow { background:transparent; }
QWidget#studioBrandNames, QLabel { background:transparent; }
QLabel#studioBrandMark { color:#081525; background:#3B82F6; border-radius:9px; font-size:19px; font-weight:750; }
QLabel#studioBrand { background:transparent; font-size:17px; font-weight:750; }
QLabel#studioEdition { background:transparent; color:#94A3B8; font-size:11px; letter-spacing:2px; }
QFrame#studioTop { background:#0E1420; border-bottom:1px solid #263244; }
QLabel#studioClock { background:transparent; color:#CBD5E1; font-size:12px; }
QLabel#studioRoute { background:transparent; color:#94A3B8; }
QLabel#studioTitle { font-size:31px; font-weight:750; background:transparent; }
QLabel#studioPrimaryValue { font-size:42px; font-weight:750; background:transparent; }
QLabel#studioContext { font-size:12px; color:#B7C7DF; background:transparent; }
QLabel#studioExpression { font-family:Consolas; color:#BADEFF; background:transparent; }
QLabel#studioRailStatus { color:#94A3B8; background:transparent; }
QFrame[role="lead"] { background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #172F54,stop:1 #141E30); }
QListWidget#studioNavigation { background:transparent; border:0; outline:0; }
QListWidget#studioNavigation::item { color:#B8C5D8; padding:7px 9px; border-radius:7px; margin:2px 0; }
QListWidget#studioNavigation::item:selected { color:#F8FAFC; background:#213B64; }
QListWidget#studioNavigation::item:hover:!selected { background:#192439; }
QListWidget#formulaVisibility { background:#111827; border:1px solid #263244; border-radius:7px; }
QListWidget#formulaVisibility::item { padding:4px; }
QPushButton { padding:6px 11px; }
QToolButton { border:1px solid #263244; border-radius:7px; background:#151D2B; padding:4px; }
QToolButton:hover { border-color:#3B82F6; }
QDateEdit, QSpinBox { background:#111827; border:1px solid #263244; border-radius:7px; padding:6px 8px; }
QDateEdit:focus, QSpinBox:focus { border-color:#3B82F6; }
QSplitter::handle { background:#0B0F17; }
QSplitter::handle:hover { background:#263244; }
QHeaderView::section { padding:6px; }
QTableWidget::item { padding:3px 6px; }
QTableWidget::item:selected { color:#F8FAFC; }
QScrollArea { border:0; }
"""
