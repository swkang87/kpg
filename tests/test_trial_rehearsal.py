"""키보드·화면과 CLI가 같은 합성 자료를 대조한다."""
from time import monotonic, sleep

import pytest

from kpg import trial_protocol
from kpg.evidence import read_record
from kpg.report import sha256
from kpg.trial_handoff import verify_delivery, preview
from kpg.trial_rehearsal import rehearse

pytestmark = pytest.mark.unit


def test_operator_folder_and_controls(tmp_path):
    folder, result = rehearse(tmp_path/"사내 연습")
    keeper = folder.parent
    root = keeper.parent
    info = read_record(root/"rehearsal.json")
    assert info["first_sha256"] == sha256(folder/"trial.json")
    assert not result["holds"] and not result["field_approved"]
    assert result["samples"][0]["independent_outside"] == 3
    assert len(result["sections"]) == 12 and all(s["reference"] and not s["holds"] for s in result["sections"])
    adjusted = read_record(root/info["adjusted"]/"trial.json")
    assert adjusted["summaries"][0]["extent_rate"] == pytest.approx(680/820)
    assert adjusted["first_receipt"] == result["first_receipt"]
    delivery, = (root/"입력자").glob("delivery-*")
    digest = info["delivery"]["sha256"]
    verify_delivery(delivery, digest)
    with pytest.raises(ValueError, match="지문"):
        verify_delivery(delivery, "0"*64)
    (delivery/"extra.bak").touch()
    with pytest.raises(ValueError, match="1개"):
        verify_delivery(delivery, digest)
    assert not list((root/"입력자").rglob("holder.json"))
    holder, = keeper.glob("design-handoff-*/holder.json")
    (holder.parent/"input/.hidden").touch()
    with pytest.raises(ValueError, match="1개"):
        preview(holder)
    (keeper/"processing.json").write_text("changed")
    with pytest.raises(ValueError, match="바뀌"):
        trial_protocol.unseal(keeper/"registry.db", info["trial"], keeper)


def test_gui_rehearsal_and_profile(tmp_path):
    pytest.importorskip("PySide6")
    pytest.importorskip("qtawesome")
    from PySide6.QtWidgets import QApplication
    from kpg.trial_dialog import TrialDialog
    app = QApplication.instance() or QApplication([])
    dialog = TrialDialog()
    dialog.show()
    dialog.fields["output"].setText(str(tmp_path))
    dialog.start.click()
    try:
        end = monotonic()+60
        while dialog.job and monotonic() < end:
            app.processEvents()
            sleep(.02)
        assert not dialog.job and dialog.tabs.currentIndex() == 1, dialog.status.text()
        assert dialog.view.summary.model().rowCount() == 4
        dialog.view.summary.selectRow(3)
        assert dialog.view.details.model().rowCount() == 5
        assert dialog.view.graph.section["line"] == "남측"
        assert not dialog.grab().isNull()
        dialog.tabs.setCurrentIndex(0)
        dialog.action.setCurrentIndex(dialog.action.findData("deliver"))
        assert dialog.ready.isVisible()
        dialog.fields["holder"].setText("holder.json")
        dialog.start.click()
        assert "수신 명세" in dialog.status.text()
    finally:
        if dialog.job:
            dialog.job.wait()
        dialog.close()
