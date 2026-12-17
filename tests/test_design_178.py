"""별도 프로세스에서만 연습판 설정을 바꾼다."""
import subprocess
import os
import sys
from pathlib import Path
import pytest

from kpg import office_trial

pytestmark = pytest.mark.unit


def test_trial_configuration(tmp_path):
    pytest.importorskip("PySide6.QtCore")
    pytest.importorskip("qtawesome")
    with pytest.raises(ValueError, match="합성"):
        office_trial.configure(tmp_path)
    assert office_trial.root is None
    for name, _, file in office_trial.SAMPLES:
        p = tmp_path / "연습과업" / name / file
        p.parent.mkdir(parents=True)
        p.write_bytes(b"{}")
    script = """
import sys
from pathlib import Path
from kpg import office_trial, design_backup
from kpg.road_navigation import _settings
root = Path(sys.argv[1]).resolve()
office_trial.configure(root)
s = _settings()
assert Path(s.fileName()).resolve().is_relative_to(root / "연습설정")
assert design_backup.location() == root / "자동사본"
assert len(s.value("design/recent", [], type=list)) == 4
from PySide6.QtWidgets import QApplication
from kpg.desktop import Window
app = QApplication([])
w = Window()
w.show()
home = w.design_home
home.remember(home.paths[2], "새 과업명")
app.processEvents()
assert home.listing.item(0).text().startswith("03 ")
assert home.listing.visualItemRect(home.listing.item(3)).bottom() < home.listing.viewport().height()
w.close()
s.setValue("design/recent", ["existing"])
s.sync()
office_trial.configure(root)
assert _settings().value("design/recent", [], type=list) == ["existing"]
"""
    subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", script, str(tmp_path)],
                   env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
                   cwd=Path(__file__).resolve().parents[1], check=True, timeout=60)
    assert office_trial.root is None
