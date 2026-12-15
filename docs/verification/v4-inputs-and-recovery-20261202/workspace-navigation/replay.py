from contextlib import closing
from hashlib import sha256
import json
import multiprocessing
import os
from pathlib import Path
import sqlite3
from time import monotonic, sleep

base = Path("build/v4-engineering-next-20261203/workspace-navigation")
fixture = Path("build/v4-closeout-acceptance-20261202/packaged-acceptance-data/databases")


def run():
    base.mkdir()
    os.environ["N_CRASH_DATA_DIR"] = str(base.resolve())
    from PySide6 import QtCore, QtTest, QtWidgets
    from n_crash.gui import Window
    from n_crash.model_provenance import software_identity
    from n_crash.studio.shell import ROUTES, RESEARCH_ROUTES
    from n_crash.storage import connect

    target = base / "databases"
    target.mkdir()
    for name in ("capture.sqlite3", "capture.research-v4.sqlite3"):
        with closing(connect(fixture / name, read_only=True)) as original, closing(sqlite3.connect(target / name)) as copy:
            original.backup(copy)

    app = QtWidgets.QApplication([])
    window = Window(v4=True)
    shell = window.shell
    window.show()
    primary = {
        "Dashboard": None, "Browser": window.embedded_browser.address,
        "Live Monitor": window.tables["Round Tracker"], "Formula Laboratory": window.research_panel,
        "Formula Comparison": window.replay.seek, "Leaderboard": window.leaderboard.grid,
        "Temporal Analysis": None, "Database": None, "Settings": None,
        "Formula Builder": "Evaluate", "Data Intelligence": None,
        "Experiment Manager": "Create draft", "Scientific Verification": "Verify experiment",
        "AI Assistant": "Test connection", "System Health": None,
    }

    def events():
        for _ in range(5):
            app.processEvents()
            sleep(.015)

    def select(button, rectangle):
        assert rectangle.isValid()
        QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton, pos=rectangle.center())
        events()

    def details(body, landmark):
        if isinstance(landmark, str):
            landmark = next((button for button in body.findChildren(QtWidgets.QPushButton)
                             if button.text() == landmark and button.isVisible()), None)
        controls = [widget for widget in body.findChildren(QtWidgets.QPushButton) if widget.isVisible() and widget.text()]
        steps = [{"label": widget.text(), "in_viewport": not widget.visibleRegion().isEmpty(),
                  "enabled": widget.isEnabled()} for widget in controls]
        tabs = [{"name": control.accessibleName(), "first": control.tabText(control.currentIndex()), "count": control.count()}
                for control in body.findChildren(QtWidgets.QTabWidget) if control.isVisible() and control.count()]
        main = {"control_type": landmark.metaObject().className(),
                "in_viewport": not landmark.visibleRegion().isEmpty(),
                "enabled": landmark.isEnabled()} if landmark is not None and landmark.isVisible() else None
        return {"prominent_buttons": steps[:24], "visible_tab_sections": tabs, "chosen_landmark": main}

    deadline = monotonic()+25
    while not window.v4.ready and monotonic() < deadline:
        events()
    assert window.v4.ready and shell.nav.count() == 15
    bounds = window.screen().availableGeometry()
    recorded = []
    try:
        for size, dimensions in (("compact", (960, 640)), ("standard", (min(1320, bounds.width()-32), min(830, bounds.height()-48)))):
            window.move(bounds.topLeft())
            window.resize(*dimensions)
            events()
            assert (window.width(), window.height()) == dimensions
            pages = []
            for index, (name, sections) in enumerate((ROUTES | RESEARCH_ROUTES).items()):
                item = shell.nav.item(index)
                assert item.text() == name and item.toolTip() == name
                shell.nav.scrollToItem(item)
                events()
                position = shell.nav.visualItemRect(item)
                assert shell.nav.viewport().rect().intersects(position)
                select(shell.nav.viewport(), position)
                _, _, tabs = shell.groups[shell.stack.currentIndex()]
                page = shell.stack.currentWidget()
                if tabs is not None and tabs.currentIndex() != 0:
                    select(tabs.tabBar(), tabs.tabBar().tabRect(0))
                assert shell.current_page == sections[0][0] and page.isVisible()
                first = details(page, primary[name])
                if name in {"Formula Builder", "Browser", "Formula Comparison", "Leaderboard"}:
                    assert first["chosen_landmark"], name
                routes = [{"route": sections[0][0], "actions": 1}]
                if tabs is not None:
                    for tab, (route, shown) in enumerate(sections[1:], 1):
                        assert tabs.tabText(tab) == shown
                        select(tabs.tabBar(), tabs.tabBar().tabRect(tab))
                        assert shell.current_page == route, (name, route)
                        routes.append({"route": route, "actions": 2})
                pages.append({"workspace": name, "routes": routes, **first})
            assert len(pages) == 15
            recorded.append({"size": size, "actual_content_pixels": dimensions, "workspaces": pages})
            for special, name in (("registry-entry", "Formula Builder"), ("health-bottom", "System Health")):
                for i in range(shell.nav.count()):
                    if shell.nav.item(i).text() == name:
                        shell.nav.setCurrentRow(i)
                        events()
                        break
                file = base / f"{size}-{special}.png"
                assert window.grab().save(str(file), "PNG")
        evidence = {"build": software_identity(), "scope": "Actual Windows source desktop navigation and first-step controls",
                    "available_logical_screen": [bounds.width(), bounds.height()], "groups": recorded,
                    "screenshots": {path.name: sha256(path.read_bytes()).hexdigest() for path in base.glob("*.png")}}
        (base / "receipt.json").write_text(json.dumps(evidence, indent=2)+"\n", encoding="utf-8")
        print("Workspace routes at both supported sizes verified.")
    finally:
        window.close()
        app.processEvents()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    run()
