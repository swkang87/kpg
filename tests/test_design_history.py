"""합성 편집 폴더를 다른 위치로 옮겨 원판과 편집판을 각각 검산한다."""
from copy import deepcopy
import json
from pathlib import Path
import shutil

import ezdxf
import pytest

from designcore.revisions import fingerprint
from kpg.design_document import Document
from kpg.design_history import restore_history
from kpg.report import sha256

pytestmark = pytest.mark.unit
EXAMPLE = Path(__file__).parents[1] / "examples/design"
LIMITS = dict(cut_m3=30., fill_m3=40., max_gap_m=12., area_jump_m2=2.)


def _read(path):
    return json.loads(path.read_bytes())


def _save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


@pytest.fixture(scope="module")
def road_archive(tmp_path_factory):
    home = tmp_path_factory.mktemp("도로")
    folder = home/"처음 설계"
    folder.mkdir()
    for p in EXAMPLE.glob("road_edit*"):
        shutil.copyfile(p, folder/p.name)
    source = folder/"road_edit.json"
    original = _read(source)
    # 원문의 절대경로는 출처 기록으로만 남겨야 한다.
    original["terrain"]["path"] = str(folder/original["terrain"]["path"])
    _save(source, original)
    doc = Document(source)
    state = deepcopy(doc.initial)
    state.alignment["ips"][1]["radius_m"] = 180
    state.project["profile"][0]["elevation_m"] += .1
    old, changed = doc.baseline, doc.preview(state)
    raw = source.read_bytes()
    saved, report = doc.save(state, home, note="곡선과 시점 조정", limits=LIMITS)
    assert source.read_bytes() == raw and (saved/"input/source.txt").read_bytes() == raw
    assert all(sha256(p) == digest for p, digest in doc.tracked.items())
    shutil.rmtree(folder)
    return saved.rename(home/"옮긴 결과"), report, old, changed


def test_archive_moves_without_sources_and_keeps_original_geometry(road_archive, tmp_path):
    folder, report, old, changed = road_archive
    doc, state, preview, limits, restored = restore_history(folder/"history.json")
    assert report == restored and limits == LIMITS
    assert doc.baseline == old and doc.preview(state) == preview == changed
    assert doc.original_source_sha256 == report["source_sha256"]
    assert doc.initial.alignment["ips"][1]["radius_m"] != state.alignment["ips"][1]["radius_m"]
    assert doc.history_entries[0]["note"] == "곡선과 시점 조정"
    assert doc.history_entries[0]["change_sha256"] == sha256(folder/"changes.json")
    assert all(p.is_relative_to(folder) for p in doc.tracked)
    assert len(list((folder/"input").glob("*.csv"))) == 1
    before = {p: sha256(p) for p in folder.rglob("*") if p.is_file()}
    state.project["profile"][0]["elevation_m"] += .2
    second, report2 = doc.save(state, tmp_path, note="두 번째 수정", limits=limits)
    assert all(sha256(p) == digest for p, digest in before.items())
    assert report2["original_revision"] == report["original_revision"]
    assert report2["original_files"] == report["original_files"]
    assert report2["source_sha256"] == report["source_sha256"]
    assert report2["cut_m3"]["before"] == old["cut_m3"]
    reopened, edited, current, _, _ = restore_history(second/"history.json")
    assert reopened.baseline == old and current == doc.preview(state)
    assert edited == state
    assert [e["revision"] for e in reopened.history_entries] == [report["revision"], report2["revision"]]
    assert reopened.history_entries[0]["saved_at"] < reopened.history_entries[1]["saved_at"]


def test_continuous_site_saves_only_count_successful_publications(tmp_path, monkeypatch):
    doc = Document(EXAMPLE/"site.json")
    state = deepcopy(doc.initial)
    state.project["blocks"][0]["elevation_m"] += .2
    doc.save(state, tmp_path, note="높이 변경")
    with monkeypatch.context() as patch:
        rename = Path.rename

        def failed(source, target):
            if target.name.startswith("design-edit-"):
                assert (source/"history.json").exists()
                raise OSError("발행 실패")
            return rename(source, target)

        patch.setattr(Path, "rename", failed)
        with pytest.raises(OSError):
            doc.save(state, tmp_path, note="실패한 판")
    assert len(doc.history_entries) == 1
    state.project["blocks"][1]["grade_e_pct"] = 1.1
    folder, _ = doc.save(state, tmp_path)
    moved = folder.rename(tmp_path/"별도 컴퓨터")
    restored, edited, preview, limits, _ = restore_history(moved/"history.json")
    assert restored.site and edited.alignment is None and not limits
    assert edited.project["blocks"] == state.project["blocks"]
    assert restored.baseline["rows"] == doc.baseline["rows"]
    assert preview == restored.preview(edited)
    assert preview["rows"] == doc.preview(state)["rows"]
    assert [item["note"] for item in restored.history_entries] == ["높이 변경", ""]


