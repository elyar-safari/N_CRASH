"""Formula Builder and Data Intelligence desktop workspaces."""

from io import BytesIO
import json
import math

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets as Qt

from ..authored_formula_evidence import archive_evaluation
from ..benchmark_features import export_training_features
from ..datasets import (DEVELOPMENT_END, QualityRules, create_dataset, dataset_lineage, export_ingress_receipts,
                        list_datasets, load_dataset, quality_report, storage_evidence)
from ..formula_builder import Formula, Parameter, inspect, minimize, safe_equivalence, spline_preview
from ..formula_registry import registry_archive_evidence, registry_records, save_user_formula, search_registry, user_formula_versions
from ..istanbul import istanbul
from ..storage import utc
from .components import scroll, table
from .registry_study import RegistryStudy
from .v4_betting import BettingActivity
from .v4_quality import QualityTimeline
from .v4_widgets import (FormulaHighlight, Panel, Plot, choice, export_target, fill, number, replace_choices, textbox,
                         write_data)


class FormulaBuilder(Panel):
    def __init__(self, desktop):
        super().__init__(desktop, "Inspect expressions on a numeric range or an immutable historical development dataset.",
                         side_by_side=True)
        self.name = textbox("Formula name", "Quadratic")
        self.expression = Qt.QPlainTextEdit("a*x^2 + 1")
        self.expression.setMaximumHeight(68)
        self.expression.setAccessibleName("Mathematical expression")
        self.highlighter = FormulaHighlight(self.expression.document())
        self.variable = textbox("Variable", "x")
        self.mode = choice((("Ordinary real arithmetic", "ordinary"), ("Protected legacy arithmetic", "protected")))
        self.parameter_text = textbox("name,min,max,value; …", "a,0,5,1")
        self.low = number(-100000, 100000, -5., decimals=3)
        self.high = number(-100000, 100000, 5., decimals=3)
        self.saved = choice((("New formula", None),))
        self.dataset = choice((("Synthetic coordinates", None),))
        self.sliders = Qt.QWidget()
        self.slider_layout = Qt.QFormLayout(self.sliders)
        self.slider_layout.setContentsMargins(0, 0, 0, 0)
        self.parameter_text.editingFinished.connect(self.update_sliders)
        self.parameters = {}
        self.last = None
        row = Qt.QHBoxLayout()
        row.addWidget(self.low)
        row.addWidget(self.high)
        for title, field in (("Saved version", self.saved), ("Name", self.name), ("Expression", self.expression),
                             ("Variable", self.variable), ("Arithmetic", self.mode),
                             ("Parameters (name,min,max,value)", self.parameter_text), ("Adjust parameters", self.sliders),
                             ("Evaluation dataset", self.dataset), ("Synthetic range", row)):
            self.form.addRow(title, field)
        self.button("Evaluate", self.preview)
        self.button("Save version", self.save)
        archive = Qt.QHBoxLayout()
        self.controls.addLayout(archive)
        self.button("Duplicate as new", lambda: self.save(duplicate=True), archive)
        self.button("Load version", self.load, archive)
        self.button("Export evaluation", self.export, archive)
        self.button("Verify saved formula on dataset", self.verify_saved)
        tools = Qt.QHBoxLayout()
        self.controls.addLayout(tools)
        self.button("Minimize over range", lambda: self.numeric(minimize, self.report), tools)
        self.button("Inspect cubic spline", lambda: self.numeric(spline_preview, self.display), tools)
        catalog = Qt.QHBoxLayout()
        self.controls.addLayout(catalog)
        self.button("Browse registry", lambda: self.submit(lambda: registry_records(self.desktop.research),
                                                          self.show_registry), catalog)
        self.button("Compare with saved version", self.compare_saved, catalog)
        self.controls.addStretch()
        self.chart = Plot("Function and derivative")
        self.notation = Qt.QLabel()
        self.notation.setAccessibleName("Rendered mathematical notation")
        self.notation.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.notation.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.notation.setWordWrap(True)
        self.results.addWidget(self.notation)
        self.domain = Qt.QLabel()
        self.domain.setAccessibleName("Real input domain and exclusions")
        self.domain.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.domain.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        self.domain.setSizePolicy(Qt.QSizePolicy.Policy.Preferred, Qt.QSizePolicy.Policy.Minimum)
        self.domain.setWordWrap(True)
        self.domain.hide()
        self.results.addWidget(self.domain)
        self.results.addWidget(self.chart, 3)
        self.results.addWidget(self.output, 2)
        self.update_sliders()

    def _parameters(self):
        parameters = []
        if self.parameter_text.text().strip():
            for part in self.parameter_text.text().split(";"):
                name, low, high, value = (field.strip() for field in part.split(","))
                parameters.append(Parameter(name, float(low), float(high), float(value)))
        return tuple(parameters)

    def update_sliders(self):
        try:
            parameters = self._parameters()
            Formula(self.name.text(), self.expression.toPlainText(), self.variable.text(),
                    parameters, self.mode.currentData()).tree()
        except ValueError as error:
            self.status.setText(str(error))
            return
        while self.slider_layout.rowCount():
            self.slider_layout.removeRow(0)
        self.parameters.clear()
        for parameter in parameters:
            slider = Qt.QSlider(QtCore.Qt.Orientation.Horizontal)
            slider.setRange(0, 1000)
            slider.setValue(round(1000 * (parameter.value - parameter.minimum) / (parameter.maximum - parameter.minimum)))
            slider.setAccessibleName(f"Parameter {parameter.name}")
            entry = Qt.QLabel(f"{parameter.value:.5g}")
            line = Qt.QHBoxLayout()
            line.addWidget(slider, 1)
            line.addWidget(entry)
            slider.valueChanged.connect(lambda step, p=parameter, label=entry: label.setText(
                f"{p.minimum + (p.maximum - p.minimum) * step / 1000:.5g}"))
            self.slider_layout.addRow(parameter.name, line)
            self.parameters[parameter.name] = (parameter, slider)
        self.status.clear()

    def numeric(self, method, complete):
        try:
            formula = self.specification()
        except ValueError as error:
            self.status.setText(str(error))
            return
        bounds = self.low.value(), self.high.value()
        self.submit(lambda: method(formula, *bounds), complete)

    def specification(self):
        parameters = []
        for item in self._parameters():
            stored = self.parameters.get(item.name)
            if stored and stored[0] == item:
                slider = stored[1]
                initial = round(1000 * (item.value - item.minimum) / (item.maximum - item.minimum))
                if slider.value() != initial:
                    value = item.minimum + (item.maximum - item.minimum) * slider.value() / 1000
                    item = Parameter(item.name, item.minimum, item.maximum, value)
            parameters.append(item)
        return Formula(self.name.text(), self.expression.toPlainText(), self.variable.text(),
                       tuple(parameters), self.mode.currentData())

    def refresh(self):
        self.submit(lambda: (user_formula_versions(self.desktop.research), list_datasets(self.desktop.research)),
                    self._choices)

    def _choices(self, data):
        formulas, datasets = data
        replace_choices(self.saved, [("New formula", None), *((f"{f.name} · version {v}", (i, v)) for i, v, f in formulas)])
        replace_choices(self.dataset, [("Synthetic coordinates", None), *dataset_choices(datasets)])

    def load(self):
        selected = self.saved.currentData()
        if selected is None:
            self.status.setText("Select a saved version.")
            return
        self.submit(lambda: next(formula for identifier, version, formula in user_formula_versions(self.desktop.research)
                                 if (identifier, version) == tuple(selected)), self._load)

    def compare_saved(self):
        selected = self.saved.currentData()
        if selected is None:
            self.status.setText("Select a saved version to compare.")
            return
        try:
            draft = self.specification()
        except ValueError as error:
            self.status.setText(str(error))
            return

        def work():
            other = next(formula for identifier, version, formula in user_formula_versions(self.desktop.research)
                         if (identifier, version) == tuple(selected))
            return safe_equivalence(draft, other)

        self.submit(work)

    def show_registry(self, entries):
        dialog = Qt.QDialog(self, windowTitle="Formula registry")
        dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        available = dialog.screen().availableGeometry()
        dialog.resize(min(980, available.width() - 24), min(760, available.height() - 48))
        layout = Qt.QVBoxLayout(dialog)
        controls = Qt.QFormLayout()
        query = textbox("Search name, family, expression or ID")
        families = sorted({item["family"] for item in entries})
        family = choice([("All mathematical families", None), *((name, name) for name in families)])
        controls.addRow("Search registry", query)
        controls.addRow("Mathematical family", family)
        run_id = textbox("Archived research run or evaluation ID")
        link = Qt.QPushButton("Load archived evidence")
        controls.addRow("Development archive", run_id)
        controls.addRow("", link)
        layout.addLayout(controls)
        listing = table(("Formula", "Family", "Version", "Validation"))
        listing.setSelectionBehavior(Qt.QAbstractItemView.SelectionBehavior.SelectRows)
        listing.setSelectionMode(Qt.QAbstractItemView.SelectionMode.ExtendedSelection)
        listing.setMinimumHeight(listing.horizontalHeader().sizeHint().height()
                                 + 3 * listing.verticalHeader().defaultSectionSize() + 6)
        listing.setMaximumHeight(205)
        layout.addWidget(listing)
        availability = Qt.QLabel(wordWrap=True)
        availability.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        availability.setAccessibleName("Selected formula availability")
        layout.addWidget(availability)
        detail = Qt.QPlainTextEdit(readOnly=True)
        visible = []
        archive = {}
        closed = False

        def selected_entries():
            return [visible[index.row()] for index in listing.selectionModel().selectedRows()
                    if 0 <= index.row() < len(visible)]

        tabs = Qt.QTabWidget()
        tabs.setAccessibleName("Formula Registry workspaces")
        tabs.addTab(detail, "Definition and archive")
        study = RegistryStudy(self.desktop, dialog, selected_entries)
        tabs.addTab(scroll(study), "Historical evaluation")
        layout.addWidget(tabs, 1)
        evidence_status = Qt.QLabel()
        layout.addWidget(evidence_status)
        discovery_evidence = Qt.QPushButton("Open discovery candidate evidence")
        discovery_evidence.setEnabled(False)
        layout.addWidget(discovery_evidence)

        def open_discovery():
            selected = selected_entries()
            if len(selected) == 1:
                item = selected[0]
                self.desktop.open_discovery()
                self.desktop.discovery.reopen(item["provenance"]["experiment"], item["provenance"]["expression_identity"])
                dialog.accept()

        discovery_evidence.clicked.connect(open_discovery)

        def selection():
            selected = selected_entries()
            discovery_evidence.setEnabled(len(selected) == 1 and selected[0]["key"].startswith("discovery:"))
            row = listing.currentRow()
            if not 0 <= row < len(visible):
                availability.clear()
                detail.clear()
                study.selection_changed()
                return
            record = dict(visible[row])
            status = record.get("research_availability")
            availability.setText(f"{status['category']} · {status['explanation']}" if status else "")
            if archive:
                record["archive_evidence"] = {
                    **{key: value for key, value in archive.items() if key != "links"},
                    "links": [item for item in archive["links"] if item["key"] == record["key"] and
                              (item["identity"] != "exact" or str(item["version"]) == str(record["version"]))],
                }
            detail.setPlainText(json.dumps(record, indent=2, ensure_ascii=False))
            study.selection_changed()

        def close():
            nonlocal closed
            closed = True

        def load_evidence():
            identifier = run_id.text().strip()
            selected_row = listing.currentRow()
            selected_key = visible[selected_row]["key"] if 0 <= selected_row < len(visible) else None
            archive.clear()
            selection()

            def work():
                try:
                    return registry_archive_evidence(self.desktop.capture, identifier, selected_key=selected_key,
                                                     research=self.desktop.research), None
                except (OSError, ValueError) as error:
                    return None, str(error)

            def loaded(result):
                if closed or identifier != run_id.text().strip():
                    return
                evidence, error = result
                evidence_status.setText(error or "Verified archive loaded.")
                if evidence is not None:
                    archive.update(evidence)
                    selection()

            evidence_status.setText("Reading archived development evidence…")
            if not self.submit(work, loaded):
                evidence_status.setText("Try again when a workspace task finishes.")

        def refresh():
            visible[:] = search_registry(entries, query.text(), family.currentData())
            with QtCore.QSignalBlocker(listing):
                fill(listing, [(item["name"], item["family"], item["version"], item["validation"]) for item in visible])
                if visible:
                    listing.selectRow(0)
            selection()

        listing.setAccessibleName("Matching formula versions")
        detail.setAccessibleName("Formula registry metadata")
        listing.itemSelectionChanged.connect(selection)
        query.textChanged.connect(refresh)
        family.currentIndexChanged.connect(refresh)
        link.clicked.connect(load_evidence)
        dialog.finished.connect(close)
        refresh()
        dialog.show()

    def _load(self, formula):
        self.name.setText(formula.name)
        self.expression.setPlainText(formula.expression)
        self.variable.setText(formula.variable)
        self.mode.setCurrentIndex(self.mode.findData(formula.mode))
        self.parameter_text.setText("; ".join(f"{p.name},{p.minimum},{p.maximum},{p.value}" for p in formula.parameters))
        self.update_sliders()

    def save(self, duplicate=False):
        try:
            formula = self.specification()
        except ValueError as error:
            self.status.setText(str(error))
            return
        selected = self.saved.currentData()

        def saved(result):
            self.refresh()
            self.status.setText(f"Saved formula version {result[1]}")

        self.submit(lambda: save_user_formula(self.desktop.research, formula,
                                              selected[0] if selected and not duplicate else None), saved)

    def preview(self):
        try:
            formula = self.specification()
        except ValueError as error:
            self.status.setText(str(error))
            return
        low, high, dataset = self.low.value(), self.high.value(), self.dataset.currentData()
        if dataset is None and high <= low:
            self.status.setText("The range end must follow the start.")
            return

        def evaluate():
            if dataset is None:
                result = inspect(formula, np.linspace(low, high, 401))
            else:
                manifest, items = load_dataset(self.desktop.research, dataset)
                result = dict(inspect(formula, sorted(item.multiplier for item in items)), dataset=manifest)
            return result, render_latex(result.get("latex"))

        self.submit(evaluate, lambda result: self.display(*result))

    def verify_saved(self):
        selected, dataset = self.saved.currentData(), self.dataset.currentData()
        if selected is None or dataset is None:
            self.status.setText("Select a saved formula version and a frozen development dataset.")
            return

        def completed(receipt):
            identifier, findings = receipt
            self.report({"evaluation_archive_id": identifier, "independent_evaluation": findings})

        self.submit(lambda: archive_evaluation(self.desktop.research, *selected, dataset), completed)

    def display(self, result, png=None):
        self.last = result
        pixmap = QtGui.QPixmap()
        if png and pixmap.loadFromData(png):
            self.notation.setPixmap(pixmap)
        else:
            self.notation.setText(result.get("latex", ""))
        domain = result.get("real_domain")
        self.domain.setVisible(bool(domain))
        if domain and domain["status"] == "exact":
            self.domain.setText(f"Feasible real inputs  {domain['feasible']}\nExcluded  {domain['excluded']}")
        elif domain:
            self.domain.setText(domain.get("detail", "Exact input intervals unavailable for this expression."))
        if domain:
            lines = 2 if domain["status"] == "exact" else 1
            self.domain.setMinimumHeight(lines * self.domain.fontMetrics().lineSpacing() + 4)
        indexes = np.unique(np.linspace(0, len(result["x"]) - 1, min(600, len(result["x"])), dtype=int))
        x = [result["x"][i] for i in indexes]
        self.chart.draw([(label, x, [result[key][i] for i in indexes]) for label, key in
                         (("Function", "values"), ("Derivative", "derivative"))], result["variable"], "Value")
        summary = {key: value for key, value in result.items()
                   if key not in ("x", "values", "derivative", "guarded", "unstable", "real_domain")}
        summary.update(points=len(result["x"]), undefined_or_guarded=sum(result["guarded"]), unstable=sum(result["unstable"]))
        self.report(summary)

    def export(self):
        if self.last is None:
            self.status.setText("Evaluate a formula before exporting.")
            return
        target = export_target(self, "Export formula evaluation", "formula.csv", "CSV (*.csv);;JSON (*.json)")
        data = self.last
        if target:
            self.submit(lambda: write_data(target, data, columns=("Input", "Value", "Derivative", "Guarded", "Unstable"),
                                           rows=zip(data["x"], data["values"], data["derivative"], data["guarded"],
                                                    data["unstable"], strict=True)),
                        lambda _: self.status.setText("Evaluation exported."))


