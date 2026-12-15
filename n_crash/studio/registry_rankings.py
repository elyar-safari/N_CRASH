"""Archived matched evaluation filters in the Leaderboard workspace."""

from datetime import date

from PySide6 import QtCore, QtWidgets as Qt

from ..registry_features import GROUP_LABELS
from ..registry_history import METRICS, groups, jobs, open_study, ranking
from .components import table
from .v4_widgets import Panel, choice, fill, replace_choices, textbox


class RegistryRankings(Panel):
    def __init__(self, desktop, initial=None):
        super().__init__(desktop, "Ranks one archived study at a time on identical scored Istanbul dates and outcomes.")
        self.archive = self.verification = None
        self.request_generation = 0
        self.jobs = []
        self.initial = initial
        self.dataset = choice([("All frozen datasets", None)])
        self.study = choice([("Choose a saved evaluation", None)])
        self.domain = choice([])
        self.metric = choice([])
        self.version = choice([("All formula versions", None)])
        self.features = choice([("Any feature group", None), *((value, key) for key, value in GROUP_LABELS.items())])
        self.verdict = choice([("Any verification status", None), *((value, value) for value in (
            "Unverified", "Reproducible", "Verification rejected", "Scientifically validated"))])
        self.start_date, self.end_date = textbox("YYYY-MM-DD"), textbox("YYYY-MM-DD")
        for label, widget in (("Immutable dataset", self.dataset), ("Archived study", self.study), ("Outcome domain", self.domain),
                              ("Metric", self.metric), ("Formula version", self.version), ("Feature group", self.features),
                              ("Verification status", self.verdict), ("First Istanbul date", self.start_date),
                              ("Last Istanbul date", self.end_date)):
            self.form.addRow(label, widget)
            widget.setAccessibleName(f"Leaderboard {label}")
        self.button("Apply historical filters", self.apply)
        self.reload = self.button("Reload archived studies", self.refresh)
        self.grid = table(("Formula", "Version", "Feature groups", "Metric on shared rows", "Verification"))
        self.grid.horizontalHeader().setSectionResizeMode(0, Qt.QHeaderView.ResizeMode.Stretch)
        self.layout.addWidget(self.grid, 1)
        self.dataset.currentIndexChanged.connect(self.choose_dataset)
        self.study.currentIndexChanged.connect(self.choose_study)
        self.domain.currentIndexChanged.connect(self.choose_domain)
        self.refresh()

    def refresh(self):
        self.submit(lambda: jobs(self.desktop.research), self.show_studies)

    def show_studies(self, rows):
        self.jobs = rows
        identities = sorted({row["dataset"] for row in rows if row["dataset"]})
        replace_choices(self.dataset, [("All frozen datasets", None), *((value, value) for value in identities)])
        self.choose_dataset()

    def choose_dataset(self):
        selected = self.dataset.currentData()
        replace_choices(self.study, [("Choose a saved evaluation", None), *(
            (f"{row['name']} · {row['id'][:10]}", row["id"]) for row in self.jobs
            if not selected or selected == row["dataset"])])
        if self.initial:
            index = self.study.findData(self.initial)
            if index >= 0:
                with QtCore.QSignalBlocker(self.study):
                    self.study.setCurrentIndex(index)
                self.initial = None
        self.choose_study()

    def choose_study(self):
        identifier = self.study.currentData()
        self.archive = self.verification = None
        fill(self.grid, ())
        if identifier is None:
            self.status.setText("Choose a saved evaluation.")
            return

        def opened(result):
            if identifier != self.study.currentData():
                return
            self.archive, self.verification = result
            replace_choices(self.domain, [(kind.title(), kind) for kind in groups(self.archive)])
            self.choose_domain()

        self.submit(lambda: open_study(self.desktop.research, identifier), opened)

    def choose_domain(self):
        if not self.archive or not self.domain.currentData():
            return
        domain = self.domain.currentData()
        versions = sorted({str(row["formula_version"]) for row in groups(self.archive)[domain]["candidates"]})
        replace_choices(self.version, [("All formula versions", None), *((value, value) for value in versions)])
        replace_choices(self.metric, [(value, value) for value in METRICS[domain]])
        self.apply()

    def apply(self):
        if not self.archive:
            self.status.setText("Choose an archived study before applying filters.")
            return
        try:
            first = date.fromisoformat(self.start_date.text()) if self.start_date.text() else None
            last = date.fromisoformat(self.end_date.text()) if self.end_date.text() else None
        except ValueError:
            self.status.setText("Enter Istanbul dates as YYYY-MM-DD.")
            return
        archive, verification = self.archive, self.verification
        self.request_generation += 1
        generation = self.request_generation
        domain, metric = self.domain.currentData(), self.metric.currentData()
        options = dict(version=self.version.currentData(), group=self.features.currentData(), start=first, end=last,
                       status=self.verdict.currentData(), dataset=self.dataset.currentData())

        def display(result):
            if self.archive is not archive or self.domain.currentData() != domain or generation != self.request_generation:
                return
            self.last_result = result
            self.grid.setHorizontalHeaderItem(3, Qt.QTableWidgetItem(result["metric"]))
            fill(self.grid, [(row["name"], row["version"], ", ".join(GROUP_LABELS.get(key, key) for key in row["groups"]),
                             f"{row['metric']:.9g}", row["verification"]) for row in result["scores"]])
            self.status.setText(f"{result['rows']:,} shared of {result['total_holdout']:,} archived holdout rows · "
                                f"cohort {result['comparison_sha256'][:12]} · dataset {result['dataset'][:12]}")

        self.submit(lambda: ranking(archive, verification, domain, metric, **options), display)
