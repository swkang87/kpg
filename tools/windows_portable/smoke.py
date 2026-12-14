"""배포본을 푼 임시 경로에서 실행한다. 이 검사와 합성 자료는 배포하지 않는다."""
from pathlib import Path
import runpy
import sys

import contourpy
import ezdxf
import laspy
import lazrs
import openpyxl
import pyproj
import rasterio
from scipy.spatial import cKDTree
import shapely
from PySide6.QtWidgets import QApplication

from kpg import desktop


def civil_smoke(repo):
    """합성 입력만 저장소에서 만들고 검사는 배포한 런타임과 패키지 안에서 실행한다."""
    from kpg import batch
    from kpg.evidence import verify_result

    sys.path.append(str(repo))
    try:
        from examples.civil_demo import generate
        data = generate(Path("도로 실습"))
    finally:
        sys.path.pop()
    plan = batch.load_plan(data / "도로 대기열.yaml")
    record = batch.read_batch(batch.run_batch(plan, Path("도로 결과")))
    if record["status"] != "completed":
        raise RuntimeError([v["error"] for v in record["items"] if v["status"] == "failed"])
    folders = [Path(item["result"]) for item in record["items"]]
    stats = [verify_result(folder)["summary"] for folder in folders]
    if (stats[1]["candidates"] != 129 or stats[2]["pages"] != 7
            or (folders[2] / "civil_sheets.pdf").stat().st_size < 1000
            or abs(stats[5]["tin_net"] - 197.7) > .001 or not (folders[5] / "volumes.xlsx").is_file()):
        raise RuntimeError("합성 도로 지형지물·도면·토공량 검증 실패")
    print("합성 도로 6개 작업과 도면 PDF, 토공량 XLSX 검증 성공")


def start_smoke(app, window):
    """빠른 시작 화면에서 실제 파일을 읽고 새 판으로 저장한 후 다른 한글 경로에서 연다."""
    from shutil import copytree
    from time import monotonic, sleep
    from kpg.design_start_dialog import StartDialog
    import numpy as np
    from kpg.field_dialog import Settings
    from kpg.design_history import deliverables, open_folder
    from kpg.design_start import create
    if not window.home_design.isEnabled():
        raise RuntimeError("직원용 설계 시작 버튼 확인 실패")
    ui = StartDialog(window)
    ui.show()
    ui.sample.click()
    end = monotonic()+60
    while ui.job and monotonic() < end:
        app.processEvents()
        sleep(.01)
    if ui.job or not ui.chosen or ui.grab().isNull():
        raise RuntimeError("합성 단지 열기 실패 "+ui.status.text())
    doc = create(Path.cwd()/"직원 연습", ui.base, ui.surface, ui.config())
    folder, result = doc.save(doc.initial, doc.source.parent)
    moved = copytree(folder, Path.cwd()/"인계 사본")
    if (open_folder(moved)[2]["cut_m3"] != 1200 or not result["ledger"]["path"]
            or not all((moved/"output"/f).is_file() for f in
                       ("site.dxf", "site_profile.dxf", "site_profile.png", "ledger.xlsx"))):
        raise RuntimeError("단지 종횡단·토적표 인계 실패")
    if len(deliverables(moved, True)) != 3:
        raise RuntimeError("토적표와 종횡단 도면 묶음 확인 실패")
    ui.close()
    ui.example_root.cleanup()
    # 점군을 읽어 계산하기 전 헤더만으로 넓은 범위의 상한을 안내한다.
    source = Path.cwd()/"격자 안내.laz"
    header = laspy.LasHeader(point_format=7, version="1.4")
    header.scales = np.full(3, .001)
    header.add_crs(pyproj.CRS.from_epsg(5187))
    cloud = laspy.LasData(header)
    cloud.x = np.array([-.875, 118.875])
    cloud.y = np.array([-.875, 68.875])
    cloud.z = np.array([30., 30.])
    cloud.write(source)
    form = Settings(window, "terrain", source)
    resolution = form.values["resolution"]
    resolution.setText("0.25")
    form.grid_guide.refresh()
    if "134,400" not in form.grid_guide.info.text() or resolution.text() != "0.25":
        raise RuntimeError("설계 절점 예상치 또는 원래 간격 확인 실패")
    if not form.grid_guide.use.isHidden() or "작업 범위" not in form.grid_guide.info.text():
        raise RuntimeError("지형 모델 격자 유지 안내 실패")
    form.close()
    from kpg.field_tasks import execute
    from kpg.tin_session import open_result
    from kpg.terrain_link import read
    dtm = Path.cwd()/"넓은 지형.tif"
    with rasterio.open(dtm, "w", driver="GTiff", width=480, height=280, count=1, dtype="float32",
                       transform=rasterio.transform.from_origin(200000, 600070, .25, .25), crs="EPSG:5187") as ds:
        ds.write(np.full((280, 480), 30., dtype="float32"), 1)
    form = Settings(window, "tin", dtm)
    form.paths["output"].setText(str(Path.cwd()/"삼각망"))
    for k, v in dict(min_e=200020, min_n=600020, max_e=200024, max_n=600023, margin=1,
                     epsg=5187, datum="연습 기준").items():
        form.values[k].setText(str(v))
    form.grid_guide.refresh()
    if "480점" not in form.grid_guide.info.text():
        raise RuntimeError("삼각망 작업 범위 안내 오류")
    folder = execute("tin", **form.parameters())
    if len(open_result(folder).nodes) != 480 or len(read(folder/"terrain.kpgtin")[0]) != 480:
        raise RuntimeError("삼각망 작업 범위 재개방 오류")
    form.close()
    print("0.53.2 지형 134400칸에서 작업 범위 480점 계산과 삼각망 재개방 확인", flush=True)
    print("53차 단지 시작 화면, 절토 1200 m3, 종횡단과 엑셀 저장 및 한글 경로 이동 확인", flush=True)


