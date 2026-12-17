"""한 PC에서 연습판의 설정·자동 사본과 기존 작업을 분리한다."""
from pathlib import Path

root = None
SAMPLES = (("원곡선", "01   원곡선과 반폭", "history.json"),
           ("추가점", "02   추가 측점", "history.json"),
           ("토사 수동", "03   수동 토사량", "road.json"),
           ("연장", "04   횡단면도", "history.json"))


def configure(folder):
    """새 연습판 프로세스에서만, 창과 세션을 만들기 전에 호출한다."""
    from PySide6.QtCore import QSettings
    global root
    base = Path(folder).resolve(strict=True)
    samples = base / "연습과업"
    for name, _, file in SAMPLES:
        item = samples / name / file
        if not item.is_file() or item.resolve() != item:
            raise ValueError(f"합성 연습 과업을 확인하세요. {name}")
    settings_dir = base / "연습설정"
    for directory in (settings_dir, base / "자동사본"):
        if directory.resolve() != directory:
            raise ValueError("연습 폴더에 연결 경로가 있습니다.")
    QSettings.setDefaultFormat(QSettings.IniFormat)
    for scope in (QSettings.UserScope, QSettings.SystemScope):
        QSettings.setPath(QSettings.IniFormat, scope, str(settings_dir))
    settings = QSettings(QSettings.IniFormat, QSettings.UserScope, "Gwanbo", "KPG")
    if not Path(settings.fileName()).resolve().is_relative_to(settings_dir):
        raise ValueError("연습 설정을 분리하지 못했습니다.")
    if not settings.contains("design/recent"):
        settings.setValue("design/recent", [str(samples / name) for name, _, _ in SAMPLES])
        settings.setValue("design/titles", [title for _, title, _ in SAMPLES])
        settings.sync()
    if settings.status() != QSettings.NoError:
        raise ValueError("연습 설정 폴더의 쓰기 권한을 확인하세요.")
    root = base
