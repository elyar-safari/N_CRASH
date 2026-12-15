"""Offline time matching, sequence overlays and calendar drill-down."""

from dataclasses import asdict
from datetime import date, time
import json
import sqlite3
from threading import Event

from PySide6 import QtCore, QtGui, QtWidgets as Qt

from ..diagnostics import calculation_failure
from ..historical_temporal import VERSION, Match, align_sequences, heatmap, load_timeline, match_rounds
from ..parametric_copula import METHOD as PARAMETRIC_COPULA
from ..registry_history import formula_errors, groups, jobs, open_study
from ..research_control import ResearchCancelled, check_cancelled
from ..temporal_ablation import METHOD as TEMPORAL_ABLATION
from .components import table
from .v4_widgets import Panel, Plot, choice, export_target, fill, number, textbox, write_data


ROUND_COLUMNS = (("date", "Istanbul date"), ("weekday", "Weekday"), ("istanbul_time", "Istanbul timestamp"),
                 ("utc_timestamp", "UTC timestamp"), ("timestamp_type", "Timestamp type"), ("round_id", "Round ID"),
                 ("multiplier", "Actual ×"), ("previous_multiplier", "Previous completed ×"),
                 ("duration_seconds", "Duration (s)"), ("delta_seconds", "Clock difference (s)"),
                 ("bet_count", "Bet count"), ("total_bet_amount", "Total bet amount"),
                 ("average_bet_amount", "Average bet amount"), ("currency", "Currency"),
                 ("betting_distribution", "Stake distribution"), ("complete_timestamps", "All timestamps present"),
                 ("data_quality", "Data quality"), ("session_id", "Capture session"),
                 ("completion_receipt_message", "Result message"), ("completion_receipt_ordinal", "Result ordinal"),
                 ("announcement_message", "Stage message"))
SEQUENCE_COLUMNS = (("reference_round", "Reference"), ("reference_session", "Reference session"),
                    ("position", "Position"), ("expected_round_id", "Expected round"), ("missing", "Missing"),
                    ("interval_seconds", "Start interval (s)"), *ROUND_COLUMNS)
ERROR_COLUMNS = (("round_id", "Round"), ("started", "Start UTC"), ("istanbul_time", "Istanbul timestamp"),
                 ("multiplier", "Archived actual ×"), ("estimate", "Archived estimate ×"),
                 ("signed_error", "Signed error ×"), ("absolute_error", "Absolute error ×"),
                 ("data_quality", "Observation quality"))


