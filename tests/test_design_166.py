"""위치표에 들어갈 줄·단의 재검사와 이전 서식."""
import csv
import json
import pytest
from kpg.road_check import check
from kpg.road_plot import Options
from kpg.report import sha256
from test_design_139 import src

pytestmark = pytest.mark.unit


def test_cells(src,tmp_path):
    folder,record = src.publish(tmp_path,{"횡단면도":Options(columns=2,per_column=1,selection=[2,0])})
    result = check(folder,src)
    assert [(r["세로줄"],r["단"]) for r in result.rows] == [("2","1"),("",""),("1","1")]
    path = folder/"도면측점표.csv"
    def save(rows):
        with path.open("w",encoding="utf-8-sig",newline="") as f:
            csv.writer(f).writerows(rows)
        record["table"]["files"][path.name] = sha256(path)
        (folder/"cad.json").write_text(json.dumps(record),encoding="utf8")
    with path.open(encoding="utf-8-sig",newline="") as f:
        rows = list(csv.reader(f))
    rows[1][-1] = "9"
    save(rows)
    with pytest.raises(ValueError,match="줄·단"):
        check(folder,src)
    save([r[:-2] for r in rows])
    assert check(folder,src).same
