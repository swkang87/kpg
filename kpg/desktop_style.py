"""관보 사진측량 데스크톱의 공통 색과 서체."""
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

ACCENT = "#58dfc8"

STYLE = """
QWidget { color: #e2e8ed; font-size: 13px; }
QMainWindow, QMenuBar, QDialog, QMessageBox { background: #202931; }
QMenuBar { padding-left: 8px; border-bottom: 1px solid #35414c; }
QMenuBar::item { padding: 6px 11px; }
QMenuBar::item:selected, QMenu::item:selected { background: #374754; }
QMenu { padding: 5px; background: #243039; border: 1px solid #45525d; }
QMenu::item { padding: 7px 24px 7px 16px; }
QMenu::separator { height: 1px; margin: 5px; background: #44515c; }
QWidget#header { background: #202931; border-bottom: 1px solid #36424a; }
QWidget#bar { background: #1c252d; border-bottom: 1px solid #303c44; }
QWidget#left { background: #202931; border-right: 1px solid #35414b; }
QWidget#right { background: #202931; border-left: 1px solid #35414b; }
QWidget#home { background: #141c23; }
QWidget#bottom { background: #192229; border-top: 1px solid #36424a; }
QLabel { background: transparent; }
QLabel#title { font-size: 15px; font-weight: bold; }
QLabel#brand { color: #f0f6f8; font-size: 21px; font-weight: 750; letter-spacing: 1px; }
QLabel#hero { font-size: 24px; font-weight: bold; }
QLabel#projectName { font-size: 15px; font-weight: 600; }
QLabel#muted { color: #a1b3bf; font-size: 12px; }
QLabel#value { font-size: 13px; font-weight: 600; }
QLabel#reading { font-size: 17px; font-weight: bold; color: #65e1ce; }
QPushButton#measure { padding: 7px 3px; }
QPushButton#measure:checked { background: #234640; border-color: #398a80; color: #73e5d1; }
QCheckBox { spacing: 7px; }
QLabel#accent { color: #65e1ce; font-size: 12px; font-weight: bold; }
QLabel#soon { color: #f5c17f; font-size: 12px; }
QFrame#rule { background: #36424a; }
QPushButton, QComboBox {
    padding: 7px 10px; background: #2c3944; border: 1px solid #42505a;
    border-radius: 5px; min-height: 17px;
}
QPushButton:hover, QComboBox:hover { background: #384854; border-color: #586b78; }
QPushButton:pressed { background: #425463; }
QPushButton#primary { background: #58dfc8; border-color: #58dfc8; color: #0b2c2c; font-weight: bold; }
QPushButton#primary:hover { background: #86ecd9; }
QPushButton#stop { background: #512c30; color: #ffb1a8; border-color: #8d4646; }
QPushButton#tool, QPushButton#tab { background: transparent; border: none; padding: 6px 8px; }
QPushButton#tool:hover, QPushButton#tab:hover { background: #34444f; }
QPushButton#tool:checked, QPushButton#tab:checked { color: #73e5d1; background: #234640; }
QPushButton:disabled, QPushButton#primary:disabled, QComboBox:disabled {
    color: #85949d; border-color: #37434c; background: #27323b;
}
QPushButton#tool:disabled, QPushButton#tab:disabled { color: #76868f; background: transparent; }
QMenu::item:disabled { color: #778894; }
QComboBox QAbstractItemView { background: #283744; selection-background-color: #3d5565; }
QLineEdit#fieldValue, QSpinBox, QDoubleSpinBox {
    padding: 6px 8px; min-height: 18px; background: #192229; border: 1px solid #42505a;
    border-radius: 4px; selection-background-color: #26665c;
}
QSpinBox:disabled, QDoubleSpinBox:disabled { color: #9daeb9; }
QScrollArea > QWidget > QWidget#work { background: #202931; }
QListWidget#results { background: #182129; border: 1px solid #37454e; }
QListWidget#results::item { padding: 6px 4px; }
QListWidget#results::item:selected { background: #20514f; }
QListWidget#history, QListWidget#recent { border: none; background: transparent; outline: none; }
QListWidget#history::item { height: 34px; padding: 1px 4px; border-radius: 4px; }
QListWidget#recent::item { height: 42px; padding: 3px 14px; border-radius: 5px; background: #202d37; }
QListWidget#history::item:selected, QListWidget#recent::item:selected {
    background: #204a46; color: #82eed9;
}
QListWidget#history::item:hover:!selected, QListWidget#recent::item:hover:!selected { background: #2c3d47; }
QListView#photos { border: none; background: transparent; outline: none; }
QListView#photos::item { border-radius: 4px; padding: 5px 8px; font-size: 12px; }
QListView#photos::item:selected { background: #224340; color: #8aedda; }
QListView#photos::item:hover:!selected { background: #2a3640; }
QPlainTextEdit { background: #11191f; border: none; color: #b9cbd5; padding: 6px; font-size: 12px; }
QScrollBar:vertical { background: #182129; border: 0; width: 9px; }
QScrollBar::handle:vertical { background: #485964; border-radius: 3px; min-height: 24px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QProgressBar { background: #394650; border: none; }
QProgressBar::chunk { background: #58dfc8; }
QToolTip { background: #28343f; color: white; border: 1px solid #506673; padding: 5px; }
"""


def apply_style(app: QApplication):
    app.setStyle("Fusion")
    font = QFont()
    font.setFamilies(["Malgun Gothic", "Noto Sans CJK KR", "Noto Sans", "Segoe UI"])
    app.setFont(font)
    app.setStyleSheet(STYLE)
