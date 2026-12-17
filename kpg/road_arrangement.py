"""횡단면도 배치 번호는 같은 과업 저장판 안에서만 공유한다."""
from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from designcore.revisions import fingerprint
from .design_task import _file, _save, _verify_inputs
from .road_link import outside
from .road_plot import Options, caption
from .road_publication import project_key


class Arrangements:
    def __init__(self, source, parent):
        self.source = source
        self.key = fingerprint(dict(project=project_key(source), revision=source.revision,
                                    input=source.tracked[source.path]))
        self.root = Path(parent).resolve()/"도면배치"/self.key

    def numbers(self):
        protected = self.source.path.parent
        if protected.name == "input":
            protected = protected.parent
        outside(self.root, protected)
        if self.root.resolve() != self.root:
            raise ValueError("연결된 폴더에는 배치를 저장할 수 없습니다.")
        if not self.root.exists():
            return []
        return sorted(int(p.stem) for p in self.root.glob("[0-9][0-9][0-9].json") if int(p.stem))

    def _slot(self, number):
        if type(number) is not int or not 1 <= number <= 999:
            raise ValueError("배치 번호는 1~999 사이로 지정하세요.")
        _verify_inputs(self.source.tracked)
        self.numbers()
        return self.root/f"{number:03}.json"

    def save(self, number, cfg, index):
        path = self._slot(number)
        record = dict(version=1, key=self.key, number=number, options=asdict(cfg),
                      index=index, station=caption(self.source.rows[index]))
        self.root.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=self.root) as tmp:
            temp = Path(tmp)/"layout.json"
            _save(temp, dict(record=record, sha256=fingerprint(record)))
            try:
                path.hardlink_to(temp)
            except FileExistsError as exc:
                raise ValueError("이미 저장된 번호입니다. 다른 번호를 지정하세요.") from exc

    def read(self, number):
        path = _file(self._slot(number))
        if path.stat().st_size > 65536:
            raise ValueError("배치 파일 크기를 확인하세요.")
        data = json.loads(path.read_bytes())
        record = data["record"]
        if (fingerprint(record) != data["sha256"] or record["version"] != 1
                or record["key"] != self.key or record["number"] != number):
            raise ValueError("배치 내용이 바뀌었거나 저장판 또는 번호가 다릅니다.")
        index = record["index"]
        if (type(index) is not int or not 0 <= index < len(self.source.rows)
                or record["station"] != caption(self.source.rows[index])):
            raise ValueError("배치를 저장한 측점이 다릅니다.")
        return Options(**record["options"]), index
