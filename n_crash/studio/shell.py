"""The only desktop shell, routing feature workspaces and their tabs."""

from PySide6 import QtCore, QtGui, QtWidgets as Qt

from ..model_provenance import software_identity
from ..ui_theme import label
from .components import USER_ROLE, heading, scroll
from .theme import MUTED

ROUTES = {
    "Dashboard": (("Dashboard", ""),),
    "Browser": (("Built-in Browser", ""),),
    "Live Monitor": (("Round Tracker", "Completed rounds"), ("Formula Forecast", "Live forecasts"),
                     ("Live Monitor", "Feed events"), ("Protocol Explorer", "Protocol"),
                     ("Pre-Round Research", "Pre-round evidence")),
    "Formula Laboratory": (("Research Lab", ""),),
    "Formula Comparison": (("Formula Comparison", ""),),
    "Leaderboard": (("Leaderboard", ""),),
    "Temporal Analysis": (("Calendar", "Calendar"), ("Prediction Research", "Time research"),
                          ("Statistics", "Distribution")),
    "Database": (("Database Intelligence", "Inventory"), ("Provably-Fair Verifier", "Fairness evidence")),
    "Settings": (("Settings and Logs", ""),),
}
RESEARCH_ROUTES = {
    "Formula Builder": (("Formula Builder", ""),),
    "Data Intelligence": (("V4 Data Intelligence", ""),),
    "Experiment Manager": (("Experiment Manager", ""),),
    "Scientific Verification": (("Scientific Verification", ""),),
    "AI Assistant": (("AI Assistant", ""),),
    "System Health": (("System Health", ""),),
    "Research Coordinator": (("Research Coordinator", ""),),
}

V4_WORKSPACES = {
    "Dashboard": ((("Dashboard", ""),), ()),
    "Live Monitor": ((("Round Tracker", "Completed rounds"), ("Live Monitor", "Feed events"),
                      ("Built-in Browser", "Browser")), (("Protocol Explorer", "Protocol"),)),
    "Round History": ((("Database Intelligence", "Database"), ("Calendar", "Calendar"),
                       ("Historical Comparison", "Historical comparison"), ("Round Explorer", "Explorer"),
                       ("Round Comparison", "Same start time")), ()),
    "Mathematics": ((("Research Lab", "Laboratory"), ("Research Coordinator", "Research plans"),
                     ("Formula Comparison", "Formula comparison"), ("Experiment Manager", "Experiments"),
                     ("Time Research", "Time Research")),
                    (("V4 Data Intelligence", "Data quality"), ("Formula Builder", "Formula builder"),
                     ("Leaderboard", "Leaderboard"), ("Statistics", "Distribution"),
                     ("Prediction Research", "Time validation"), ("Pre-Round Research", "Pre-round evidence"),
                     ("Formula Forecast", "Legacy forecasts"), ("Round ID Research", "Round ID Research"))),
    "Codex AI": ((("AI Assistant", ""),), ()),
    "Verification": ((("Scientific Verification", "Scientific verification"),),
                     (("Provably-Fair Verifier", "Fairness evidence"),)),
    "Settings": ((("Settings and Logs", "Settings and logs"),), (("System Health", "System health"),)),
}

SCROLLED_PAGES = {
    "Dashboard", "Formula Forecast", "Database Intelligence", "Settings and Logs", "Calendar",
    "Historical Comparison", "Formula Builder", "V4 Data Intelligence", "Experiment Manager",
    "Scientific Verification", "AI Assistant", "System Health", "Research Coordinator",
}


ICONS = (
    (((2, 9), (8, 3), (14, 9)), ((4, 8), (4, 14), (12, 14), (12, 8))),
    (((2, 4), (14, 4), (14, 13), (2, 13), (2, 4), (2, 7), (14, 7)),),
    (((1, 8), (5, 8), (7, 4), (9, 12), (11, 8), (15, 8)),),
    (((6, 2), (10, 2)), ((7, 2), (7, 7), (3, 13), (13, 13), (9, 7), (9, 2)), ((6, 9), (10, 9))),
    (((2, 3), (2, 13), (14, 13)), ((4, 10), (7, 7), (10, 8), (14, 3)), ((4, 7), (7, 5), (10, 5))),
    (((2, 13), (14, 13)), ((4, 10), (4, 7)), ((8, 10), (8, 3)), ((12, 10), (12, 5))),
    (((3, 4), (13, 4), (13, 14), (3, 14), (3, 4), (3, 7), (13, 7)), ((6, 2), (6, 5)), ((10, 2), (10, 5))),
    (((3, 5), (5, 3), (11, 3), (13, 5), (13, 12), (11, 14), (5, 14), (3, 12), (3, 5), (5, 7),
      (11, 7), (13, 5)), ((3, 9), (5, 11), (11, 11), (13, 9))),
    (((2, 4), (14, 4)), ((2, 8), (14, 8)), ((2, 12), (14, 12)),
     ((5, 2), (5, 6)), ((10, 6), (10, 10)), ((6, 10), (6, 14))),
)
V4_ICONS = (
    ICONS[0], ICONS[2], ICONS[7], ICONS[3],
    (((2, 4), (6, 8), (2, 12)), ((8, 12), (14, 12))),
    (((2, 8), (6, 12), (14, 4)),), ICONS[8],
)