def road_smoke():
    """포장된 런타임에서 도로 사본을 재계산하고 도서·비교표까지 대조한다."""
    from shutil import copytree
    from kpg.design_document import Document
    from kpg.design_editor import DesignEditor
    from kpg.design_history import open_folder
    from kpg.design_section import with_edit
    from kpg.design_sheets import check
    from kpg.road_review_page import publish
    from kpg.road_sheets import run
    from kpg.road_sheets_dialog import RoadSheetsDialog

    root = Path.cwd() / "도로 검토"
    doc = Document(Path(__file__).resolve().parents[2] / "examples/design/road_edit.json")
    i = next(i for i, s in enumerate(doc.baseline["sections"])
             if s["station_m"] == 120 and s["face"] == "after")
    state = with_edit(doc.initial, doc.baseline["sections"][i], {"right_width_m": 4.75})
    saved, _ = doc.save(state, root)
    moved = copytree(saved, root / "새 위치" / "작업 사본")
    editor = DesignEditor()
    restored = open_folder(moved)
    editor._mount(restored[0], (moved, restored))
    editor.select(i)
    book = RoadSheetsDialog(editor)
    book.connect_editor(editor)
    book.display(*run(Path(book.source.text()), Path(book.output.text())))
    archived = copytree(book.folder, root/"재개방"/"도로 도서")
    book.close()
    editor.edition = None
    book = RoadSheetsDialog(editor)
    book.connect_editor(editor)
    book.reopen(archived)
    data = book._active()
    page = publish(root, editor, i, data)
    folder = book.folder / "sections"
    _, result = check(folder/"sheets.json", folder/"sheets.dxf", root)
    if (book._station()["face"] != "after" or any(r["status"] != "same" for r in result["rows"])
            or abs(data["fill_m3"]-doc.baseline["fill_m3"]+1.24914811686) > 1e-6
            or not all((page/name).stat().st_size for name in ("review.png", "review.pdf"))):
        raise RuntimeError("편집한 측점과 도서·검산 결과가 다릅니다.")
    book.close()
    editor.close()
    print("59차 한글 경로 도로판 복원, 직후 단면 수정, 도서·검산과 한 장 비교표 확인", flush=True)


