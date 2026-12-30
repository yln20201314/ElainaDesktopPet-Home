"""Shared typography, hand-drawn line icons and controls for the travel journal."""

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QDir, QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

INK = "#332e4a"
PURPLE = "#7353ae"
TEXT_PALETTE = {
    INK: "#f2ecff",
    PURPLE: "#d4b3ff",
    "#766e89": "#c6bcd8",
    "#695d80": "#cfc0e5",
    "#88759f": "#b59bcf",
    "#865a24": "#ffcf82",
    "#9d5530": "#ffc685",
    "#ad4c73": "#ff9bbc",
}


def dark_mode(options):
    theme = options["theme"]
    return theme == "night" or (theme == "auto" and not 7 <= datetime.now().hour < 19)


PATHS = {
    "clip": "M3 8H21V19Q21 21 19 21H5Q3 21 3 19Z M3 8L2 4L19 1L20 5Z M7 3L10 6M13 2L16 5 M10 12L15 15L10 18Z",
    "tv": "M3 6H21Q22 6 22 8V19Q22 21 20 21H4Q2 21 2 19V8Q2 6 3 6Z M8 12V15M16 12V15M7 2L11 6M17 2L13 6",
    "code": "M7 6L1 12L7 18 M17 6L23 12L17 18 M14 3L10 21",
    "mic": "M8 5A4 4 0 0 1 16 5V11A4 4 0 0 1 8 11Z M4 10V11A8 8 0 0 0 20 11V10 M12 19V22 M9 22H15",
    "help": "M22 12A10 10 0 1 1 2 12A10 10 0 1 1 22 12 M9 9C9 5 15 5 15 9C15 12 12 11 12 14 M12 17v.2",
    "home": "M3 10 12 3 21 10V20H15V14H9V20H3Z",
    "bag": "M4 8H20L21 21H3Z M8 10V7a4 4 0 0 1 8 0v3 M9 15h6",
    "map": "M3 6 9 3 15 6 21 3V18L15 21 9 18 3 21Z M9 3V18M15 6V21",
    "game": "M6 7Q12 8 18 7Q21 7 22 18Q22 22 17 17H7Q2 22 2 18Q3 7 6 7Z M6 12h4 M8 10v4 M15 13v.2M18 11v.2 M12 7V4H15",
    "clock": "M21 13a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M12 8V13L16 15 M9 2h6",
    "chat": "M4 18Q2 15 2 11C2 0 22 0 22 11Q22 21 9 20L3 22Z M7 11h.5M12 11h.5M17 11h.5",
    "book": "M5 3H19V21H5Q2 20 5 17H19 M4 5V19M9 3V11L12 9 15 11V3",
    "settings": "M3 6H6M10 6H21M3 12H14M18 12H21M3 18H6M10 18H21 M10 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0 M18 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0 M10 18a2 2 0 1 1-4 0 2 2 0 1 1 4 0",
    "heart": "M12 21C9 18 2 14 2 9C2 3 9 2 12 7C15 2 22 3 22 9C22 14 15 18 12 21Z",
    "bread": "M5 12C-1 8 4 3 12 3S25 8 19 12V19Q19 21 17 21H7Q5 21 5 19Z M8 9Q10 6 14 7",
    "tea": "M3 9H17V13Q17 19 10 19T3 13Z M17 10Q24 9 20 15L17 16 M4 21H18 M8 6Q6 4 8 2M13 6Q11 4 13 2",
    "cake": "M3 11 11 6 21 11V20H3Z M3 11H21M3 15Q6 18 9 15Q12 18 15 15Q18 18 21 15 M11 6V2",
    "moon": "M20 15A9 9 0 0 1 9 3A9 9 0 1 0 20 15Z M17 3V9M14 6H20",
    "star": "M12 2 15 8 22 9 17 14 18 21 12 18 6 21 7 14 2 9 9 8Z",
    "wand": "M3 19 15 7 17 9 5 21Z M12 10 14 12 M7 3V9M4 6H10 M19 14V20 M16 17H22 M19 2V5M17.5 3.5H20.5",
    "sun": "M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0 M12 2V4M12 20V22M2 12H4M20 12H22M5 5 6.5 6.5M17.5 17.5 19 19M5 19 6.5 17.5M17.5 6.5 19 5",
    "coin": "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M12 6 16 12 12 18 8 12Z",
    "check": "M4 12 10 18 20 6",
    "arrow": "M4 12H20 M14 6 20 12 14 18",
    "plus": "M4 12H20M12 4V20",
    "close": "M6 6 18 18M18 6 6 18",
    "leaf": "M3 21 16 8M7 17C-1 9 11 3 21 3Q20 22 7 17Z",
    "snow": "M12 2V22M3 7 21 17M3 17 21 7M9 4 12 7 15 4M9 20 12 17 15 20",
    "gift": "M3 8H21V12H3Z M5 12V21H19V12 M12 8V21M12 8C-2 6 9-4 12 8C26 6 15-4 12 8Z",
    "mail": "M2 5H22V19H2Z M3 6 12 13 21 6",
    "pin": "M12 22S4 15 4 9A8 8 0 1 1 20 9Q20 14 12 22Z M15 9A3 3 0 1 1 9 9 3 3 0 1 1 15 9",
    "bolt": "M15 2 4 14H11L9 22 20 10H13Z",
    "feather": "M3 21 15 9M7 17V11L14 4Q21 0 21 8L17 12H14L15 14 12 17Z",
}