class Rows(Qt.QWidget):
    page_changed = QtCore.Signal()
    page_size = 100

    def __init__(self, columns):
        super().__init__()
        self.columns = columns
        self.records, self.filtered, self.visible = [], [], []
        self.page, self.sort = 0, (None, False)
        layout = Qt.QVBoxLayout(self)
        controls = Qt.QHBoxLayout()
        self.query = textbox("Search round ID, date or session")
        self.query.textChanged.connect(self.refilter)
        controls.addWidget(self.query, 1)
        self.grid = table(tuple(label for _, label in columns))
        self.grid.setMinimumHeight(142)
        self.grid.setSelectionMode(Qt.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.grid.horizontalHeader().setSectionsClickable(True)
        self.grid.horizontalHeader().setToolTip("Select a column to sort all results")
        self.grid.horizontalHeader().sectionClicked.connect(self.sort_by)
        select = Qt.QPushButton("Columns")
        menu = Qt.QMenu(select)
        for index, (_, label) in enumerate(columns):
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(True)
            action.toggled.connect(lambda show, index=index: self.grid.setColumnHidden(index, not show))
        select.setMenu(menu)
        controls.addWidget(select)
        self.previous = Qt.QPushButton("Previous page")
        self.next = Qt.QPushButton("Next page")
        self.previous.clicked.connect(lambda: self.turn(-1))
        self.next.clicked.connect(lambda: self.turn(1))
        controls.addWidget(self.previous)
        controls.addWidget(self.next)
        self.count = Qt.QLabel()
        controls.addWidget(self.count)
        layout.addLayout(controls)
        layout.addWidget(self.grid, 1)
        shortcut = QtGui.QShortcut(QtGui.QKeySequence.StandardKey.Copy, self.grid)
        shortcut.activated.connect(self.copy)
        self.render()

    def set_records(self, records):
        self.records = records
        self.refilter()

    def sort_by(self, column):
        field = self.columns[column][0]
        previous, reverse = self.sort
        self.sort = field, field == previous and not reverse
        direction = QtCore.Qt.SortOrder.DescendingOrder if self.sort[1] else QtCore.Qt.SortOrder.AscendingOrder
        self.grid.horizontalHeader().setSortIndicator(column, direction)
        self.grid.horizontalHeader().setSortIndicatorShown(True)
        self.refilter()

    def refilter(self):
        term = self.query.text().strip().casefold()
        rows = [row for row in self.records if any(term in str(row.get(key, "")).casefold() for key in
                ("date", "round_id", "expected_round_id", "session_id", "reference_round"))] if term else list(self.records)
        column, reverse = self.sort
        if column is not None:
            present = [row for row in rows if row.get(column) is not None]
            rows = sorted(present, key=lambda row: row[column], reverse=reverse) + [row for row in rows if row.get(column) is None]
        self.filtered, self.page = rows, 0
        self.render()

    def turn(self, amount):
        last = max(0, (len(self.filtered) - 1) // self.page_size)
        self.page = min(last, max(0, self.page + amount))
        self.render()

    def render(self):
        first = self.page * self.page_size
        self.visible = self.filtered[first:first + self.page_size]
        fill(self.grid, [[row.get(key) for key, _ in self.columns] for row in self.visible])
        total = len(self.filtered)
        self.count.setText(f"{first + 1:,}–{first + len(self.visible):,} of {total:,}" if total else "0 observations")
        self.previous.setEnabled(bool(first))
        self.next.setEnabled(first + self.page_size < total)
        self.page_changed.emit()

    def selected(self):
        return [self.visible[index.row()] for index in self.grid.selectionModel().selectedRows()]

    def copy(self):
        keys = [key for index, (key, _) in enumerate(self.columns) if not self.grid.isColumnHidden(index)]
        observations = self.selected()
        if observations:
            Qt.QApplication.clipboard().setText("\n".join("\t".join(str(row[key]) if row.get(key) is not None else ""
                                                                for key in keys) for row in observations))


class HistoricalComparison(Panel):
    def __init__(self, desktop):
        super().__init__(desktop, "Compare archived completed rounds in Istanbul time. Betting values require verified round-linked observations.")
        self.timeline = self.match_receipt = None
        self.operation = None
        self.matches = []
        self.references = []
        self.sequence_receipt = None
        self.cells = {}
        self.error_archive = self.error_receipt = self.error_scope = None
        self.diagnostic_receipt = None
        self.cutoff = textbox("Exclusive development cutoff", "")
        self.form.addRow("Exclusive cutoff (UTC)", self.cutoff)
        self.cancel = self.button("Cancel historical work", self.cancel_work)
        self.cancel.setEnabled(False)
        self.button("Open temporal feature experiment", self.open_experiment)
        self.tabs = Qt.QTabWidget()
        self.layout.addWidget(self.tabs, 1)
        self._timing_tab()
        self._sequence_tab()
        self._calendar_tab()
        self._errors_tab()
        self._diagnostics_tab()

    def open_experiment(self):
        self.desktop.window.open_page("Experiment Manager")
        manager = self.desktop.experiments
        manager.method.setCurrentIndex(manager.method.findData(TEMPORAL_ABLATION))

    def _diagnostics_tab(self):
        page = Qt.QWidget()
        layout = Qt.QVBoxLayout(page)
        actions = Qt.QHBoxLayout()
        self.button("Analyze selected historical rounds", self.diagnose_selection, actions)
        self.button("Open copula experiment", self.open_copula_experiment, actions)
        self.button("Export descriptive diagnostics", self.export_diagnostics, actions)
        layout.addLayout(actions)
        self.diagnostic_output = Qt.QPlainTextEdit(readOnly=True)
        self.diagnostic_output.setAccessibleName("Descriptive historical diagnostics")
        self.diagnostic_output.setPlaceholderText("Find historical round matches before calculating retrospective diagnostics.")
        layout.addWidget(self.diagnostic_output, 1)
        self.tabs.addTab(page, "Descriptive diagnostics")

    def open_copula_experiment(self):
        self.desktop.window.open_page("Experiment Manager")
        manager = self.desktop.experiments
        manager.tabs.setCurrentIndex(0)
        manager.method.setCurrentIndex(manager.method.findData(PARAMETRIC_COPULA))
        manager.status.setText("Choose a frozen development dataset for historical copulas.")

    def diagnose_selection(self):
        from ..historical_diagnostics import diagnose

        source, rows = self.match_receipt, self.matches
        if not source or not rows:
            self.status.setText("Find historical round matches before calculating diagnostics.")
            return

        def show(result):
            if source is not self.match_receipt:
                return
            self.diagnostic_receipt = {**source, "diagnostics": result}
            self.diagnostic_output.setPlainText(json.dumps(result, indent=2, ensure_ascii=False))
            self.status.setText(f"Descriptive diagnostics ready · {result['rows']:,} matched rounds.")

        self.work(lambda cancel: diagnose(rows, cancel=cancel), show)

    def export_diagnostics(self):
        receipt = self.diagnostic_receipt
        if not receipt:
            self.status.setText("Calculate descriptive diagnostics before exporting.")
            return
        if target := export_target(self, "Export descriptive diagnostics", "historical-descriptive.json", "JSON (*.json)"):
            self.submit(lambda: write_data(target, receipt), lambda _: self.status.setText("Descriptive diagnostics exported."))

    def _timing_tab(self):
        page = Qt.QWidget()
        layout = Qt.QVBoxLayout(page)
        selectors = Qt.QGridLayout()
        self.timestamp = choice((("Round start", "start"), ("Round completion", "completion"),
                                 ("Round announcement", "announcement"), ("Local result receipt", "receipt")))
        self.group = choice((("All times", "all"), ("Reference clock", "clock"), ("Same second", "second"),
                             ("Same minute", "minute"), ("Same hour", "hour"), ("Same weekday", "weekday"),
                             ("Same day of month", "day_of_month"), ("Same ISO week", "week"), ("Same month", "month")))
        self.anchor = Qt.QTimeEdit(QtCore.QTime(6, 0))
        self.anchor.setDisplayFormat("HH:mm:ss.zzz")
        self.anchor.setToolTip("Compare local Europe/Istanbul clock times. Reference clock uses the selected tolerance.")
        self.reference_date = textbox("YYYY-MM-DD")
        self.start_date, self.end_date = textbox("First date YYYY-MM-DD"), textbox("Last date YYYY-MM-DD")
        self.dates = textbox("Optional comma-separated dates")
        self.time_start, self.time_end = textbox("First clock HH:MM:SS"), textbox("Last clock HH:MM:SS")
        self.tolerance = choice((("Exact", 0), *((f"±{value} s", value) for value in (1, 5, 10, 30)),
                                 *((f"±{value} min", value * 60) for value in (1, 2, 5, 10, 15, 30, 60)), ("Custom", None)))
        self.custom_tolerance = number(0, 86_399, 0)
        self.custom_tolerance.setSuffix(" s")
        self.custom_tolerance.setToolTip("Inclusive difference from the reference clock, measured in seconds.")
        self.custom_tolerance.setEnabled(False)
        self.tolerance.currentIndexChanged.connect(self.time_controls)
        self.nearest = Qt.QCheckBox("Nearest per date")
        self.nearest.setToolTip("Keep the closest eligible observation for each date. Equal distances use the earlier UTC observation.")
        self.group.currentIndexChanged.connect(self.time_controls)
        self.add_fields(selectors, (("Timestamp", self.timestamp), ("Matching", self.group),
                                    ("Reference clock", self.anchor), ("Tolerance", self.tolerance)))
        layout.addLayout(selectors)
        self.more = Qt.QToolButton()
        self.more.setText("More filters")
        self.more.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.more.setCheckable(True)
        self.more.setArrowType(QtCore.Qt.ArrowType.RightArrow)
        layout.addWidget(self.more, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
        self.advanced = Qt.QWidget()
        advanced = Qt.QGridLayout(self.advanced)
        advanced.setContentsMargins(0, 0, 0, 0)
        self.add_fields(advanced, (("Reference date", self.reference_date), ("Custom tolerance", self.custom_tolerance),
                                   ("Date range", self.start_date), ("Through date", self.end_date),
                                   ("Individual dates", self.dates), ("Clock matching", self.nearest),
                                   ("Clock range start", self.time_start), ("Clock range end", self.time_end)))
        self.advanced.hide()
        self.more.toggled.connect(self.advanced.setVisible)
        self.more.toggled.connect(lambda show: self.more.setArrowType(QtCore.Qt.ArrowType.DownArrow if show else
                                                                     QtCore.Qt.ArrowType.RightArrow))
        layout.addWidget(self.advanced)
        actions = (("Find historical rounds", self.find), ("Refresh capture snapshot", lambda: self.find(reload=True)),
                   ("Add selected sequence references", self.add_references),
                   ("Export historical rounds", lambda: self.export(self.results, self.match_receipt, "historical-rounds")))
        for offset in range(0, len(actions), 2):
            line = Qt.QHBoxLayout()
            for label, handler in actions[offset:offset + 2]:
                self.button(label, handler, line)
            layout.addLayout(line)
        self.results = Rows(ROUND_COLUMNS)
        layout.addWidget(self.results, 1)
        self.tabs.addTab(page, "Time and date")
        self.time_controls()

    @staticmethod
    def add_fields(layout, fields):
        for index, (label, field) in enumerate(fields):
            row, column = divmod(index, 2)
            caption = Qt.QLabel(label)
            caption.setBuddy(field)
            layout.addWidget(caption, row, column * 2)
            layout.addWidget(field, row, column * 2 + 1)
        layout.setColumnStretch(1, 1)
        layout.setColumnStretch(3, 1)

    def time_controls(self):
        group = self.group.currentData()
        self.nearest.setEnabled(group == "clock")
        self.tolerance.setEnabled(group == "clock")
        self.custom_tolerance.setEnabled(group == "clock" and self.tolerance.currentData() is None)
        self.anchor.setEnabled(group in ("clock", "second", "minute", "hour"))
        self.reference_date.setEnabled(group in ("weekday", "day_of_month", "week", "month"))
        if self.reference_date.isEnabled() or self.custom_tolerance.isEnabled():
            self.more.setChecked(True)

    def _sequence_tab(self):
        page = Qt.QWidget()
        layout = Qt.QVBoxLayout(page)
        self.references_note = Qt.QLabel("Select up to eight round rows in Time and date.", wordWrap=True)
        layout.addWidget(self.references_note)
        controls = Qt.QHBoxLayout()
        self.length = choice((*((str(value), value) for value in (5, 10, 20, 30, 50, 100, 200, 500, 1000)), ("Custom", None)))
        self.custom_length = number(1, 2000, 10)
        self.custom_length.setEnabled(False)
        self.length.currentIndexChanged.connect(lambda: self.custom_length.setEnabled(self.length.currentData() is None))
        self.direction = choice((("Before reference", "before"), ("After reference", "after"), ("Before and after", "both")))
        for label, widget in (("Rounds per side", self.length), ("Custom length", self.custom_length), ("Direction", self.direction)):
            controls.addWidget(Qt.QLabel(label))
            controls.addWidget(widget)
        layout.addLayout(controls)
        actions = Qt.QHBoxLayout()
        self.button("Align sequences", self.align, actions)
        self.button("Clear references", self.clear_references, actions)
        self.button("Export sequences", lambda: self.export(self.sequences, self.sequence_receipt, "historical-sequences"), actions)
        layout.addLayout(actions)
        self.overlay = Plot("Retrospective sequence overlay, up to 100 positions on either side")
        self.overlay.setMinimumHeight(155)
        self.overlay.setMaximumHeight(245)
        layout.addWidget(self.overlay)
        self.sequences = Rows(SEQUENCE_COLUMNS)
        layout.addWidget(self.sequences, 1)
        self.tabs.addTab(page, "Round sequences")

    def _calendar_tab(self):
        page = Qt.QWidget()
        layout = Qt.QVBoxLayout(page)
        controls = Qt.QHBoxLayout()
        self.calendar_group = choice((("Dates", "date"), ("Weekdays", "weekday"), ("ISO weeks", "week"), ("Months", "month")))
        self.interval = number(1, 1440, 60)
        self.interval.setSuffix(" min")
        self.measurement = choice((("Observation count", "count"), ("Unique multiplier", "single"), ("Median ×", "median"),
                                   ("Mean ×", "mean"), ("90th percentile ×", "p90"), ("Complete timestamps", "coverage"),
                                   ("Archived mean absolute error ×", "formula_mae")))
        for widget in (self.calendar_group, self.interval, self.measurement):
            controls.addWidget(widget)
        layout.addLayout(controls)
        actions = Qt.QHBoxLayout()
        self.button("Build heatmap from matches", self.build_heatmap, actions)
        self.button("Previous time columns", lambda: self.turn_heatmap(-1), actions)
        self.button("Next time columns", lambda: self.turn_heatmap(1), actions)
        self.button("Export heatmap summary", self.export_heatmap, actions)
        layout.addLayout(actions)
        self.calendar_note = Qt.QLabel("Select a populated cell to inspect its round observations.", wordWrap=True)
        layout.addWidget(self.calendar_note)
        self.calendar_grid = table()
        self.calendar_grid.setAccessibleName("Istanbul calendar heatmap")
        self.calendar_grid.cellClicked.connect(self.open_cell)
        layout.addWidget(self.calendar_grid, 1)
        self.cell_rows = Rows((*ROUND_COLUMNS, ("absolute_error", "Archived absolute error ×")))
        layout.addWidget(self.cell_rows, 1)
        self.button("Export selected calendar cell", lambda: self.export(self.cell_rows, self.cell_receipt, "calendar-cell"), layout)
        self.cell_receipt = None
        self.tabs.addTab(page, "Calendar heatmap")

    def _errors_tab(self):
        page = Qt.QWidget()
        layout = Qt.QVBoxLayout(page)
        self.error_job = choice([("Select an archived Registry study", None)])
        self.error_formula = choice([("Select a point estimate", None)])
        self.error_job.setAccessibleName("Historical error study")
        self.error_formula.setAccessibleName("Historical error formula")
        form = Qt.QFormLayout()
        form.addRow("Archived Registry study", self.error_job)
        form.addRow("Archived formula", self.error_formula)
        layout.addLayout(form)
        actions = Qt.QHBoxLayout()
        self.button("Reload error studies", self.reload_error_studies, actions)
        self.button("Match archived formula errors", self.match_errors, actions)
        self.button("Export matched formula errors", lambda: self.export(
            self.errors, self.error_receipt, "historical-formula-errors"), actions)
        layout.addLayout(actions)
        self.error_note = Qt.QLabel("Find historical rounds, then select a study and formula.", wordWrap=True)
        layout.addWidget(self.error_note)
        self.error_chart = Plot("Archived point errors on matched historical rounds")
        self.error_chart.setMinimumHeight(150)
        layout.addWidget(self.error_chart, 1)
        self.errors = Rows(ERROR_COLUMNS)
        layout.addWidget(self.errors, 1)
        self.error_job.currentIndexChanged.connect(self.open_error_study)
        self.error_formula.currentIndexChanged.connect(self.clear_error_view)
        self.tabs.addTab(page, "Archived formula errors")

    def reload_error_studies(self):
        from .v4_widgets import replace_choices

        self.submit(lambda: jobs(self.desktop.research), lambda rows: replace_choices(self.error_job, [
            ("Select an archived Registry study", None), *((f"{row['name']} · {row['id'][:10]}", row["id"]) for row in rows)]))

    def open_error_study(self):
        from .v4_widgets import replace_choices

        identifier = self.error_job.currentData()
        self.error_archive = None
        self.clear_error_view()
        replace_choices(self.error_formula, [("Select a point estimate", None)])
        if identifier is None:
            return

        def show(pair):
            if identifier != self.error_job.currentData():
                return
            archive, _ = pair
            self.error_archive = archive
            point = groups(archive).get("multiplier", {})
            replace_choices(self.error_formula, [("Select a point estimate", None), *(
                (row["method"], row["id"]) for row in point.get("candidates", ())
                if "point_estimates" in row.get("holdout", {}))])
            self.status.setText("Select a formula with archived point estimates.")

        self.submit(lambda: open_study(self.desktop.research, identifier), show)

    def clear_error_view(self):
        self.error_scope = self.error_receipt = None
        self.errors.set_records([])
        self.error_chart.draw([], "", "")
        self.error_note.setText("Match the selected formula against historical rounds to inspect errors.")

    def match_errors(self):
        archive, scope, formula = self.error_archive, self.match_receipt, self.error_formula.currentData()
        if not (archive and scope and formula):
            self.status.setText("Find historical rounds and select a study and point formula.")
            return
        historical = self.matches

        def show(evidence):
            if (self.match_receipt is not scope or self.error_archive is not archive
                    or self.error_formula.currentData() != formula):
                return
            rows = evidence.pop("rows")
            self.error_receipt = {**scope, **evidence}
            self.error_scope = scope
            self.errors.set_records(rows)
            stride = max(1, (len(rows) + 499) // 500)
            sample = rows[::stride]
            self.error_chart.draw([(name, range(1, len(rows) + 1, stride), [row[field] for row in sample])
                                   for name, field in (("Signed error", "signed_error"),
                                                       ("Absolute error", "absolute_error"))] if rows else [],
                                  "Matched observation in selected clock order", "Error (×)")
            self.error_note.setText(f"{len(rows):,} matched of {evidence['historical_rows']:,} selected observations "
                                    f"and {evidence['archived_holdout_rows']:,} archived holdout rows · "
                                    f"result {evidence['result_sha256'][:12]}")

        self.work(lambda _: formula_errors(archive, historical, formula), show)

    def work(self, action, completed, *, export=False):
        if self.operation is not None:
            self.status.setText("A historical calculation is already running.")
            return
        cancel = Event()
        self.operation = cancel
        self.cancel.setEnabled(True)
        cancelled = "Historical export cancelled." if export else "Historical calculation cancelled."

        def calculate():
            try:
                result = action(cancel)
                # A successfully published export remains complete if a cancellation arrived after publication.
                return (None, result) if export or not cancel.is_set() else (cancelled, None)
            except ResearchCancelled:
                return cancelled, None
            except FileExistsError:
                return "Choose a new destination filename.", None
            except ValueError as error:
                return str(error), None
            except (OSError, RuntimeError, sqlite3.Error, TypeError) as error:
                return calculation_failure(error).detail, None

        def finish(value):
            self.operation = None
            self.cancel.setEnabled(False)
            error, result = value
            if error:
                self.status.setText(error)
            else:
                completed(result)

        if not self.submit(calculate, finish, message="Exporting historical evidence…" if export else "Working…"):
            self.operation = None
            self.cancel.setEnabled(False)

    def cancel_work(self):
        if self.operation is not None:
            self.operation.set()

    def settings(self):
        def parse_date(widget):
            value = widget.text().strip()
            try:
                return date.fromisoformat(value) if value else None
            except ValueError as error:
                raise ValueError("Enter calendar dates in YYYY-MM-DD format.") from error

        group = self.group.currentData()
        ref = parse_date(self.reference_date) if self.reference_date.isEnabled() else None
        if self.reference_date.isEnabled() and ref is None:
            raise ValueError("Enter a reference date for this calendar grouping.")
        bounds = self.time_start.text().strip(), self.time_end.text().strip()
        if any(bounds) and not all(bounds):
            raise ValueError("Enter both ends of the optional clock range.")
        try:
            selected = tuple(date.fromisoformat(item.strip()) for item in self.dates.text().split(",") if item.strip())
            clock_range = tuple(map(time.fromisoformat, bounds)) if all(bounds) else None
        except ValueError as error:
            raise ValueError("Enter selected dates as comma-separated YYYY-MM-DD values and clock bounds as HH:MM.") from error
        tolerance = self.tolerance.currentData()
        first, last = parse_date(self.start_date), parse_date(self.end_date)
        if first is not None and last is not None and first > last:
            raise ValueError("Choose a through date on or after the date range start.")
        return Match(timestamp=self.timestamp.currentData(), group=group, reference_time=self.anchor.time().toPython(),
                     reference_date=ref or date(2000, 1, 1), start_date=first, end_date=last,
                     tolerance_seconds=self.custom_tolerance.value() if tolerance is None else tolerance,
                     nearest=group == "clock" and self.nearest.isChecked(), dates=selected,
                     time_range=clock_range)

    def find(self, *, reload=False):
        try:
            settings = self.settings()
        except ValueError as error:
            self.status.setText(str(error))
            return
        path, cutoff = self.desktop.capture, self.cutoff.text().strip()
        existing = self.timeline if cutoff == getattr(self, "loaded_cutoff", None) and not reload else None

        def matches(cancel):
            timeline = existing or load_timeline(path, cutoff or None, cancel=cancel)
            return timeline, match_rounds(timeline, settings, cancel=cancel)

        def show(result):
            timeline, rows = result
            if timeline is not self.timeline:
                self.timeline, self.loaded_cutoff = timeline, cutoff
                self.clear_references()
            self.matches = rows
            self.diagnostic_receipt = None
            self.diagnostic_output.clear()
            self.results.set_records(rows)
            self.cells, self.cell_receipt = {}, None
            self.clear_error_view()
            self.cell_rows.set_records([])
            self.turn_heatmap(0)
            filters = json.loads(json.dumps(asdict(settings), default=str))
            self.match_receipt = self.receipt(filters)
            missing = dict(timeline.missing)[settings.timestamp]
            status = f"{len(rows):,} matches from {len(timeline.observations):,} qualified rounds · {missing:,} missing selected timestamps"
            self.status.setText(status if rows else f"{status}. Review the selected dates, timestamp and clock tolerance.")

        self.work(matches, show)

    def receipt(self, filters):
        return {"version": VERSION, "exclusive_cutoff": self.timeline.cutoff, "input_sha256": self.timeline.input_sha256,
                "scope": "retrospective description", "filters": filters}

    def add_references(self):
        if self.operation is not None:
            return
        selected = [(row["session_id"], row["round_id"]) for row in self.results.selected()]
        if not selected or len(set(self.references + selected)) > 8:
            self.status.setText("Select round rows and keep up to eight sequence references.")
            return
        self.references = list(dict.fromkeys(self.references + selected))
        self.references_note.setText(" · ".join(f"{identifier} (capture {session})" for session, identifier in self.references))
        self.tabs.setCurrentIndex(1)

    def clear_references(self):
        if self.operation is not None:
            return
        self.references.clear()
        self.sequences.set_records([])
        self.overlay.draw([], "Position", "Multiplier ×")
        self.sequence_receipt = None
        self.references_note.setText("Select up to eight round rows in Time and date.")

    def align(self):
        if not self.references:
            self.status.setText("Add sequence references from Time and date.")
            return
        timeline, references = self.timeline, tuple(self.references)
        length, direction = self.length.currentData() or self.custom_length.value(), self.direction.currentData()

        def show(rows):
            self.sequences.set_records(rows)
            self.sequence_receipt = self.receipt({"references": references, "length": length, "direction": direction})
            curves = []
            for session, identifier in references:
                points = [row for row in rows if row["reference_round"] == identifier and row["reference_session"] == session
                          and abs(row["position"]) <= 100]
                curves.append((f"{identifier} ({session})", [row["position"] for row in points],
                               [row.get("multiplier") for row in points]))
            self.overlay.draw(curves, "Position relative to reference", "Observed ×")
            self.status.setText(f"{len(rows):,} retrospective positions · {sum(row['missing'] for row in rows):,} missing")

        self.work(lambda cancel: align_sequences(timeline, references, length, direction), show)

    def build_heatmap(self):
        if self.match_receipt is None:
            self.status.setText("Find historical rounds before building the heatmap.")
            return
        rows, filters = self.matches, self.match_receipt
        group, interval, measurement = self.calendar_group.currentData(), self.interval.value(), self.measurement.currentData()
        label = self.measurement.currentText()
        if measurement == "formula_mae":
            if self.error_scope is not filters:
                self.status.setText("Match archived formula errors for this historical selection before building the heatmap.")
                return
            joined = {(row["session_id"], row["round_id"], row["started"]): row["absolute_error"]
                      for row in self.errors.records}
            rows = [dict(row, absolute_error=joined.get((row["session_id"], row["round_id"], row["started"])))
                    for row in rows]

        def show(cells):
            self.cells, self.cell_labels, self.cell_page = cells, sorted({key[0] for key in cells}), 0
            self.cell_interval, self.cell_measurement = interval, label
            self.heatmap_receipt = {**filters, "calendar_group": group, "interval_minutes": interval, "measurement": measurement}
            if measurement == "formula_mae":
                self.heatmap_receipt["archived_formula"] = self.error_receipt
            self.cell_rows.set_records([])
            self.cell_receipt = None
            self.turn_heatmap(0)
            self.status.setText(f"{len(cells):,} populated calendar cells")

        self.work(lambda cancel: heatmap(rows, group, interval, measurement), show)

    def turn_heatmap(self, direction):
        if not self.cells:
            self.calendar_grid.clearContents()
            self.calendar_grid.setRowCount(0)
            return
        last = (1439 // self.cell_interval) // 24
        self.cell_page = min(last, max(0, self.cell_page + direction))
        first = self.cell_page * 24
        slots = range(first, min(first + 24, 1439 // self.cell_interval + 1))
        labels = [f"{slot * self.cell_interval // 60:02d}:{slot * self.cell_interval % 60:02d}" for slot in slots]
        self.calendar_grid.setColumnCount(len(labels) + 1)
        self.calendar_grid.setHorizontalHeaderLabels(["Istanbul calendar", *labels])
        self.calendar_grid.setRowCount(len(self.cell_labels))
        self.calendar_grid.clearContents()
        ceiling = max((cell["value"] or 0 for cell in self.cells.values()), default=0)
        for index, key in enumerate(self.cell_labels):
            self.calendar_grid.setItem(index, 0, Qt.QTableWidgetItem(key))
            for slot in slots:
                cell = self.cells.get((key, slot))
                if cell:
                    value = cell["value"]
                    item = Qt.QTableWidgetItem(f"{value:.4g}" if value is not None else
                                               "No estimate" if "scored" in cell else "Multiple")
                    item.setToolTip(f"{key} · {labels[slot - first]} Istanbul · "
                                    f"{self.cell_measurement} · {cell['count']:,} observations" +
                                    (f" · {cell['scored']:,} scored" if "scored" in cell else ""))
                    shade = min(1, value / ceiling) if ceiling and value is not None else 0
                    item.setBackground(QtGui.QColor.fromRgb(21, 34 + int(82 * shade), 57 + int(105 * shade)))
                    self.calendar_grid.setItem(index, slot - first + 1, item)
        self.calendar_note.setText(f"{self.cell_measurement} · {self.cell_interval} min cells · Time page {self.cell_page + 1}/{last + 1}")

    def open_cell(self, row, column):
        if not column or not self.cells:
            return
        key = self.cell_labels[row], self.cell_page * 24 + column - 1
        cell = self.cells.get(key)
        self.cell_rows.set_records(cell["rows"] if cell else [])
        self.cell_receipt = {**self.heatmap_receipt, "calendar_cell": key} if cell else None

    def export_heatmap(self):
        if not self.cells:
            self.status.setText("Build a heatmap with populated cells before exporting.")
            return
        path = export_target(self, "Export populated calendar cells", "calendar-heatmap.json",
                             "JSON (*.json);;Excel-compatible CSV (*.csv)")
        if not path:
            return
        if path.suffix.lower() not in (".json", ".csv"):
            self.status.setText("Choose a JSON or CSV filename.")
            return
        cells, receipt, interval = self.cells, self.heatmap_receipt, self.cell_interval
        fields = ("group", "slot", "istanbul_start", "interval_minutes", "observation_count", "scored_count", "value")

        def work(cancel):
            rows = []
            for (group, slot), cell in sorted(cells.items()):
                check_cancelled(cancel)
                hour, minute = divmod(slot * interval, 60)
                rows.append(dict(zip(fields, (group, slot, f"{hour:02d}:{minute:02d}", interval, cell["count"],
                                              cell.get("scored"), cell["value"]), strict=True)))
            write_data(path, {**receipt, "timezone": "Europe/Istanbul", "cells": rows}, columns=fields,
                       rows=([row[field] for field in fields] for row in rows), cancel=cancel)
            return len(rows)

        self.work(work, lambda count: self.status.setText(f"Exported {count:,} populated heatmap cells."), export=True)

    def export(self, view, receipt, name):
        if receipt is None or not view.filtered:
            self.status.setText("There are no selected research results to export.")
            return
        path = export_target(self, "Export historical evidence", name + ".json", "JSON (*.json);;Excel-compatible CSV (*.csv)")
        if path:
            if path.suffix.lower() not in (".json", ".csv"):
                self.status.setText("Choose a JSON or CSV filename.")
                return
            rows, columns = list(view.filtered), view.columns
            self.work(lambda cancel: write_data(path, {**receipt, "rows": rows},
                                                columns=tuple(label for _, label in columns),
                                                rows=([row.get(key) for key, _ in columns] for row in rows), cancel=cancel),
                      lambda _: self.status.setText(f"Exported {len(rows):,} rows."), export=True)