def mass_smoke():
    from kpg.design_road import run
    from kpg.road_mass_dialog import MassDialog
    from kpg.road_mass_example import example

    root = Path.cwd() / "공종별 도로 계산"
    path = example(root)
    folder, result = run(path, root)
    view = MassDialog(None, path, root, result)
    view.section.setCurrentIndex(5)
    view.manual["subgrade"][2].setText("0")
    view.note.setText("직후 노상 수동 검산")
    view.save()
    saved, adjusted = run(view.saved, root)
    _, again = run(saved / "input" / "project.json", root)
    if (not result["quantity_complete"] or not (folder / "earthwork.xlsx").is_file()
            or not (saved / "road.dxf").is_file() or not (saved / "fieldbook.csv").is_file()
            or adjusted["sections"] != again["sections"] or result["sections"][4] != again["sections"][4]
            or abs(result["summaries"][0]["cut_m3"] - 1250.1) > 1e-6
            or abs(result["summaries"][0]["fill_m3"] - again["summaries"][0]["fill_m3"] - 8.3) > 1e-6):
        raise RuntimeError("공종별 사본과 수동 보정값 확인 실패")
    from kpg.mass_range_dialog import RangeDialog
    editor = MassDialog(None, view.saved, root, adjusted)
    editor.section.setCurrentIndex(5)
    dialog = RangeDialog(editor)
    dialog.end.setCurrentIndex(6)
    check, field = dialog.fields["asphalt_m"]
    check.setChecked(True)
    field.setText("0.15")
    dialog.reason.setText("포장 두께 조정")
    dialog.preview()
    if not dialog.job or not dialog.job.wait(60000):
        raise RuntimeError("표준횡단 구간 적용 미리보기 실패")
    QApplication.processEvents()
    dialog.save()
    if not editor.saved or not (editor.saved.parent.parent/"구간 전후 비교.csv").is_file():
        raise RuntimeError("구간 변경판 저장 실패 " + dialog.status.text())
    _, changed = run(editor.saved, root)
    rows = changed["sections"]
    if (abs(changed["summaries"][0]["cut_m3"] - 1253) > 1e-6 or rows[4] != adjusted["sections"][4]
            or rows[5]["manual_m2"].get("subgrade") != 0 or abs(rows[7]["cut_m3"] - 73.95) > 1e-6):
        raise RuntimeError("표준횡단 구간 변경과 인접 구간 확인 실패")
    print("81~85차 한글 경로 구간 적용, 수동 0 유지, 연결 구간 및 비교표 재계산 확인", flush=True)
    drawing_smoke(root, folder, saved, editor.saved)
    print("63차 한글 경로 공종별 토적표, 직후 수동 0과 재계산 확인", flush=True)


def comparison_smoke(root, previous, changed):
    from kpg import design_road, road_sheets
    from kpg.mass_compare_page import publish
    from kpg.road_mass_review import MassReview
    from kpg.road_sheets_dialog import RoadSheetsDialog

    folder, _ = road_sheets.run(changed, root, previous=previous/"road_sheets.json")
    result, record = design_road.run(folder/"input/project.json", root)
    review = MassReview(None, result, record, record["sections"][5])
    book = RoadSheetsDialog(review)
    book.connect_editor(review)
    book.reopen(folder)
    book.filter.setCurrentIndex(1)
    book.compare.click()
    panel = book.comparison
    if (panel.current != "S0006" or abs(panel.chart.plot.reading.delta+.03) > 1e-8
            or panel.materials.item(3, 3).text() != "0"):
        raise RuntimeError("직후 당초·변경 중첩과 노상 수동값 확인 실패")
    book.table.selectRow(2)
    panel.pick.click()
    panel.all_changes.click()
    output, count = publish(root, review, book.edition, panel.marked)
    book.ledger.click()
    if (count != 3 or len(list(output.glob("*.png"))) != 3 or not (output/"review.pdf").is_file()
            or book.ledger_index != 7 or "앞 단면" not in panel.status.text()):
        raise RuntimeError("변경·영향 단면 검토서와 토적표 복귀 확인 실패")
    print("86~90차 직후 중첩, 당초·변경 수량, 세 장 PDF와 토적표 복귀 확인", flush=True)