def icon(name, color=PURPLE, size=20):
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" d="{PATHS[name]}"/></svg>'
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    QSvgRenderer(svg.encode()).render(p, QRectF(0, 0, size * 2, size * 2))
    p.end()
    pm.setDevicePixelRatio(2)
    return QIcon(pm)


def label(text="", size=14, color=INK, bold=False, *, wrap=False):
    w = QLabel()
    w.setTextFormat(Qt.PlainText)
    w.setText(text)
    w.setWordWrap(wrap)
    if color in TEXT_PALETTE:
        w.setProperty("tone", color[1:])
        foreground = ""
    else:
        foreground = f"color:{color};"
    w.setStyleSheet(
        f"font-size:{size}px;{foreground}font-weight:{'600' if bold else '400'};background:transparent;border:none;"
    )
    return w


def button(text, callback=None, kind="light", glyph=None, color=None):
    w = QPushButton(text)
    w.setObjectName(kind)
    w.setCursor(Qt.PointingHandCursor)
    w.setAutoDefault(False)
    if glyph:
        w.line_glyph = (glyph, color or ("#ffffff" if kind == "primary" else PURPLE), 18)
        w.setIcon(icon(glyph, color or ("#ffffff" if kind == "primary" else PURPLE)))
        w.setIconSize(QSize(18, 18))
    if callback:
        w.clicked.connect(lambda _checked=False: callback())
    return w


def box(vertical=True, *, gap=10, pad=0, card=False):
    w = QFrame() if card else QWidget()
    if card:
        w.setObjectName("card")
    layout = (QVBoxLayout if vertical else QHBoxLayout)(w)
    layout.setSpacing(gap)
    layout.setContentsMargins(*((pad,) * 4 if isinstance(pad, int) else pad))
    return w, layout


def row(*items, gap=9):
    w, layout = box(False, gap=gap)
    for item in items:
        if item is None:
            layout.addStretch()
        else:
            layout.addWidget(item)
    return w


def symbol(name, color=PURPLE, size=22):
    w = QLabel()
    w.line_glyph = (name, color, size)
    w.setPixmap(icon(name, color, size).pixmap(QSize(size, size), 2.0))
    w.setFixedSize(size, size)
    return w


MENU_STYLE = """
QMenu {background:#fffeff;color:#342e47;border:1px solid #ddd7e9;padding:6px;font:14px 'Microsoft YaHei UI'}
QMenu::item {padding:6px 26px 6px 24px;border-radius:5px}
QMenu::item:selected {background:#ede7fc;color:#604298}
QMenu::item:disabled {color:#a9a3b7}
QMenu::separator {height:1px;background:#ece8f3;margin:5px}
"""