def dataset_choices(datasets):
    return [(f"{row['count']:,} observations · {row['id'][:10]} · {istanbul(row['research_cutoff']):%d %b %Y %H:%M}",
             row["id"]) for row in datasets]


def qualification_lines(report):
    observations, times = report["observations"], report["timestamps"]
    coverage, verdict = report["coverage"], report["qualification"]
    links = times["original_receipt_links"]
    exclusions = observations["exclusions"]
    return [f"{report['version']} · {verdict['status'].replace('_', ' ').capitalize()}", verdict["reason"],
            f"Independent verification · {report['verification']['status'].replace('_', ' ').capitalize()}",
            f"Exclusive development cutoff · {report['snapshot']['exclusive_cutoff']}",
            f"Evidence SHA-256 · {report['qualification_sha256']}", "",
            f"Valid completed observations · {observations['valid_completed']:,}",
            f"Provider start / completion timestamps · {times['retained_provider_starts']:,} / {times['retained_provider_completions']:,}",
            f"Original local receipt links · {f'{links:,}' if links is not None else 'Unavailable in this legacy manifest'}",
            f"Local receipt-order reversals within sessions · {times['receipt_order_reversals']:,}", "",
            "Frozen observation exclusions", *(
                [f"{key.replace('_', ' ').capitalize()} · {count:,}" for key, count in exclusions.items()]
                if exclusions else ["Unavailable in this manifest." if exclusions is None else "None recorded."]), "",
            f"Capture-session coverage · {len(coverage['sessions']):,} sessions · Capture completeness unknown",
            f"Identifier discontinuities · {coverage['identifier_discontinuities']:,}",
            f"Timing discontinuities · {coverage['timing_discontinuities']:,}",
            *(f"Session {item['session']} · {item['retained_completed']:,} observations · "
              f"Longest documented run {item['longest_documented_run']:,}\n"
              f"Observed {item['observed_first_start']} to {item['observed_last_receipt']} (UTC)"
              for item in coverage["sessions"]), "", *report["limitations"]]