def drawing_smoke(root, folder, saved, changed_project):
    from shutil import copytree
    from kpg import design_road, design_sheets, road_sheets
    from kpg.mass_review_page import publish
    from kpg.road_mass_review import MassReview
    from kpg.road_sheets_dialog import RoadSheetsDialog
    from kpg.sheet_dialog import SheetDialog

    base, _ = road_sheets.run(folder/"input/project.json", root)
    revised, _ = road_sheets.run(saved/"input/project.json", root, previous=base/"road_sheets.json")
    comparison_smoke(root, revised, changed_project)
    moved = copytree(revised, root/"다음 날"/"직후 도서")
    result, record = design_road.run(moved/"input/project.json", root)
    review = MassReview(None, result, record, record["sections"][5])
    book = RoadSheetsDialog(review)
    book.connect_editor(review)
    book.reopen(moved)
    data = book._active()
    page = publish(root, review, 5, data)
    dlg = SheetDialog(book)
    dlg.connect_book(book, book._station())
    drawing = ezdxf.readfile(dlg.original.with_suffix(".dxf"))
    panel = next(e for e in drawing.modelspace().query("LWPOLYLINE") if e.has_xdata("KPG_XS")
                 and [t.value for t in e.get_xdata("KPG_XS")][1:] == ["S0006", "design"])
    panel[1] = (panel[1][0], panel[1][1]-.2)
    drawing.saveas(root/"수정 사본.dxf")
    dlg.drawing.setText(str(root/"수정 사본.dxf"))
    dlg.results[1] = design_sheets.check(dlg.original, root/"수정 사본.dxf", root)
    dlg._display()
    dlg.edit_selected()
    editor = review.editor()
    if (not dlg.return_station or dlg.return_station["face"] != "after" or
            dlg.report["rows"][5]["status"] != "changed" or editor.section.currentIndex() != 5 or
            float(editor.manual["subgrade"][2].text()) != 0 or not (page/"review.pdf").is_file() or
            abs(data["stations"][6]["delta_cumulative_m3"] - 8.30) > 1e-6):
        raise RuntimeError("공종별 도서 재개방과 검산·복귀 확인 실패")
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    review.find.setText("40")
    QTest.keyClick(review.table, Qt.Key_PageUp)
    if review.index != 4:
        raise RuntimeError("직전 단면 이동 실패")
    QTest.keyClick(review.find, Qt.Key_PageDown)
    review.find.setText("40 직후")
    if review.index != 5 or not review.edit_button.isEnabled():
        raise RuntimeError("직후 단면 검색 실패")
    editor.series.setChecked(True)
    editor.item.setCurrentIndex(editor.item.findData("subgrade"))
    field = editor.manual["subgrade"][2]
    field.clear()
    QTest.keyClick(field, Qt.Key_Return)
    if editor.index != 6 or editor.pending != {5: None} or editor.saved:
        raise RuntimeError("한 항목 입력 중 단면 이동 또는 임시값 확인 실패")
    editor.note.setText("자동 복원")
    editor.save()
    _, restored = design_road.run(editor.saved, root)
    if editor.saved_index != 5 or restored["sections"][5]["area_m2"]["subgrade"] != 1.66:
        raise RuntimeError("한 항목 입력 후 자동 복원 실패")
    print("65차 한글 경로에서 직전·직후 이동, 검색, 연속 입력과 자동 면적 복원 확인", flush=True)
    mass_tools_smoke(root, review, book)
    for win in (editor, dlg, book, review):
        win.close()
    print("64차 한글 경로 두 계산판 재개방, 직후 단면 수정 검산, 토적표 복귀와 비교표 확인", flush=True)