STYLE = """
QWidget {font-family:'Microsoft YaHei UI';font-size:14px;color:#332e4a;background:transparent;}
QDialog#journal,QMessageBox {background:#f7f6fb;}
QProgressBar {background:#f1eef6;}
QFrame#card {background:#ffffff;border:1px solid #eae6f1;border-radius:15px;}
QWidget#sidebar {background:#fff;border-right:1px solid #e9e6f0;}
QPushButton {border:1px solid transparent;padding:7px 13px;min-height:20px;background:#f0ecfa;color:#614294;border-radius:9px;font-weight:600;}
QPushButton:hover {background:#e5dbfa;}
QPushButton:pressed {background:#d8caf6;}
QPushButton:focus {border-color:#a48add;}
QPushButton#nav {background:transparent;text-align:left;padding:10px 14px;color:#645f76;font-weight:400;}
QPushButton#nav:hover {background:#f6f3fb;}
QPushButton#nav:checked {background:#eee8fb;color:#6842a3;font-weight:600;}
QPushButton#tab {background:#fff;border:1px solid #e6e1f1;color:#706285;}
QPushButton#tab:checked {background:#ece4fc;border:1px solid #b8a0e3;color:#5d3a99;}
QPushButton#tab:hover {border:1px solid #a68ad9;}
QPushButton#primary {background:#7353ae;color:#fff;}
QPushButton#primary:hover {background:#604192;}
QPushButton#primary:pressed {background:#4a3274;}
QPushButton#gold {background:#ffe1aa;color:#56391c;}
QPushButton#gold:hover {background:#ffefcc;}
QPushButton#flat {background:transparent;color:#74618f;padding:5px 8px;}
QPushButton#flat:hover {background:#f1ebfb;}
QPushButton:disabled,QPushButton#primary:disabled,QPushButton#gold:disabled {background:#efedf4;color:#948da5;}
QLineEdit,QComboBox,QSpinBox,QDateTimeEdit,QTimeEdit {background:white;border:1px solid #ded9e9;border-radius:8px;padding:6px 9px;min-height:22px;selection-background-color:#8262b5;}
QComboBox::drop-down,QDateTimeEdit::drop-down {border:none;background:transparent;width:21px;}
QAbstractSpinBox::up-button,QAbstractSpinBox::down-button {border:none;background:transparent;width:20px;}
QComboBox::down-arrow,QAbstractSpinBox::down-arrow,QDateTimeEdit::down-arrow {image:url(elainaicons:down.svg);width:10px;height:7px;}
QAbstractSpinBox::up-arrow {image:url(elainaicons:up.svg);width:10px;height:7px;}
QLineEdit:focus,QComboBox:focus,QSpinBox:focus,QDateTimeEdit:focus {border-color:#9777d3;}
QComboBox QAbstractItemView,QCalendarWidget QWidget,QMenu {background:#fff;color:#332e4a;selection-background-color:#ede6fe;selection-color:#4a326e;}
QTextBrowser,QListWidget {background:#fff;border:1px solid #eae6f1;border-radius:14px;padding:15px;selection-background-color:#8262b5;}
QListWidget::item {padding:7px 9px;border-radius:6px;}
QListWidget::item:selected {background:#7553ae;color:#fff;}
QCheckBox {spacing:8px;min-height:26px;}
QCheckBox:disabled {color:#9992a8;}
QCheckBox::indicator {width:16px;height:16px;border-radius:5px;background:#ffffff;border:1px solid #c6bed8;}
QCheckBox::indicator:checked {background:#7757ae;border:3px solid #dfd3f4;width:12px;height:12px;}
QSlider::groove:horizontal {height:5px;background:#e9e3f4;border-radius:2px;}
QSlider::sub-page:horizontal {background:#8963c0;border-radius:2px;}
QSlider::handle:horizontal {width:14px;background:#7353ae;border-radius:7px;margin:-5px 0;}
QScrollArea {border:none;}
QScrollBar:vertical {background:transparent;width:8px;margin:0px;}
QScrollBar::handle:vertical {background:#d6cfe4;border-radius:4px;min-height:30px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0px;}
QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {background:none;}
QToolTip {background:#332e4a;color:#fff;border:none;padding:6px;}
"""