def icon(strokes):
    pixmap = QtGui.QPixmap(32, 32)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(QtCore.Qt.GlobalColor.transparent)
    with QtGui.QPainter(pixmap) as painter:
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setPen(QtGui.QPen(QtGui.QColor(MUTED), 1.25, QtCore.Qt.PenStyle.SolidLine,
                                 QtCore.Qt.PenCapStyle.RoundCap, QtCore.Qt.PenJoinStyle.RoundJoin))
        for stroke in strokes:
            painter.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in stroke]))
    return QtGui.QIcon(pixmap)


class StudioShell(Qt.QWidget):
    changed = QtCore.Signal(str)

    def __init__(self, *, v4=False):
        super().__init__()
        self.pages, self.routes, self.groups, self.surfaces, self.titles = {}, {}, {}, {}, {}
        self.collapsed = False
        self.previous_page = None
        body = Qt.QHBoxLayout(self)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.rail = Qt.QWidget()
        self.rail.setObjectName("studioRail")
        self.rail.setFixedWidth(207)
        side = Qt.QVBoxLayout(self.rail)
        side.setContentsMargins(12, 17, 12, 14)
        side.setSpacing(15)
        brand_row = Qt.QWidget()
        brand_row.setObjectName("studioBrandRow")
        brand = Qt.QHBoxLayout(brand_row)
        brand.setContentsMargins(3, 0, 0, 0)
        badge = label("N")
        badge.setObjectName("studioBrandMark")
        badge.setFixedSize(34, 34)
        badge.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        brand.addWidget(badge)
        self.brand_names = Qt.QWidget()
        self.brand_names.setObjectName("studioBrandNames")
        names = Qt.QVBoxLayout(self.brand_names)
        names.setContentsMargins(2, 0, 0, 0)
        names.setSpacing(0)
        for value, key in (("N_CRASH", "studioBrand"), ("RESEARCH STUDIO V4.2" if v4 else "STUDIO V3", "studioEdition")):
            mark = label(value)
            mark.setObjectName(key)
            if v4 and key == "studioEdition":
                mark.setStyleSheet("font-size:10px; letter-spacing:0.7px;")
            names.addWidget(mark)
        brand.addWidget(self.brand_names, 1)
        side.addWidget(brand_row)
        self.nav = Qt.QListWidget()
        self.nav.setObjectName("studioNavigation")
        self.nav.setAccessibleName("Studio workspaces")
        self.nav.setIconSize(QtCore.QSize(16, 16))
        self.nav.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        side.addWidget(self.nav, 1)
        self.database_state = label("Connecting to SQLite…")
        self.database_state.setObjectName("studioRailStatus")
        side.addWidget(self.database_state)
        body.addWidget(self.rail)

        main = Qt.QVBoxLayout()
        main.setSpacing(0)
        body.addLayout(main, 1)
        top = Qt.QFrame()
        top.setObjectName("studioTop")
        bar = Qt.QHBoxLayout(top)
        bar.setContentsMargins(15, 8, 18, 8)
        bar.setSpacing(10)
        self.toggle = Qt.QToolButton()
        self.toggle.setIcon(icon((((3, 3), (13, 3), (13, 13), (3, 13), (3, 3)), ((7, 3), (7, 13)))))
        self.toggle.setFixedSize(28, 28)
        self.toggle.setAccessibleName("Collapse sidebar")
        self.toggle.setToolTip("Collapse sidebar")
        self.toggle.clicked.connect(self.toggle_rail)
        bar.addWidget(self.toggle)
        self.route = label("Dashboard")
        self.route.setObjectName("studioRoute")
        bar.addWidget(self.route, 1)
        self.capture = label("Capture idle")
        self.capture.setObjectName("captureState")
        bar.addWidget(self.capture)
        if v4:
            self.build_info = Qt.QToolButton(text="Build details")
            self.build_info.setAccessibleName("Show build details")
            self.build_info.clicked.connect(self.show_build_details)
            bar.addWidget(self.build_info)
        self.clock = label()
        self.clock.setObjectName("studioClock")
        self.clock.setAccessibleName("Current Istanbul time")
        bar.addWidget(self.clock)
        main.addWidget(top)
        self.stack = Qt.QStackedWidget()
        main.addWidget(self.stack, 1)
        self.message = label("Start capture from Live Monitor → Browser.")
        self.message.setObjectName("status")
        self.message.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)
        self.message.setContentsMargins(18, 4, 18, 6)
        main.addWidget(self.message)

        workspaces = V4_WORKSPACES if v4 else {name: (sections, ()) for name, sections in ROUTES.items()}
        for (name, (primary, advanced)), strokes in zip(workspaces.items(), V4_ICONS if v4 else ICONS, strict=True):
            item = Qt.QListWidgetItem(icon(strokes), name)
            item.setData(USER_ROLE, name)
            item.setToolTip(name)
            item.setSizeHint(QtCore.QSize(0, 38))
            self.nav.addItem(item)
            workspace = Qt.QWidget()
            layout = Qt.QVBoxLayout(workspace)
            layout.setContentsMargins(18, 12, 18, 7)
            layout.setSpacing(9)
            if name not in ("Dashboard", "Formula Comparison", "Leaderboard"):
                heading(layout, name)
            index = self.stack.addWidget(workspace)
            content = self._tabs(name, index, primary, advanced) if advanced or len(primary) > 1 else self._page(index, *primary[0])
            self.groups[index] = (name, content)
            layout.addWidget(content, 1)
        self.nav.currentRowChanged.connect(self.change_workspace)
        self.nav.setCurrentRow(0)

    def _tabs(self, name, index, primary, advanced):
        tabs = Qt.QTabWidget()
        tabs.setAccessibleName(f"{name} views")
        for key, title in primary:
            surface = self._page(index, key, title, ((tabs, tabs.count()),))
            tabs.addTab(surface, title)
        if advanced:
            specialist = Qt.QTabWidget()
            specialist.setAccessibleName(f"{name} advanced views")
            for key, title in advanced:
                path = ((tabs, tabs.count()), (specialist, specialist.count()))
                specialist.addTab(self._page(index, key, title, path), title)
            specialist.currentChanged.connect(self.notify_route)
            tabs.addTab(specialist, "Advanced")
        tabs.currentChanged.connect(self.notify_route)
        return tabs

    def _page(self, index, key, title, path=()):
        page = Qt.QWidget()
        panel = Qt.QVBoxLayout(page)
        panel.setContentsMargins(2, 8 if path else 0, 2, 0)
        panel.setSpacing(8)
        surface = scroll(page) if key in SCROLLED_PAGES else page
        surface.setProperty("studioPage", key)
        self.pages[key], self.routes[key], self.surfaces[key], self.titles[key] = panel, (index, path), surface, title
        return surface

    @property
    def current_page(self):
        _, widget = self.groups[self.stack.currentIndex()]
        while isinstance(widget, Qt.QTabWidget):
            widget = widget.currentWidget()
        return widget.property("studioPage")

    def show_build_details(self):
        identity = software_identity()
        dialog = Qt.QDialog(self, windowTitle="N_CRASH V4 build details")
        form = Qt.QFormLayout(dialog)
        for field, key in (("Build fingerprint", "build_sha256"), ("Source revision", "revision"),
                           ("Source fingerprint", "source_sha256")):
            value = Qt.QLineEdit(identity.get(key) or "Unavailable", readOnly=True)
            value.setAccessibleName(field)
            form.addRow(field, value)
        form.addRow("Runtime", Qt.QLabel("Packaged Windows build" if identity["origin"] == "embedded-build-identity"
                                         else "Source or unavailable build identity"))
        closed = Qt.QDialogButtonBox(Qt.QDialogButtonBox.StandardButton.Close)
        closed.rejected.connect(dialog.reject)
        form.addRow(closed)
        dialog.resize(680, 180)
        dialog.exec()

    def change_workspace(self, index):
        if index >= 0:
            self.stack.setCurrentIndex(index)
            self.notify_route()

    def notify_route(self):
        name, _ = self.groups[self.stack.currentIndex()]
        page = self.current_page
        if page == "V4 Data Intelligence" and page != self.previous_page:
            surface = self.surfaces[page]
            surface.horizontalScrollBar().setValue(0)
            surface.verticalScrollBar().setValue(0)
        self.previous_page = page
        title = self.titles[page]
        self.route.setText(f"{name}  /  {title}" if title else name)
        self.changed.emit(page)

    def open_page(self, key):
        index, path = self.routes[key]
        for tabs, tab in path:
            with QtCore.QSignalBlocker(tabs):
                tabs.setCurrentIndex(tab)
        if index == self.nav.currentRow():
            self.notify_route()
        else:
            self.nav.setCurrentRow(index)

    def toggle_rail(self):
        self.collapsed = not self.collapsed
        self.rail.setFixedWidth(61 if self.collapsed else 207)
        self.brand_names.setVisible(not self.collapsed)
        self.database_state.setVisible(not self.collapsed)
        for index in range(self.nav.count()):
            item = self.nav.item(index)
            item.setText("" if self.collapsed else item.data(USER_ROLE))
            item.setData(QtCore.Qt.ItemDataRole.AccessibleTextRole, item.data(USER_ROLE))
        title = "Expand sidebar" if self.collapsed else "Collapse sidebar"
        self.toggle.setAccessibleName(title)
        self.toggle.setToolTip(title)