def mass_tools_smoke(root, review, book):
    from kpg import design_road, design_sheets, mass_forms, mass_selection
    from kpg.mass_adjust_dialog import Adjustment
    from kpg.mass_form_dialog import FormDialog
    from kpg.mass_selection_dialog import SelectionDialog
    data = book._active()
    editor = review.editor()
    d = Adjustment(editor)
    d.item.setCurrentIndex(d.item.findData("subgrade"))
    d.export()
    w = openpyxl.load_workbook(d.output)
    w.active["J9"] = "복원"
    path = root/"한 단면 복원.xlsx"
    w.save(path)
    w.close()
    d.load(path)
    if d.keys != [5] or d.chosen or d.apply.isEnabled():
        raise RuntimeError("엑셀 변경 후보 또는 최초 선택 확인 실패")
    d.check_all(True)
    d.note.setText("한글 경로 엑셀 사본 확인")
    d.save()
    _, result = design_road.run(editor.saved, root)
    if abs(result["sections"][6]["fill_m3"] - 8.3) > 1e-6:
        raise RuntimeError("엑셀 자동 복원 실패")
    tools = Adjustment(editor)
    tools.tabs.setCurrentIndex(1)
    tools.first.setCurrentIndex(tools.first.findData("subgrade"))
    tools.method.setCurrentIndex(tools.method.findData("clear"))
    tools.propose()
    tools.check_all(True)
    if tools.after[6]["fill_m3"] != result["sections"][6]["fill_m3"]:
        raise RuntimeError("보조기능 복원과 엑셀 결과가 다릅니다.")
    form = FormDialog(review)
    form.write(False)
    table = openpyxl.load_workbook(form.folder/"quantities.xlsx", data_only=True)
    comparison = openpyxl.load_workbook(book.folder/mass_forms.CHANGE_FILE, data_only=True)
    if (abs(table.worksheets[0]["C7"].value-review.record["summaries"][0]["volume_m3"]["subgrade"]) > 1e-6
            or abs(comparison["노상"]["H10"].value+8.30)>1e-6):
        raise RuntimeError("설계변경 검산과 계산서 양식 확인 실패")
    table.close()
    comparison.close()
    sections = SelectionDialog(book, book.edition, data, "S0006")
    sections.select_ids({"S0004","S0006","S0007"})
    out, record = mass_selection.publish(book.edition, sections.ids, root)
    _, checked = design_sheets.check(out/"sheets.json",out/"sheets.dxf",root)
    if ([r["interval_status"] for r in checked["rows"]] != ["start","start","same"]
            or not (out/"sheets.pdf").is_file() or record["cut_m3"] is not None):
        raise RuntimeError("선택 횡단면도와 누락 구간 확인 실패")
    selection_smoke(root, book, sections, out)
    for view in (editor, d, tools, form, sections):
        view.close()
    print("66~70차 한글 경로 엑셀 입출력, 구간 보조기능, 설계변경, 양식과 선택 도면 검산 확인", flush=True)