NIGHT_MENU = """
QMenu {background:#2f293e;color:#f5eeff;border:1px solid #504462;padding:6px;font:14px 'Microsoft YaHei UI'}
QMenu::item {padding:6px 26px 6px 24px;border-radius:5px}
QMenu::item:selected {background:#4b386e;color:#f0dfff}
QMenu::item:disabled {color:#a69eb9}
QMenu::separator {height:1px;background:#504463;margin:5px}
"""

NIGHT = """
QWidget {color:#f2ecff;}
QDialog#journal,QMessageBox {background:#211d2c;}
QFrame#card {background:#302a40;border:1px solid #463d5c;}
QWidget#sidebar {background:#292337;border-right:1px solid #443958;}
QPushButton {background:#42345a;color:#e6d2ff;}
QPushButton:hover {background:#543f77;}
QPushButton:pressed {background:#654f90;}
QPushButton#nav {color:#cfc3df;}
QPushButton#nav:hover {background:#383049;}
QPushButton#nav:checked {background:#483569;color:#ebdbff;}
QPushButton#primary {background:#8056bf;}
QPushButton#primary:hover {background:#9066d5;}
QPushButton#tab {background:#302a40;border:1px solid #514562;color:#d0c4e8;}
QPushButton#tab:checked {background:#513b72;border:1px solid #8968ac;color:#f6eaff;}
QPushButton#flat {color:#dbc6fa;}
QPushButton#flat:hover {background:#3e3650;}
QPushButton:disabled,QPushButton#primary:disabled,QPushButton#gold:disabled {background:#443c54;color:#b6a9ce;}
QLineEdit,QComboBox,QSpinBox,QDateTimeEdit,QTimeEdit,QTextBrowser,QListWidget {background:#292336;border:1px solid #514367;color:#f7f0ff;}
QLineEdit:focus,QComboBox:focus,QSpinBox:focus,QDateTimeEdit:focus {border-color:#b494d7;}
QComboBox QAbstractItemView,QCalendarWidget QWidget,QMenu {background:#30263e;color:#efeafa;selection-background-color:#624889;selection-color:#fff;}
QCheckBox::indicator {background:#1f192a;border:1px solid #8e7ea7;}
QCheckBox::indicator:checked {background:#c09bff;border:3px solid #614c85;}
QCheckBox:disabled {color:#9990a7;}
QSlider::groove:horizontal {background:#4c445d;}
QSlider::sub-page:horizontal,QSlider::handle:horizontal {background:#bd97eb;}
QScrollBar::handle:vertical {background:#5d4d71;}
QProgressBar {background:#4b415f;}
"""


def sheet(dark):
    QDir.setSearchPaths("elainaicons", [str(Path(__file__).resolve().parents[1] / "assets/icons")])
    colors = "\n".join(
        f'QLabel[tone="{key[1:]}"] {{color:{value if dark else key};}}' for key, value in TEXT_PALETTE.items()
    )
    return STYLE + ("\n" + NIGHT if dark else "") + "\n" + colors


def tint_icons(root, dark):
    for w in root.findChildren(QWidget):
        if not hasattr(w, "line_glyph"):
            continue
        name, color, size = w.line_glyph
        if color != PURPLE:
            continue
        art = icon(name, "#c9a7f4" if dark else PURPLE, size)
        if isinstance(w, QLabel):
            w.setPixmap(art.pixmap(QSize(size, size), 2.0))
        elif isinstance(w, QPushButton):
            w.setIcon(art)
