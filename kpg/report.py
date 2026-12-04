import csv
from datetime import datetime, timezone
from hashlib import file_digest
from pathlib import Path
import tempfile

from . import __version__
from .config import InputError, decoded


def sha256(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def write_csv(path, fields, rows):
    # CSV는 사람이 Excel로 여는 표다. BOM이 없으면 한국어 Windows의 Excel이 CP949로 읽어 한글이 깨진다.
    # ODX 입력(gcp_list.txt, geo.txt)과 TXT·JSON은 write_lines 등으로 BOM 없이 쓴다.
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_lines(path, lines):
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for line in lines:
            stream.write(line + "\n")


class Run:
    fields = ("level", "code", "source", "row", "image", "point", "px", "py", "accuracy_px", "message")

    def __init__(self, root, command, cfg):
        self.command = command
        self.cfg = cfg
        now = datetime.now(timezone.utc)
        parent = root / command
        parent.mkdir(parents=True, exist_ok=True)
        self.path = Path(tempfile.mkdtemp(prefix=now.strftime("%Y%m%dT%H%M%S%fZ-"), dir=parent))
        self.rows = []
        self.errors = 0
        self.input_stats = {}
        self.hashes = {}
        self.log = self.path / "run_log.txt"
        self.note(f"{now.isoformat()}  kpg {__version__}  {command}")
        self.note(f"설정 원문 ({cfg.encoding})\n{cfg.raw}\n[실행 기록]")
        self.track(cfg.path)

    def note(self, message):
        with self.log.open("a", encoding="utf-8", newline="\n") as stream:
            print(message, file=stream)

    def summary(self, message):
        print(message)
        self.note(message)

    def track(self, path):
        if path not in self.input_stats:
            self.note(f"입력 {path}")
            stat = path.stat()
            mtime = datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat()
            self.note(f"  bytes={stat.st_size} mtime={mtime} mtime_ns={stat.st_mtime_ns}")
            self.input_stats[path] = (stat.st_size, stat.st_mtime_ns, stat.st_ino)
        return path

    def digest(self, path):
        if path not in self.hashes:
            self.hashes[path] = sha256(self.track(path))
        return self.hashes[path]

    def verify_inputs(self):
        for path, initial in self.input_stats.items():
            stat = path.stat()
            if (stat.st_size, stat.st_mtime_ns, stat.st_ino) != initial:
                raise InputError(f"실행 도중 입력이 변경되었습니다: {path}")

    def read(self, path):
        self.track(path)
        result, encoding = decoded(path)
        self.note(f"인코딩 {encoding}  {path}")
        return result

    def record(self, level, code, message, **where):
        self.rows.append(dict(level=level, code=code, message=message, **where))
        if level in ("ERROR", "WARNING"):
            self.errors += int(level == "ERROR")
            context = " ".join(f"{k}={v}" for k, v in where.items() if v != "")
            self.note(f"{level} {code} {context}  {message}")

    def error(self, code, message, **where):
        self.record("ERROR", code, str(message), **where)

    def warn(self, code, message, **where):
        self.record("WARNING", code, str(message), **where)

    def diagnostics(self):
        name = "gcp_check.csv" if self.command == "make-gcp" else "diagnostics.csv"
        write_csv(self.path / name, self.fields, self.rows)


def publish(run, stage):
    """The run directory is unique. Roll back only files moved by this invocation."""
    if run.errors:
        raise InputError("오류가 남아 있어 결과를 확정할 수 없습니다")
    moved = []
    try:
        for source in sorted(stage.iterdir()):
            target = run.path / source.name
            source.replace(target)
            moved.append(target)
    except OSError:
        for target in reversed(moved):
            target.replace(stage / target.name)
        raise