def selection_smoke(root, book, sections, out):
    from shutil import copytree
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from kpg.sheet_dialog import SheetDialog

    moved = copytree(out, root/"다음 날"/"선택 횡단")
    sections.load_folder(moved)
    drawing = ezdxf.readfile(moved/"sheets.dxf")
    panel = next(e for e in drawing.modelspace().query("LWPOLYLINE") if e.has_xdata("KPG_XS")
                 and [t.value for t in e.get_xdata("KPG_XS")][1:] == ["S0002", "design"])
    panel[1] = (panel[1][0], panel[1][1]-.2)
    copy = root/"선택 횡단 직후 수정.dxf"
    drawing.saveas(copy)
    dialog = SheetDialog(sections)
    dialog.connect_book(book, None, selection=sections.link)
    dialog.drawing.setText(str(copy))
    def finish():
        if not dialog.job or not dialog.job.wait(60000):
            raise RuntimeError("선택 횡단 검산 또는 검토서 작업 실패")
        QApplication.processEvents()
        if dialog.job or not dialog.report:
            raise RuntimeError(dialog.status.text())

    dialog.start()
    finish()
    dialog.filter.setCurrentIndex(1)
    dialog.overlay.click()
    p = dialog.panel
    if not p.plot.trace or abs(p.plot.reading.delta+.02) > 1e-9 or p.before.isEnabled():
        raise RuntimeError("변경부 횡거리와 표고 차이 확인 실패")
    p.after.click()
    if p.row["station_m"] != 50 or p.amounts.cells[2][3].text() != "-0.064375":
        raise RuntimeError("앞 구간 물량 확인 실패")
    p.before.click()
    dialog.scope.setCurrentIndex(1)
    dialog.save_review.click()
    finish()
    if not dialog.published or any((dialog.published/name).stat().st_size < 1000
                                   for name in ("review.pdf", "S0002.png", "S0003.png")):
        raise RuntimeError(dialog.status.text())
    print("72~75차 원선 중첩, 표고차, 앞뒤 구간과 두 장 검토서 PDF·PNG 확인", flush=True)
    first_review = dialog.published
    panel[1] = (panel[1][0], panel[1][1]+.1)
    swap = root/"CAD 임시 파일.dxf"
    drawing.saveas(swap)
    swap.replace(copy)
    if dialog._validate_files() or dialog.report or dialog.back.isEnabled():
        raise RuntimeError("교체된 사본에서 이전 결과가 남았습니다")
    dialog.generate.click()
    finish()
    if (not p.row or p.row["face"] != "after" or abs(p.plot.reading.delta+.01) > 1e-9
            or abs(dialog.report["rows"][2]["delta_fill_m3"]+.0321875) > 1e-9):
        raise RuntimeError("같은 측점의 변경 위치 복원 실패")
    tools = dialog.tools
    tools.following.click()
    if not p.row or p.row["station_m"] != 50:
        raise RuntimeError("영향 구간 이동 실패")
    tools.pin.click()
    tools.find.setText("원 S0006")
    QTest.keyClick(tools.find, Qt.Key_Return)
    tools.pin.click()
    if p.row["id"] != "S0002" or len(tools.picks) != 2 or dialog.scope.currentIndex() != 2:
        raise RuntimeError("원 단면 찾기와 두 단면 담기 실패")
    dialog.save_review.click()
    finish()
    if (not dialog.published or not (first_review/"review.pdf").exists() or
            not all((dialog.published/name).exists() for name in ("review.pdf", "S0002.png", "S0003.png"))):
        raise RuntimeError("표시한 단면 검토서 저장 실패")
    print("76~80차 한글 경로 재검산, 측점 검색, 변경 이동과 담은 단면 검토서 확인", flush=True)
    QTest.keyClick(dialog.table, Qt.Key_Return)
    rows = dialog.report["rows"]
    if (not dialog.return_station or dialog.return_station["sheet_id"] != "S0006"
            or dialog.return_station["face"] != "after" or len(dialog.model.rows) != 2
            or abs(rows[1]["delta_fill_m2"]+.0064375) > 1e-9
            or abs(rows[2]["delta_fill_m3"]+.0321875) > 1e-9):
        raise RuntimeError("선택 도면 검산과 원 단면 복귀 실패")
    dialog.close()
    print("71차 한글 경로 발췌 도면 재개방, 수정 검산과 직후 원 단면 복귀 확인", flush=True)


def plan_mass_smoke():
    from shutil import copytree
    from kpg import design_road, plan_mass, plan_sample, plan_task, road_sheets
    from kpg.plan_mass_dialog import PlanMassDialog
    from kpg.road_drawing_changes import _read
    from kpg.road_mass_dialog import MassDialog

    root = Path.cwd()/"계획 연결"
    root.mkdir()
    plan_sample.sample(root)
    base, spec = plan_task.read(root/"plan.json")
    spec["section"] = plan_sample.sample_section()
    spec["width"]["side"] = "left"
    folder, _ = plan_task.publish(base, spec, root)
    preview = PlanMassDialog(None, plan_mass.prepare(folder/"road.json"))
    preview.table.selectRow(7)
    preview.save()
    if not preview.saved or "-4.8482" not in preview.position.text():
        raise RuntimeError("계획 단면 또는 사면 끝 연결 실패 " + preview.info.text())
    original, book = road_sheets.run(preview.saved, root)
    _, result = design_road.run(preview.saved, root)
    editor = MassDialog(None, preview.saved, root, result)
    editor.section.setCurrentIndex(5)
    editor.fields["total_m"].setText("0.38")
    editor.note.setText("계획 포장 변경")
    editor.save()
    if not editor.saved:
        raise RuntimeError(editor.info.text())
    out, changed = road_sheets.run(editor.saved, root, previous=original/"road_sheets.json")
    moved = copytree(out, root/"변경 도서")
    data = _read(moved/"road_sheets.json", reopen=True)
    _, fresh = design_road.run(moved/"input/project.json", root)
    if (len(data["stations"]) != 11 or abs(book["cut_m3"]-131.509217327) > 1e-6
            or changed["cut_m3"] <= book["cut_m3"] or not (moved/"design-change.xlsx").is_file()
            or abs(fresh["summaries"][0]["cut_m3"]-changed["cut_m3"]) > 1e-6
            or abs(fresh["summaries"][0]["waste_m3"]-30.) > 1e-6):
        raise RuntimeError("계획에서 공종별 변경 도서 연결 실패")
    print("91~100차 한글 경로 현황 DXF, 좌측 확장 11단면, 변경 도서 이동 및 재계산 확인", flush=True)