def test_read_only_dxf_references_and_incomplete_quantities(tmp_path):
    project = _read(EXAMPLE/"road.json")
    shutil.copyfile(EXAMPLE/"road_points.csv", tmp_path/"road_points.csv")
    cad = ezdxf.new()
    cad.modelspace().add_lwpolyline([(0, 0), (120, 0)], dxfattribs={"layer": "BASE"})
    cad.saveas(tmp_path/"선형.DXF")
    project["alignment"] = dict(path="선형.DXF", start_sta_m=0, station_interval_m=15, layer="BASE")
    path = tmp_path/"원본.json"
    _save(path, project)
    doc = Document(path)
    state = deepcopy(doc.initial)
    state.project["templates"][state.project["template"]]["right"]["width_m"] = 80
    saved, _ = doc.save(state, tmp_path)
    (tmp_path/"선형.DXF").unlink()
    reopened, stored, preview, _, report = restore_history(saved/"history.json")
    assert stored.alignment is None and reopened.baseline == doc.baseline
    assert not (saved/"input/initial_alignment.json").exists()
    assert preview["cut_m3"] is None and report["cut_m3"]["delta"] is None


@pytest.mark.parametrize("name", ["history.json", "changes.json", "changes.csv", "input/road.json",
                                  "input/alignment.json", "input/initial.json", "input/initial_alignment.json",
                                  "input/source.txt", "input/terrain.csv", "output/ledger.json",
                                  "output/ledger.xlsx", "output/road.json"])
def test_edit_or_remove_archived_file_is_detected(name, road_archive, tmp_path):
    folder = shutil.copytree(road_archive[0], tmp_path/"시험")
    damaged = folder/name
    if name.endswith(".json"):
        with damaged.open("ab") as f:
            f.write(b" " if name != "history.json" else b"0")
    else:
        damaged.unlink()
    with pytest.raises(ValueError):
        restore_history(folder/"history.json")


def _seal(folder, manifest):
    del manifest["history_sha256"]
    _save(folder/"history.json", dict(manifest, history_sha256=fingerprint(manifest)))


@pytest.mark.parametrize("name", ["input/initial.json", "input/road.json", "history.json"])
def test_manifest_cannot_authorize_external_source(name, road_archive, tmp_path, monkeypatch):
    folder = shutil.copytree(road_archive[0], tmp_path/"복사")
    manifest = _read(folder/"history.json")
    if name == "history.json":
        manifest["files"]["../outside"] = "a"*64
    else:
        data = _read(folder/name)
        data["terrain"]["path"] = "../../외부.csv"
        _save(folder/name, data)
        manifest["files"][name] = sha256(folder/name)
    _seal(folder, manifest)
    monkeypatch.setattr(Document, "__init__", lambda *_: pytest.fail("외부 경로가 계산기에 전달됨"))
    with pytest.raises(ValueError):
        restore_history(folder/"history.json")


def test_link_rejected_even_if_contents_match(road_archive, tmp_path):
    folder = shutil.copytree(road_archive[0], tmp_path/"연결")
    terrain = folder/"input/terrain.csv"
    external = terrain.rename(tmp_path/"같은 내용.csv")
    try:
        terrain.symlink_to(external)
    except OSError:
        terrain.hardlink_to(external)
    with pytest.raises(ValueError):
        restore_history(folder/"history.json")


def test_changed_total_detected_even_with_recomputed_file_hashes(road_archive, tmp_path):
    folder = shutil.copytree(road_archive[0], tmp_path/"변경")
    report = _read(folder/"changes.json")
    manifest = _read(folder/"history.json")
    report["cut_m3"]["after"] += 10
    _save(folder/"changes.json", report)
    digest = sha256(folder/"changes.json")
    manifest["files"]["changes.json"] = digest
    manifest["entries"][-1].update(cut_m3=report["cut_m3"]["after"], change_sha256=digest)
    _seal(folder, manifest)
    with pytest.raises(ValueError, match="재계산"):
        restore_history(folder/"history.json")


@pytest.mark.parametrize("change", ["path", "limits", "order", "unknown"])
def test_invalid_metadata_remains_invalid_with_matching_checksum(road_archive, tmp_path, change):
    folder = shutil.copytree(road_archive[0], tmp_path/"입력 검사")
    manifest = _read(folder/"history.json")
    if change == "path":
        report = _read(folder/"changes.json")
        report["ledger"]["previous_path"] = "../다른 판.json"
        _save(folder/"changes.json", report)
        digest = sha256(folder/"changes.json")
        manifest["files"]["changes.json"] = manifest["entries"][-1]["change_sha256"] = digest
    elif change == "limits":
        manifest["limits"]["cut_m3"] = True
    elif change == "order":
        manifest["entries"] *= 2
    else:
        manifest["editing"]["terrain"] = {"path": "../../외부.csv"}
    _seal(folder, manifest)
    with pytest.raises(ValueError):
        restore_history(folder/"history.json")


def test_changed_history_blocks_follow_up_save(road_archive, tmp_path):
    folder = shutil.copytree(road_archive[0], tmp_path/"이동한 판")
    doc, state, *_ = restore_history(folder/"history.json")
    with (folder/"history.json").open("ab") as f:
        f.write(b" ")
    with pytest.raises(ValueError, match="원본"):
        doc.save(state, tmp_path)
    assert not list(tmp_path.glob("design-edit-*"))
