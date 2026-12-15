from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from time import perf_counter, sleep
from unittest.mock import patch


def run(output, size):
    from PySide6 import QtCore, QtTest, QtWidgets

    from n_crash import gui
    from n_crash.formula_builder import Formula
    from n_crash.formula_registry import save_user_formula, user_formula_versions
    from n_crash.model_provenance import software_identity

    app = QtWidgets.QApplication([])
    window = gui.Window(v4=True)
    window.resize(*size)
    window.show()

    def wait(check):
        end = perf_counter() + 16
        while perf_counter() < end:
            app.processEvents()
            if value := check():
                return value
            sleep(.01)
        raise AssertionError('The Formula Builder fixture did not finish.')

    def activate(label):
        button = next(item for item in workspace.findChildren(QtWidgets.QPushButton) if item.text() == label)
        assert button.isVisible() and button.isEnabled()
        QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)

    try:
        wait(lambda: window.v4.ready)
        window.open_page('Formula Builder')
        workspace = window.v4.formula
        original = save_user_formula(window.v4.research, Formula('Preserved reference', '2*x+1'))
        before = sha256(window.v4.research.read_bytes()).hexdigest()
        workspace.name.setText('Domain desktop fixture')
        workspace.parameter_text.clear()
        workspace.parameter_text.editingFinished.emit()
        workspace.expression.setPlainText('sqrt((x-1)*(x+2)) + log1p(x) + asin(x/3)')
        workspace.low.setValue(-4)
        workspace.high.setValue(4)
        activate('Evaluate')
        result = wait(lambda: workspace.last)
        interval = result['real_domain']
        assert interval['feasible'] == '[1, 3]' and interval['excluded'] == '[-4, 1) ∪ (3, 4]'
        assert workspace.domain.isVisible() and interval['feasible'] in workspace.domain.text()
        assert interval['excluded'] in workspace.domain.text()
        wait(lambda: workspace.domain.height() >= workspace.domain.heightForWidth(workspace.domain.width()))
        assert [series[0] for series in workspace.chart.last_plot[0]] == ['Function', 'Derivative']
        assert workspace.grab().save(str(output / 'formula-builder-domain.png'))
        exported = output / 'formula-with-domain.json'
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(exported), 'JSON (*.json)')):
            activate('Export evaluation')
        wait(lambda: workspace.status.text() == 'Evaluation exported.')
        assert json.loads(exported.read_bytes()) == json.loads(json.dumps(result))

        workspace.expression.setPlainText('a/x')
        workspace.parameter_text.setText('a,0,5,1')
        workspace.mode.setCurrentIndex(workspace.mode.findData('protected'))
        activate('Evaluate')
        guarded = wait(lambda: workspace.last if workspace.last is not result else None)
        assert guarded['real_domain']['status'] == 'protected' and any(guarded['guarded'])
        assert 'guard flags' in workspace.domain.text()
        assert [(identifier, version) for identifier, version, _ in user_formula_versions(window.v4.research)] == [original]
        after = sha256(window.v4.research.read_bytes()).hexdigest()
        assert before == after
        receipt = {'scope': 'Actual Windows source Formula Builder with mouse-driven Evaluate and JSON export',
                   'build': software_identity(), 'interval': interval, 'chart_series': ['Function', 'Derivative'],
                   'exact_export_matches_displayed_result': True, 'selected_coordinate_count': len(result['x']),
                   'desktop_content_size': [window.width(), window.height()],
                   'protected_guard_count': sum(guarded['guarded']), 'preserved_source_sha256': after,
                   'existing_formula_version_preserved': True}
        (output / 'receipt.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    finally:
        window.close()
        app.processEvents()


if __name__ == '__main__':
    output = Path(sys.argv[1]).resolve()
    output.mkdir(parents=True, exist_ok=False)
    os.environ['N_CRASH_DATA_DIR'] = str(output)
    size = tuple(map(int, sys.argv[2:])) or (1320, 768)
    run(output, size)