def site_parts_smoke():
    """설치 없는 Windows 실행판에서 두 블록을 수정·저장한 뒤 한글 경로에서 대조한다."""
    from copy import deepcopy
    from shutil import copytree
    from kpg.design_document import Document
    from kpg.design_editor import DesignEditor
    from kpg.design_history import open_folder
    from kpg.site_review_dialog import SiteReviewDialog, remember
    from kpg.site_review_page import publish
    from kpg.report import sha256

    root = Path.cwd() / "단지 수량 검토"
    doc = Document(Path(__file__).resolve().parents[2] / "examples/design/site.json")
    state = deepcopy(doc.initial)
    state.project["blocks"][0]["elevation_m"] += .1
    folder, _ = doc.save(state, root)
    remember(sha256(folder/"history.json"), doc.preview(state)["rows"][2])
    moved = copytree(folder, root/"사본 이동"/"편집한 판")
    restored = open_folder(moved)
    editor = DesignEditor()
    editor._mount(restored[0], (moved, restored))
    view = SiteReviewDialog(editor)
    view.tabs.setCurrentIndex(1)
    view.locator.grab()
    if not view.hit or abs(view.hit["offset_m"]+12) > 1e-8 or abs(view.hit["cut_height_m"]-.894) > 1e-8:
        raise RuntimeError("도심 종단과 횡단 교점 불일치")
    view.junction.click()
    view.pick("변경분")
    if (editor.selected_key != ("B1", 20, "single") or view.selected() != list(range(8))
            or abs(editor.record["cut_m3"]-581.4274257097) > 1e-6):
        raise RuntimeError("단지 사본의 측선 선택 또는 수량 불일치")
    out = publish(root, editor, view.review, [9, 2])
    book = openpyxl.load_workbook(out/"ledger.xlsx", read_only=True)
    try:
        if (abs(book["블록별 토량"]["H3"].value+66) > 1e-6
                or book["단면별 본체와 사면"]["A7"].value != "S0003"
                or not all((out/p).stat().st_size for p in ("review.pdf", "site.dxf", "S0003.png", "S0010.png"))):
            raise RuntimeError("단지 수량 대조 출력물 불일치")
    finally:
        book.close()
    view.accept()
    editor.close()
    print("KPG site review OK / 16 sections / 8 changes / B1 20 m / -66 m3")