def render_latex(latex):
    if not latex or len(latex) > 400:
        return None
    try:
        from matplotlib import rc_context
        from matplotlib.font_manager import FontProperties
        from matplotlib.mathtext import math_to_image

        with rc_context({"savefig.transparent": True}), BytesIO() as target:
            math_to_image(f"${latex}$", target, prop=FontProperties(size=15), dpi=105,
                          format="png", color="#DCE8FA")
            return target.getvalue()
    except (ImportError, RuntimeError, ValueError):
        return None


class DataIntelligence(Panel):
    def __init__(self, desktop):
        super().__init__(desktop, "Audit stored evidence and freeze an exact receipt-qualified development cohort.")
        self.cutoff = textbox("ISO-8601 timestamp with UTC offset", DEVELOPMENT_END)
        self.gap = number(1, 86400, 120)
        self.late = number(1, 86400, 120)
        self.form.addRow("Exclusive research cutoff", self.cutoff)
        self.form.addRow("Gap threshold (seconds)", self.gap)
        self.form.addRow("Maximum receipt delay (seconds)", self.late)
        self.button("Audit quality", self.audit)
        self.button("Check storage", self.inspect_storage)
        self.button("Freeze dataset", self.freeze)
        exports = Qt.QGridLayout()
        self.controls.addLayout(exports)
        for index, (name, action) in enumerate((
                ("Export quality report", self.export), ("Export feature evidence", self.export_features),
                ("Export timeline", self.export_timeline), ("Export storage checks", self.export_storage),
                ("Export ingress normalization", self.export_ingress))):
            button = Qt.QPushButton(name)
            button.clicked.connect(action)
            exports.addWidget(button, index // 3, index % 3)
        self.tabs = Qt.QTabWidget()
        self.tabs.addTab(self.output, "Quality summary")
        self.storage_output = Qt.QPlainTextEdit(readOnly=True)
        self.tabs.addTab(self.storage_output, "Storage checks")
        self.storage_report = None
        self.evidence = table(("Classification", "Reason", "Round", "Session", "Istanbul receipt", "Detail"))
        self.gaps = table(("Earlier round", "Later round", "Istanbul from", "Istanbul to", "Seconds", "Different sessions"))
        self.versions = table(("Dataset ID", "Frozen at (Istanbul)", "Cutoff (Istanbul)", "Rounds"))
        for name, widget in (("Issue evidence", self.evidence), ("Historical gaps", self.gaps), ("Dataset versions", self.versions)):
            if widget is self.versions:
                panel = Qt.QWidget()
                layout = Qt.QVBoxLayout(panel)
                self.button("Inspect selected dataset qualification", self.open_qualification, layout)
                self.button("Export selected dataset lineage", self.export_lineage, layout)
                layout.addWidget(widget)
                self.tabs.addTab(panel, name)
            else:
                self.tabs.addTab(widget, name)
        self.feature_filter = choice((("All feature findings", None), ("Quarantined", "quarantined"),
                                      ("Unverified", "unverified")))
        self.feature_page = number(1, 1, 1)
        self.feature_table = table(("Row ID", "Round", "Session", "Feature", "Profile", "Cutoff",
                                    "Available", "Input digest", "Expected input digest", "Stored status",
                                    "Classification", "Reasons"))
        self.feature_filter.setAccessibleName("Feature classification")
        self.feature_page.setAccessibleName("Feature evidence page")
        feature_panel = Qt.QWidget()
        feature_layout = Qt.QVBoxLayout(feature_panel)
        controls = Qt.QFormLayout()
        controls.addRow("Feature classification", self.feature_filter)
        controls.addRow("Evidence page", self.feature_page)
        feature_layout.addLayout(controls)
        self.button("Export fit training features", self.export_fit_features, feature_layout)
        feature_layout.addWidget(self.feature_table)
        self.tabs.addTab(feature_panel, "Feature provenance")
        self.timeline = QualityTimeline()
        self.tabs.addTab(self.timeline, "Quality timeline")
        self.betting_activity = BettingActivity(desktop, lambda: self.cutoff.text().strip())
        self.tabs.addTab(self.betting_activity, "Betting Activity")
        self.feature_filter.currentIndexChanged.connect(lambda: self.display_features(reset=True))
        self.feature_page.valueChanged.connect(lambda: self.display_features())
        self.tabs.setMinimumHeight(310)
        self.layout.addWidget(self.tabs)
        self.filter = choice((("All issue classifications", None), ("Quarantined", "quarantined"),
                              ("Duplicates", "duplicate"), ("Incomplete", "incomplete"), ("Invalid", "invalid"),
                              ("Unverified", "unverified"), ("Valid with limitations", "valid with limitations")))
        self.page = number(1, 1, 1)
        self.form.addRow("Issue classification", self.filter)
        self.form.addRow("Evidence page", self.page)
        self.filter.currentIndexChanged.connect(lambda: self.display_issues(reset=True))
        self.page.valueChanged.connect(lambda: self.display_issues())
        self.last = None

    def _rules(self):
        return QualityRules(self.gap.value(), self.late.value())

    def audit(self):
        cutoff, rules = self.cutoff.text().strip() or None, self._rules()
        self.submit(lambda: quality_report(self.desktop.capture, cutoff, rules=rules), self.display)

    def freeze(self):
        cutoff, rules = self.cutoff.text().strip() or None, self._rules()

        def finished(manifest):
            self.report(manifest)
            self.status.setText(f"Frozen {manifest['count']:,} observations · {manifest['id'][:14]}")
            self.refresh()

        self.submit(lambda: create_dataset(self.desktop.capture, self.desktop.research, cutoff, rules=rules), finished)

    def display(self, result):
        self.last = result
        self.last_reviewed = utc()
        self.desktop.update_dashboard()
        summary = {key: value for key, value in result.items()
                   if key not in ("issues", "gaps", "feature_issues", "timeline", "decision_evidence")}
        if decisions := result.get("decision_evidence"):
            summary["decision_evidence"] = {key: decisions[key] for key in ("round_count", "round_decisions_sha256",
                                                                            "scope", "parsed")}
        self.report(summary)
        self.timeline.load(result["timeline"])
        self.display_issues(reset=True)
        self.display_features(reset=True)
        fill(self.gaps, [(item["previous"], item["current"], str(istanbul(item["start"])), str(istanbul(item["end"])),
                          item["seconds"], item["cross_session"]) for item in result["gaps"][:500]])
        self.status.setText(f"{len(result['issues']):,} observation issues · {len(result['feature_issues']):,} feature findings"
                            f" · {len(result['gaps']):,} gaps · first 500 gaps shown")

    def display_issues(self, reset=False):
        if self.last is None:
            return
        classification = self.filter.currentData()
        items = [item for item in self.last["issues"] if not classification or item["classification"] == classification]
        with QtCore.QSignalBlocker(self.page):
            self.page.setMaximum(max(1, math.ceil(len(items) / 100)))
            if reset:
                self.page.setValue(1)
        offset = (self.page.value() - 1) * 100
        fill(self.evidence, [(item["classification"], item["reason"], item["identifier"], item["session"],
                              str(istanbul(item["first_seen"])), item["detail"]) for item in items[offset:offset + 100]])

    FEATURE_COLUMNS = ("id", "round", "session", "feature", "profile", "cutoff", "available", "input_digest",
                       "expected_input_digest", "validation_status", "classification", "reasons")

    def feature_cells(self, issue):
        return [", ".join(issue[key]) if key == "reasons" else issue[key] for key in self.FEATURE_COLUMNS]

    def display_features(self, reset=False):
        if self.last is None:
            return
        classification = self.feature_filter.currentData()
        items = [issue for issue in self.last["feature_issues"]
                 if not classification or issue["classification"] == classification]
        with QtCore.QSignalBlocker(self.feature_page):
            self.feature_page.setMaximum(max(1, math.ceil(len(items) / 100)))
            if reset:
                self.feature_page.setValue(1)
        offset = (self.feature_page.value() - 1) * 100
        fill(self.feature_table, [self.feature_cells(issue) for issue in items[offset:offset + 100]])

    def export_features(self):
        if self.last is None:
            self.status.setText("Run a quality audit before exporting.")
            return
        target = export_target(self, "Export feature evidence", "feature-evidence.json", "JSON (*.json);;CSV (*.csv)")
        if target:
            data = {key: self.last[key] for key in ("cutoff", "features", "feature_profiles", "feature_issues")}
            self.submit(lambda: write_data(target, data, columns=self.FEATURE_COLUMNS,
                                           rows=(self.feature_cells(issue) for issue in data["feature_issues"])),
                        lambda _: self.status.setText("Feature evidence exported."))

    def export_fit_features(self):
        identifier, accepted = Qt.QInputDialog.getText(self, "Fit training features", "Saved Benchmark or Phase 2 run ID")
        if not accepted or not identifier.strip():
            return
        target = export_target(self, "Export fit training features", "fit-training-features.jsonl",
                               "JSON Lines (*.jsonl)")
        if target:
            def complete(status):
                message = ("Fit training feature lineage exported." if status == "verified_training_design"
                           else "Exported archive status. Training feature lineage is unavailable.")
                self.status.setText(message)

            self.submit(lambda: export_training_features(self.desktop.capture, identifier.strip(), target), complete)

    def export_timeline(self):
        data = self.timeline.view
        if data is None:
            self.status.setText("Run a quality audit before exporting.")
            return
        target = export_target(self, "Export quality timeline", "quality-timeline.json", "JSON (*.json);;CSV (*.csv)")
        columns = ("date", *data["columns"])
        if target:
            self.submit(lambda: write_data(target, data, columns=columns,
                                           rows=([entry[key] for key in columns] for entry in data["days"])),
                        lambda _: self.status.setText("Quality timeline exported."))

    def refresh(self):
        self.submit(lambda: list_datasets(self.desktop.research), lambda datasets: fill(self.versions, [
            (row["id"], str(istanbul(row["created"])), str(istanbul(row["research_cutoff"])), row["count"]) for row in datasets]))

    def export_lineage(self):
        item = self.versions.item(self.versions.currentRow(), 0)
        if item is None:
            self.status.setText("Select a frozen dataset in Dataset versions.")
            return
        identifier = item.text()
        target = export_target(self, "Export dataset lineage", "dataset-lineage.json", "JSON (*.json)")
        if target:
            self.submit(lambda: write_data(target, dataset_lineage(self.desktop.research, identifier)),
                        lambda _: self.status.setText("Dataset lineage exported."))

    def open_qualification(self):
        from ..ai_research import latest_quality_review
        from ..dataset_qualification import qualify

        item = self.versions.item(self.versions.currentRow(), 0)
        if item is None:
            self.status.setText("Select a frozen dataset in Dataset versions.")
            return
        identifier = item.text()
        path = self.desktop.home / "ai-research.sqlite3"

        def work():
            report = qualify(self.desktop.research, identifier)
            return report, latest_quality_review(path, identifier) if path.is_file() else None

        def display(result):
            from .v4_ai_research import open_center

            report, related = result
            dialog = Qt.QDialog(self)
            dialog.setObjectName("datasetQualificationDialog")
            dialog.setWindowTitle("Historical dataset qualification")
            dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.resize(830, 625)
            layout = Qt.QVBoxLayout(dialog)
            output = Qt.QPlainTextEdit(readOnly=True)
            ai = (f"Archived AI research · {related} · Hypotheses remain unverified."
                  if related else "No Codex quality review is archived for this dataset.")
            output.setPlainText("\n".join([ai, "", *qualification_lines(report)]))
            layout.addWidget(output)
            actions = Qt.QHBoxLayout()
            layout.addLayout(actions)

            def export_qualification():
                target = export_target(dialog, "Export verified qualification", "dataset-qualification.json", "JSON (*.json)")
                if target:
                    self.submit(lambda: write_data(target, report), lambda _: self.status.setText("Qualification exported."))

            self.button("Export qualification", export_qualification, actions)
            def review_quality():
                dialog.close()
                open_center(self.desktop, quality_dataset=identifier)

            self.button("Review quality with Codex", review_quality, actions)
            self.button("Close", dialog.close, actions)
            dialog.show()

        self.submit(work, display)

    def inspect_storage(self):
        cutoff = self.cutoff.text().strip() or None

        def display(report):
            self.storage_report = report
            display_report = dict(report, parsed_issues=report["parsed_issues"][:100],
                                  parsed_issues_total=len(report["parsed_issues"]))
            self.storage_output.setPlainText(json.dumps(display_report, indent=2))
            self.tabs.setCurrentWidget(self.storage_output)

        self.submit(lambda: storage_evidence(self.desktop.capture, cutoff), display)

    def export_storage(self):
        if self.storage_report is None:
            self.status.setText("Run the storage checks before exporting.")
            return
        target = export_target(self, "Export storage checks", "storage-checks.json", "JSON (*.json)")
        if target:
            report = self.storage_report
            self.submit(lambda: write_data(target, report), lambda _: self.status.setText("Storage checks exported."))

    def export_ingress(self):
        cutoff = self.cutoff.text().strip() or None
        target = export_target(self, "Export normalization receipts", "ingress-normalization.jsonl", "JSON Lines (*.jsonl)")
        if target:
            self.submit(lambda: export_ingress_receipts(self.desktop.capture, target, cutoff),
                        lambda _: self.status.setText("Ingress normalization exported."))

    def export(self):
        if self.last is None:
            self.status.setText("Run a quality audit before exporting.")
            return
        target = export_target(self, "Export quality report", "quality.json", "JSON (*.json);;CSV (*.csv)")
        data = self.last
        columns = ("classification", "reason", "session", "identifier", "first_seen", "detail")
        if target:
            self.submit(lambda: write_data(target, data, columns=columns,
                                           rows=([row[key] for key in columns] for row in data["issues"])),
                        lambda _: self.status.setText("Quality report exported."))