def ground_smoke():
    from shutil import copytree
    from kpg.design_editor import DesignEditor
    from kpg.design_history import open_folder
    from kpg.ground_example import example
    from kpg.ground_review import reference
    from kpg.ground_review_dialog import GroundDialog
    from kpg.report import sha256
    from kpg.site_review_dialog import remember

    root = Path.cwd()/"지반선 대조"
    doc = example(root)
    folder, _ = doc.save(doc.initial, root)
    remember(sha256(folder/"history.json"), doc.baseline["sections"][3])
    moved = copytree(folder, root/"옮긴 판")
    restored = open_folder(moved)
    editor = DesignEditor()
    editor._mount(restored[0], (moved, restored))
    view = GroundDialog(editor)
    view.ref = reference(editor.doc, editor.state, editor.doc.files["alignment"], "지형선", 3.)
    view.set_survey(root/"검산.csv")
    view.reference_file = (editor.doc.files["alignment"], "지형선", 3., sha256(editor.doc.files["alignment"]))
    view.move(0)
    data = view.chart.data
    if (view.index != 3 or view.grab().isNull() or len(data["samples"]) != 4
            or "보간 칸 영향" not in {k for a, b, k in data["tin"]}
            or abs(data["samples"][-1]["dxf_error_m"]-.24) > 1e-6
            or abs(data["samples"][-1]["tin_error_m"]) > 1e-6):
        raise RuntimeError("한글 경로에서 지반선·측구 대조 실패")
    from kpg.ground_range import compare
    from kpg.ground_book import publish
    from kpg.ground_range_dialog import RangeDialog
    batch = RangeDialog(view)
    batch.result = compare(view.engine, view.rows, 0, 10, view.ref, view.points)
    batch.show_rows()
    output = publish(root, batch.result, view.sources(), verify=view.verify)
    book = openpyxl.load_workbook(output/"ground_review.xlsx", read_only=True)
    try:
        if (batch.table.rowCount() != 11 or book["실측 대조"].max_row != 45
                or abs(book["검토 요약"]["B6"].value-126.10086135) > 1e-6):
            raise RuntimeError("선택 측선 구간 대조 실패")
    finally:
        book.close()
    batch.reject()
    view.accept()
    editor.close()
    print("KPG range review OK / 11 sections / 44 common points")
    print("KPG ground review OK / 30 m / 0.24 m")


def office_smoke():
    from kpg.office_kit import run
    root = Path("사무실 시험")
    _, inventory = run("inventory", root)
    _, benchmark = run("benchmark", root, sizes=[2000])
    folder, demo = run("demo", root)
    _, replay = run("compare", root, config=folder/"inputs"/"compare.json")
    if (len(inventory["steps"]) != 15 or benchmark["runs"][0]["faces"] != 3762
            or not benchmark["runs"][0]["peak_mib"] or demo != replay or replay["holds"]
            or abs(replay["terrain"][4]["net_m3"]-6.) > 1e-6):
        raise RuntimeError("작업 대응표·점군 성능·정밀도 대조 실패")
    from kpg.precision_files import Selection
    from kpg.precision_grid import Grid
    src = folder/"inputs"
    selected = Selection(src/"A.las", src/"B.las", demo["datum"], src/"sections.csv", steps=(.25,), limit=.1)
    out, result = run("files", root, config=selected)
    _, rerun = run("compare", root, config=out/"inputs"/"compare.json")
    heights = [Grid(out, layer).read([200005.125], [600002.125])[0, 0] for layer in result["layers"]]
    if (result != rerun or len(result["ranking"]) != 6 or len(result["candidates"]) != 75
            or not abs(heights[1]-heights[0]-.1) < 1e-6 or not (out/"recheck.csv").is_file()):
        raise RuntimeError("직접 고른 지형 재계산과 지도 높이차 확인 실패")
    print("0.57.1 한글 경로에서 두 지형 재계산, 6단면 검토, 후보 75점, 지도 높이차 확인", flush=True)


def smoke():
    if rasterio.crs.CRS.from_epsg(5187).to_epsg() != 5187 or not laspy.LazBackend.detect_available():
        raise RuntimeError("좌표계 또는 LAZ 처리 구성 확인 실패")
    app = QApplication(["KPG"])
    desktop.apply_style(app)
    window = desktop.Window()
    window.show()
    app.processEvents()
    if not window.isVisible() or window.grab().isNull():
        raise RuntimeError("KPG 데스크톱 표시 실패")
    start_smoke(app, window)
    road_smoke()
    mass_smoke()
    plan_mass_smoke()
    site_parts_smoke()
    ground_smoke()
    office_smoke()
    window.close()
    app.processEvents()
    demo = Path(__file__).resolve().parents[2] / "examples/quality_demo.py"
    runpy.run_path(str(demo))["generate"](Path("합성 자료"))
    civil_smoke(demo.parents[1])


if __name__ == "__main__":
    runtime = Path(sys.executable).resolve().parent
    if not sys.flags.isolated or not all(Path(p).resolve().is_relative_to(runtime) for p in sys.path):
        raise RuntimeError("외부 환경을 참조합니다")
    if not any((runtime / "packages/PySide6").rglob("qwindows.dll")):
        raise RuntimeError("Qt Windows 플러그인이 없습니다")
    smoke()
