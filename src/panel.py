"""Travel journal UI. Built lazily so the desktop pet starts without a dashboard."""

from __future__ import annotations

import random
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QDate, QDateTime, QEvent, QRectF, QSignalBlocker, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .agent import secret_like
from .airmail import CourierField
from .artwork import artwork_path
from .author import RIGHTS_NOTICE, AuthorPage
from .chat_dialog import ChatPane
from .companion import countdown
from .dsh_pane import copy_plugin_path
from .journal import (
    AURAS,
    BADGES,
    CHARMS,
    FOODS,
    QUESTS,
    TRIPS,
    NICKNAME_LENGTH,
    TASK_CAPACITY,
    TASK_LENGTH,
    clean_line,
    daily_next,
    today,
)
from .memory_card import MemoryCard
from .version import AUTHOR_HANDLE, VERSION
from .voice_lines import GREETING
from .style import INK, PURPLE, box, button, dark_mode, icon, label, row, sheet, symbol, tint_icons

MUTED = "#766e89"
PAGES = (
    ("home", "旅途首页"),
    ("bag", "魔女小铺"),
    ("map", "寄往远方"),
    ("game", "魔法游戏"),
    ("clock", "专注清单"),
    ("chat", "悄悄话"),
    ("book", "旅途回忆"),
    ("settings", "个性设置"),
)


def trim_rows(layout, count):
    """Only retire trailing rows. Keep keyboard focus and the scroll position."""
    while layout.count() > count:
        widget = layout.takeAt(layout.count() - 1).widget()
        widget.hide()
        widget.deleteLater()


class TaskRow(QFrame):
    """A slot follows its list index when an earlier task is removed or restored."""

    def __init__(self, panel, index):
        super().__init__()
        self.setObjectName("card")
        self._value = None
        line = QHBoxLayout(self)
        line.setContentsMargins(14, 9, 14, 9)
        line.setSpacing(10)
        self.tick = QCheckBox()
        self.tick.clicked.connect(lambda: panel.check_task(index))
        line.addWidget(self.tick)
        self.description = label(wrap=True)
        self.description.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        line.addWidget(self.description, 1)
        self.stamp = label("", 13, MUTED)
        line.addWidget(self.stamp)
        for title, glyph, action in (
            ("编辑待办", "feather", panel.edit_task),
            ("移除待办", "close", panel.delete_task),
        ):
            control = button("", lambda fn=action: fn(index), "flat", glyph)
            control.setToolTip(title)
            control.setAccessibleName(title)
            line.addWidget(control)
        if panel.dark:
            tint_icons(self, True)

    def sync(self, item):
        state = item["text"], item["done"], item["due"], item["minute"]
        if state == self._value:
            return
        text, done, due, minute = self._value = state
        self.tick.setChecked(done)
        self.tick.setAccessibleName("完成 " + text)
        self.description.setText(text)
        tone = (MUTED if done else INK)[1:]
        if tone != self.description.property("tone"):
            self.description.setProperty("tone", tone)
            style = self.description.style()
            style.unpolish(self.description)
            style.polish(self.description)
        font = self.description.font()
        font.setStrikeOut(done)
        self.description.setFont(font)
        self.stamp.setVisible(bool(due))
        if due:
            fmt = "每天 %H:%M" if minute >= 0 else "%m/%d %H:%M"
            self.stamp.setText(datetime.fromtimestamp(due).strftime(fmt))


def meter(color, height=7):
    bar = QProgressBar()
    bar.setTextVisible(False)
    bar.setFixedHeight(height)
    bar.setStyleSheet(
        f"QProgressBar{{border:none;border-radius:{height // 2}px}}"
        f"QProgressBar::chunk{{background:{color};border-radius:{height // 2}px}}"
    )
    return bar


class Scenic(QWidget):
    """A clipped landscape, optionally with a character in the foreground."""

    def __init__(self, image, height, sprite=None):
        super().__init__()
        self.image, self.sprite = image, sprite
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        rect = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(rect, 16, 16)
        p.setClipPath(clip)
        p.fillRect(rect, QColor("#45385f"))
        if not self.image.isNull():
            w, h = self.image.width(), self.image.height()
            scale = max(self.width() / w, self.height() / h)
            sw, sh = self.width() / scale, self.height() / scale
            p.drawPixmap(rect, self.image, QRectF((w - sw) / 2, (h - sh) / 2, sw, sh))
        if self.sprite:
            grad = QLinearGradient(0, 0, self.width(), 0)
            grad.setColorAt(0, QColor(27, 20, 60, 180))
            grad.setColorAt(0.36, QColor(39, 28, 77, 105))
            grad.setColorAt(0.7, Qt.transparent)
            p.fillRect(rect, grad)
            side = self.height() - 8
            p.drawPixmap(
                QRectF(self.width() * 0.81 - side / 2, 6, side, side), self.sprite, QRectF(self.sprite.rect())
            )
        p.end()


class TravelPanel(QDialog):
    def __init__(self, companion):
        super().__init__(
            None,
            Qt.Window
            | Qt.WindowMinimizeButtonHint
            | Qt.WindowCloseButtonHint
            | Qt.WindowMaximizeButtonHint
            | Qt.WindowTitleHint,
        )
        self.c = companion
        self.pet = companion.pet
        self.setObjectName("journal")
        self.setWindowTitle("伊蕾娜  ·  旅行手帐")
        self.setWindowIcon(self.pet.tray.icon())
        self.dark = dark_mode(self.c.data.options)
        self.setStyleSheet(sheet(self.dark))
        area = self.pet.screen().availableGeometry()
        self.setMinimumSize(min(780, area.width()), min(520, max(380, area.height() - 60)))
        self.resize(min(980, area.width() - 36), min(718, area.height() - 68))
        center = area.center() - self.rect().center()
        pet_rect = self.pet.frameGeometry()
        if pet_rect.left() - area.left() >= self.width() + 30:
            center.setX(min(center.x(), pet_rect.left() - self.width() - 15))
        elif area.right() - pet_rect.right() >= self.width() + 30:
            center.setX(max(center.x(), pet_rect.right() + 15))
        self.move(center)
        self.backdrop = QPixmap(artwork_path(self.pet.root / "assets/scenes/twilight.png"))
        self.morning = None
        self.scene = None
        self.scene_atlas = QPixmap(artwork_path(self.pet.root / "assets/scenes/destinations.png"))
        self.sprites = {}
        self._pages = {}
        self._last_inbox = None
        self._checks = {}
        self._editing_task = None
        self._editing_schedule = None
        self.deleted = None
        self._actions = {}
        self.sliders = {}
        self._last_diary = None
        main = QHBoxLayout(self)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)
        rail, side = box(pad=(14, 26, 14, 18), gap=6)
        self._rail_layout = side
        self._rail_height = None
        rail.setObjectName("sidebar")
        rail.setFixedWidth(172)
        titles, tt = box(gap=0)
        tt.addWidget(row(None, symbol("feather", PURPLE, 24), label("旅行手帐", 19, INK, True), None, gap=6))
        self.developer = label(f"@{AUTHOR_HANDLE}", 12, "#695d80", True)
        self.developer.setAlignment(Qt.AlignCenter)
        self.developer.setAccessibleName(f"桌宠开发者 @{AUTHOR_HANDLE}")
        self.developer.setToolTip(self.developer.accessibleName())
        tt.addWidget(self.developer)
        side.addWidget(titles)
        self.rights_button = button("非官方同人｜权利说明", self.open_author, "flat")
        self.rights_button.setStyleSheet("font-size:12px;padding:3px 2px;")
        self.rights_button.setToolTip(RIGHTS_NOTICE)
        side.addWidget(self.rights_button)
        self.group = QButtonGroup(self)
        self.nav = []
        for i, (glyph, title) in enumerate(PAGES):
            b = button("  " + title, lambda idx=i: self.navigate(idx), "nav", glyph)
            b.setCheckable(True)
            b.setFixedHeight(43)
            b.setToolTip(f"{title}   Alt+{i + 1}")
            self.group.addButton(b, i)
            self.nav.append(b)
            QShortcut(QKeySequence(f"Alt+{i + 1}"), self, activated=lambda idx=i: self.navigate(idx))
            if i in (4, 7):
                side.addSpacing(11)
            side.addWidget(b)
        side.addStretch()
        self.guide = None
        self.help_button = button("  使用帮助", self.open_guide, "nav", "help")
        self.help_button.setCheckable(True)
        self.help_button.setToolTip("打开或收起使用帮助    F1")
        self.group.addButton(self.help_button, len(PAGES))
        side.addWidget(self.help_button)
        QShortcut(QKeySequence("F1"), self, activated=self.open_guide)
        self.show_pet = button("隐藏桌宠", self.toggle_pet, "flat", "moon")
        side.addWidget(self.show_pet)
        side.addWidget(button("找回桌宠", self.recover, "light", "pin"))
        rail_scroll = QScrollArea()
        rail_scroll.setWidget(rail)
        rail_scroll.setFixedWidth(172)
        rail_scroll.setWidgetResizable(True)
        rail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        main.addWidget(rail_scroll)

        content, layout = box(gap=16, pad=(26, 22, 22, 20))
        self.title = label("", 23, INK, True)
        self.date = label("", 13, MUTED)
        self.coins = label("", 15, "#865a24", True)
        self.bond = label("", 15, "#ad4c73", True)
        self.author = None
        self.author_button = button("关注作者", self.open_author, "flat", "feather")
        self.author_button.setCheckable(True)
        self.author_button.setToolTip(f"桌宠开发者 @{AUTHOR_HANDLE} 的抖音、B 站、GitHub 账号及权利说明")
        self.group.addButton(self.author_button, len(PAGES) + 1)
        layout.addWidget(
            row(
                self.title,
                self.date,
                None,
                symbol("heart", "#cf638f", 18),
                self.bond,
                symbol("coin", "#cf9134", 20),
                self.coins,
                self.author_button,
                gap=10,
            )
        )
        self.stack = QStackedWidget()
        self.stack.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        layout.addWidget(self.stack, 1)
        main.addWidget(content, 1)
        self.toast = QLabel(self)
        self.toast.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.toast.setTextFormat(Qt.PlainText)
        self.toast.setStyleSheet("background:#392d54;color:white;padding:10px 20px;border-radius:13px;")
        self.toast.hide()
        self.toast_timer = QTimer(self)
        self.toast_timer.setSingleShot(True)
        self.toast_timer.timeout.connect(self.toast.hide)
        self.c.changed.connect(self.refresh)
        self.c.feedback.connect(self.message)
        self.navigate(0)

    @property
    def j(self):
        return self.c.data

    def sprite(self, name, frame):
        key = name, frame
        if key not in self.sprites:
            self.sprites[key] = self.pet.assets.pixmap(name, frame).scaled(
                480, 480, Qt.KeepAspectRatio, Qt.SmoothTransformation
            )
        return self.sprites[key]

    def landscape(self, idx):
        a = self.scene_atlas
        if idx == 4 or a.isNull():
            return self.backdrop
        x, y = a.width() // 2, a.height() // 2
        return a.copy(x * (idx % 2) + 4, y * (idx // 2) + 4, x - 8, y - 8)

    def message(self, text):
        if not self.isVisible():
            return
        self.toast.setText(self.fontMetrics().elidedText(text, Qt.ElideRight, self.width() - 130))
        self.toast.adjustSize()
        self.toast.move((self.width() - self.toast.width()) // 2, self.height() - self.toast.height() - 24)
        self.toast.raise_()
        self.toast.show()
        self.toast_timer.start(2900)

    def navigate(self, page):
        self.toast.hide()
        self.current = page
        if page not in self._pages:
            maker = (
                self.home,
                self.shop,
                self.travel,
                self.game,
                self.focus,
                self.chat,
                self.memories,
                self.settings,
            )[page]
            body = maker()
            if page != 5:
                scroll = QScrollArea()
                scroll.setWidgetResizable(True)
                scroll.setWidget(body)
                scroll.setFrameShape(QFrame.NoFrame)
                self._pages[page] = scroll
            else:
                self._pages[page] = body
            self.stack.addWidget(self._pages[page])
            if self.dark:
                tint_icons(self, True)
        self.nav[page].setChecked(True)
        self.title.setText(PAGES[page][1])
        self.stack.setCurrentWidget(self._pages[page])
        self.refresh()
        if page == 5:
            self.chat_pane.input.setFocus()

    def open_author(self):
        if self.author is not None and self.stack.currentWidget() is self.author:
            self.navigate(self.current)
            return
        if self.author is None:
            banner = Scenic(self.backdrop, 100, self.sprite("happy", 3))
            self.author = AuthorPage(banner, lambda: self.navigate(self.current))
            self.stack.addWidget(self.author)
        self.toast.hide()
        self.title.setText("关于作者")
        self.author_button.setChecked(True)
        self.stack.setCurrentWidget(self.author)
        if self.dark:
            tint_icons(self.author, True)
        self.author.back.setFocus()

    def open_guide(self):
        if self.guide is not None and self.stack.currentWidget() is self.guide:
            self.navigate(self.current)
            return
        if self.guide is None:
            from .guide import Guide

            self.guide = Guide(PAGES, self.navigate)
            self.stack.addWidget(self.guide)
        self.toast.hide()
        self.title.setText("使用帮助")
        self.help_button.setChecked(True)
        self.stack.setCurrentWidget(self.guide)
        self.guide.reset(self.current)
        if self.dark:
            tint_icons(self.guide, True)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and self.stack.currentWidget() in (self.guide, self.author):
            event.accept()
            self.navigate(self.current)
            return
        super().keyPressEvent(event)

    def sync_layer(self):
        top = bool(self.pet.windowFlags() & Qt.WindowStaysOnTopHint)
        if bool(self.windowFlags() & Qt.WindowStaysOnTopHint) != top:
            visible = self.isVisible()
            self.setWindowFlag(Qt.WindowStaysOnTopHint, top)
            if visible:
                self.show()
                self.raise_()
                self.activateWindow()

    def apply_theme(self):
        dark = dark_mode(self.j.options)
        if dark != self.dark:
            self.dark = dark
            self.setStyleSheet(sheet(dark))
            tint_icons(self, dark)
            self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Keep the recovery and visibility controls accessible on short
        # displays. Only re-polish buttons when the height band changes.
        h = event.size().height()
        target = 34 if h < 580 else 38 if h < 660 else 43
        if not hasattr(self, "help_button") or self._rail_height == target:
            return
        self._rail_height = target
        top, bottom, gap = {34: (12, 12, 2), 38: (16, 14, 4), 43: (26, 18, 6)}[target]
        self._rail_layout.setContentsMargins(14, top, 14, bottom)
        self._rail_layout.setSpacing(gap)
        for control in (*self.nav, self.help_button):
            control.setStyleSheet("padding-top:5px;padding-bottom:5px;" if target < 43 else "")
            control.setFixedHeight(target)

    def showEvent(self, event):
        super().showEvent(event)
        if not any(s.availableGeometry().intersects(self.frameGeometry()) for s in QApplication.screens()):
            self.move(self.pet.screen().availableGeometry().center() - self.rect().center())
        self.refresh()
        if self.c.error:
            self.message(self.c.error)

    def hideEvent(self, event):
        if hasattr(self, "courier"):
            self.courier.pause()
        if hasattr(self, "chat_pane"):
            self.chat_pane.cancel()
        self.c.stop_panel_voice()
        super().hideEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange and self.isMinimized() and hasattr(self, "chat_pane"):
            self.chat_pane.leave_dsh()
        if (event.type() == QEvent.ActivationChange and not self.isActiveWindow()) or (
            event.type() == QEvent.WindowStateChange and self.isMinimized()
        ):
            if hasattr(self, "chat_pane") and self.chat_pane.isVisible():
                self.c.stop_panel_voice()
            if hasattr(self, "courier"):
                self.courier.pause()

    def toggle_pet(self):
        self.c.toggle()
        self.refresh()

    def recover(self):
        self.pet._recover_position()
        self.refresh()

    def home(self):
        body, layout = box(gap=16, pad=(0, 0, 4, 0))
        self.hero = Scenic(self.backdrop, 226, self.sprite("happy", 3))
        hl = QVBoxLayout(self.hero)
        hl.setContentsMargins(28, 21, 18, 22)
        hl.setSpacing(3)
        self.subtitle = label("", 13, "#f2d8a9", True)
        hl.addWidget(self.subtitle)
        hl.addWidget(label("伊蕾娜", 34, "#ffffff", True))
        self.quote = label("", 14, "#f5f0fc")
        hl.addWidget(self.quote)
        hl.addStretch()
        self.sign = button("今日签到", self.sign_in, "gold", "gift", "#795022")
        hl.addWidget(row(self.sign, None))
        layout.addWidget(self.hero)
        left, l = box(pad=18, card=True, gap=10)
        self.level = label("", 13, PURPLE, True)
        l.addWidget(row(label("陪伴状态", 17, bold=True), None, self.level))
        self.vitals = {}
        for key, text, glyph, color in (
            ("food", "饱腹", "bread", "#e69c49"),
            ("mood", "心情", "heart", "#e174a0"),
            ("energy", "精力", "bolt", "#55ad9c"),
        ):
            bar = meter(color, 9)
            bar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            value = label("", 14, INK, True)
            value.setFixedWidth(30)
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.vitals[key] = bar, value
            l.addWidget(row(symbol(glyph, color, 19), label(text), bar, value, gap=10))
        right, r = box(pad=18, card=True, gap=11)
        r.addWidget(
            row(
                label("一起玩吧", 17, bold=True),
                None,
                button("去小铺", lambda: self.navigate(1), "flat", "bag"),
            )
        )
        grid = QGridLayout()
        grid.setSpacing(8)
        self.home_buttons = {}
        for index, (text, glyph, name) in enumerate(
            (
                ("摸摸", "heart", "pat"),
                ("喂食", "bread", "bread"),
                ("魔法", "wand", "magic"),
                ("飞行", "feather", "fly"),
                ("坐下", "leaf", "sit"),
                ("睡觉", "moon", "sleep"),
            )
        ):
            b = button(text, lambda n=name: self.act(n), "light", glyph)
            b.setMinimumWidth(64)
            b.setStyleSheet("padding:7px 8px")
            self.home_buttons[name] = b
            grid.addWidget(b, index // 3, index % 3)
        r.addLayout(grid)
        pair = row(left, right, gap=16)
        pair.layout().setStretch(0, 9)
        pair.layout().setStretch(1, 11)
        layout.addWidget(pair)
        quests, q = box(pad=(18, 14, 18, 15), gap=9, card=True)
        q.addWidget(
            row(label("今日约定", 17, bold=True), None, label("每项奖励 5 星币  ·  自动领取", 12, MUTED))
        )
        self.quest_ui = []
        for key, name, goal in QUESTS:
            progress = label("", 13, MUTED)
            badge = symbol("check", "#46a292", 16)
            action = button("去完成", lambda k=key: self.quest(k), "flat")
            action.setFixedHeight(32)
            self.quest_ui.append((key, goal, badge, progress, action))
            q.addWidget(row(badge, label(name), None, progress, action))
        layout.addWidget(quests)
        layout.addStretch()
        return body

    def quest(self, k):
        if k == "game":
            self.navigate(3)
            self.switch_game(0)
        else:
            self.act("pat" if k == "touch" else "bread")

    def act(self, name):
        if "manual" in self.pet._pause_reasons:
            self.message("桌宠已暂停，请先继续动作。")
            return
        if name == "bread" and not self.j.bag["bread"]:
            self.navigate(1)
            self.message("面包用完了，可以换一份点心。")
            return
        if name in ("sit", "sleep") and self.pet.state_machine.current.value in (
            name.upper(),
            name.upper() + "_ENTER",
        ):
            name = "stand" if name == "sit" else "wake"
        self.pet._on_tray_pet_action(name)
        self.update_home_actions()

    def update_home_actions(self):
        state = self.pet.state_machine.current.value
        self.home_buttons["sit"].setText("起身" if state in ("SIT_ENTER", "SIT") else "坐下")
        self.home_buttons["sleep"].setText("唤醒" if state in ("SLEEP_ENTER", "SLEEP") else "睡觉")

    def update_landscape(self):
        j = self.j
        scene = j.options["scene"]
        if scene == "auto":
            scene = "morning" if 6 <= datetime.now().hour < 17 else "twilight"
        if scene != self.scene:
            self.scene = scene
            if scene == "morning" and self.morning is None:
                self.morning = QPixmap(artwork_path(self.pet.root / "assets/scenes/morning.png"))
            self.hero.image = (
                self.morning if scene == "morning" and not self.morning.isNull() else self.backdrop
            )
            self.hero.update()
        self.quote.setText(
            "肚子在催我去找面包店了。"
            if j.food < 35
            else "让我靠着你打个盹吧。"
            if j.energy < 30
            else "风刚好，我们沿着河岸走一段吧。"
            if scene == "morning"
            else "下一站，去看星星落进河里吧。"
        )

    def sign_in(self):
        self.c.react(self.j.sign(time.time()), "star")

    def update_home(self):
        self.update_home_actions()
        j = self.j
        self.subtitle.setText(f"灰之魔女    /    Lv. {j.level:02d}")
        self.level.setText(f"升级还需 {50 - j.bond % 50} 点")
        signed = j.signed >= today(time.time())
        self.sign.setText(f"已签到  ·  连续 {j.streak} 天" if signed else "今日签到")
        self.sign.setEnabled(not signed)
        self.update_landscape()
        for k, (bar, value) in self.vitals.items():
            bar.setValue(getattr(j, k))
            value.setText(str(getattr(j, k)))
        for k, goal, badge, progress, action in self.quest_ui:
            n = min(goal, j.daily.get(k, 0))
            badge.setPixmap(
                icon("check" if n == goal else "star", "#46a292" if n == goal else "#cb91af", 16).pixmap(
                    QSize(16, 16), 2.0
                )
            )
            progress.setText(f"{n} / {goal}")
            action.setText("已领取" if n == goal else "去完成")
            action.setEnabled(n < goal)

    def shop(self):
        body, layout = box(gap=14, pad=(0, 0, 4, 0))
        self.food_status = label("", 13, MUTED)
        layout.addWidget(row(label("点心背包", 17, bold=True), None, self.food_status))
        tray, line = box(False, gap=12)
        self.items = {}
        food = QPixmap(artwork_path(self.pet.root / "assets/scenes/food.png"))
        for i, (k, (name, price, hunger, mood, energy, _)) in enumerate(FOODS.items()):
            item, content = box(pad=10, card=True, gap=9)
            stock = label("", 13, PURPLE, True)
            content.addWidget(row(label(name, 16, bold=True), None, stock))
            art = QLabel()
            if food.isNull():
                pm = icon(k, "#c58253", 66).pixmap(66, 66)
            else:
                w = food.width() // 3
                pm = food.copy(i * w, 0, w, food.height()).scaled(
                    264, 180, Qt.KeepAspectRatio, Qt.SmoothTransformation
                )
                pm.setDevicePixelRatio(2)
            art.setPixmap(pm)
            art.setAlignment(Qt.AlignCenter)
            art.setFixedHeight(90)
            content.addWidget(art)
            detail = label(f"饱腹+{hunger}  心情+{mood}  精力+{energy}", 12, MUTED)
            detail.setAlignment(Qt.AlignCenter)
            content.addWidget(detail)
            use = button("喂食", lambda key=k: self.c.feed(key), "primary")
            buy = button(f"{price}  购买", lambda key=k: self.buy(key), "light", "coin", "#c48839")
            for b in (use, buy):
                b.setStyleSheet("padding:7px 7px")
            content.addWidget(row(use, buy, gap=6))
            self.items[k] = stock, use
            line.addWidget(item, 1)
        layout.addWidget(tray)
        layout.addWidget(row(label("魔女帽饰", 17, bold=True), None, label("戴上后跟随角色动作", 13, MUTED)))
        shelf, rack = box(False, gap=10)
        self.pin_buttons = {}
        for k, (title, price) in CHARMS.items():
            card, c = box(pad=10, card=True, gap=5)
            art = QLabel()
            pm = self.c.pin.piece(k) if k != "plain" else self.sprite("idle", 1)
            piece = pm.scaled(122, 122, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            piece.setDevicePixelRatio(2)
            art.setPixmap(piece)
            art.setAlignment(Qt.AlignCenter)
            c.addWidget(art)
            name = label(title, 14, INK, True)
            name.setAlignment(Qt.AlignCenter)
            c.addWidget(name)
            swap = button("", lambda key=k: self.c.wear(key))
            swap.setStyleSheet("padding:6px 4px; font-size:13px")
            c.addWidget(swap)
            self.pin_buttons[k] = swap
            rack.addWidget(card, 1)
        layout.addWidget(shelf)
        self.fx_hint = label("解锁后可随时切换", 13, MUTED)
        layout.addWidget(row(label("魔法光效", 17, bold=True), None, self.fx_hint))
        self.auras = {}
        wardrobe, wl = box(pad=(18, 12, 18, 12), card=True, gap=8)
        for glyph, (key, (name, price, color, desc)) in zip(
            ("wand", "star", "leaf", "snow", "sun"), AURAS.items()
        ):
            manage = button("", lambda k=key: self.buy(k))
            manage.setFixedWidth(130)
            wl.addWidget(
                row(
                    symbol(glyph, color if key != "starlight" else "#da9934", 24),
                    label(name, 15, bold=True),
                    label(desc, 13, MUTED),
                    None,
                    manage,
                    gap=15,
                )
            )
            self.auras[key] = manage
        layout.addWidget(wardrobe)
        layout.addStretch()
        return body

    def buy(self, key):
        previous_aura = self.j.aura
        stock = self.j.bag.get(key, 0)
        msg = self.j.shop(key)
        if key in AURAS and key == self.j.aura and key != "none" and not self.j.options["effects"]:
            msg += "，请在设置启用特效。"
        self.c.mark(msg)
        if self.j.aura != previous_aura and self.j.options["effects"]:
            self.pet._show_random_dialogue("aura_" + key)
        elif self.j.bag.get(key, 0) > stock:
            self.pet._show_random_dialogue("stock")

    def update_shop(self):
        j = self.j
        self.food_status.setText(f"饱腹 {j.food}      心情 {j.mood}      精力 {j.energy}")
        self.fx_hint.setText("解锁后可随时切换" if j.options["effects"] else "特效已关闭，可在个性设置中开启")
        for key, (stock, use) in self.items.items():
            stock.setText(f"× {j.bag[key]}")
            use.setEnabled(j.bag[key] > 0)
        for key, b in self.pin_buttons.items():
            b.setText("使用中" if key == j.pin else "换上" if key in j.pins else f"{CHARMS[key][1]} 星币解锁")
            b.setEnabled(key != j.pin)
        for key, b in self.auras.items():
            b.setText(
                "使用中" if key == j.aura else "换上" if key in j.owned else f"{AURAS[key][1]} 星币解锁"
            )
            b.setEnabled(key != j.aura)

    def travel(self):
        body, layout = box(gap=13, pad=(0, 0, 4, 0))
        header, h = box(pad=15, card=True)
        self.trip_status = label("", 15, PURPLE, True)
        self.trip_time = label("", 15, INK, True)
        self.trip_bar = meter("#8665bf")
        h.addWidget(row(symbol("mail"), self.trip_status, None, self.trip_time))
        h.addWidget(self.trip_bar)
        layout.addWidget(header)
        self.destinations = []
        for i, (name, duration, gain, note) in enumerate(TRIPS):
            card, c = box(False, card=True, gap=15, pad=10)
            art = Scenic(self.landscape(i), 94)
            art.setFixedWidth(148)
            c.addWidget(art)
            text, t = box(gap=5)
            stamp = button("查看明信片", lambda idx=i: self.postcard(idx), "flat", "mail")
            t.addWidget(row(label(name, 16, bold=True), stamp, None))
            desc = label("", 13, MUTED, wrap=True)
            t.addWidget(desc)
            c.addWidget(text, 1)
            go = button("出发", lambda idx=i: self.depart(idx), "light", "arrow")
            c.addWidget(go)
            self.destinations.append((stamp, desc, go))
            layout.addWidget(card)
        layout.addStretch()
        return body

    def postcard(self, i):
        if i not in self.j.cards:
            return
        location, _, _, note = TRIPS[i]
        dialog = QDialog(self)
        dialog.setWindowTitle(f"来自{location}的明信片")
        dialog.setObjectName("journal")
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.setWindowModality(Qt.WindowModal)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(19, 19, 19, 19)
        layout.setSpacing(12)
        height = min(420, max(180, self.height() - 220))
        art = Scenic(self.landscape(i), height if i < 4 else height // 2)
        art.setMinimumWidth(height if i < 4 else min(650, self.width() - 80))
        layout.addWidget(art)
        layout.addWidget(
            row(
                symbol("mail"),
                label(location, 20, INK, True),
                None,
                label(f"旅途来信   {i + 1:02d} / 05", 13, MUTED),
            )
        )
        layout.addWidget(label(note, 15, INK, wrap=True))
        layout.addWidget(
            row(
                label("寄信人    伊蕾娜", 13, PURPLE, True),
                None,
                button("收好", dialog.accept, "primary", "check"),
            )
        )
        dialog.open()

    def depart(self, i):
        traveling = bool(self.j.trip)
        result = self.j.depart(i, time.time())
        self.c.mark(result)
        if not traveling and self.j.trip and self.pet.isVisible():
            self.c.fly(trip=i)

    def update_travel(self):
        trip = self.j.trip
        if trip:
            name, duration, *_ = TRIPS[trip["index"]]
            left = min(duration, max(0, trip["due"] - int(time.time())))
            self.trip_status.setText(f"前往{name}  ·  退出后也会继续旅行")
            self.trip_time.setText(countdown(left))
            self.trip_bar.setValue(round(100 * (1 - left / duration)))
        else:
            self.trip_status.setText(f"已收集 {len(self.j.cards)} / 5 张明信片")
            self.trip_time.setText(f"精力 {self.j.energy}  ·  每次消耗 10")
        self.trip_bar.setVisible(bool(trip))
        for i, (stamp, desc, go) in enumerate(self.destinations):
            name, seconds, gain, note = TRIPS[i]
            stamp.setVisible(i in self.j.cards)
            desc.setText(
                f"{seconds // 60} 分钟   ·   {gain} 星币   ·   亲密度 +5"
                + ("\n" + note if i in self.j.cards else "")
            )
            go.setEnabled(not trip)
            go.setText("旅途中" if trip and trip["index"] == i else "出发")

    def game(self):
        body, layout = box(gap=12, pad=(0, 0, 4, 0))
        self.game_tabs = QButtonGroup(self)
        choices, choices_layout = box(False, gap=8)
        for i, (name, glyph) in enumerate((("星月翻牌", "game"), ("星河邮差", "mail"))):
            b = button(name, lambda n=i: self.switch_game(n), "tab", glyph)
            b.setCheckable(True)
            self.game_tabs.addButton(b, i)
            choices_layout.addWidget(b)
        choices_layout.addStretch()
        layout.addWidget(choices)
        self.memory_board, memory = box(gap=12)
        self.game_status = label("", 16, bold=True)
        self.best = label("", 13, MUTED)
        memory.addWidget(
            row(self.game_status, None, self.best, button("重新洗牌", self.restart, "light", "game"))
        )
        board, b = box(pad=20, card=True, gap=17)
        grid = QGridLayout()
        grid.setSpacing(12)
        self.tiles = []
        self.back = QPixmap(artwork_path(self.pet.root / "assets/scenes/card.png")).scaledToWidth(
            480, Qt.SmoothTransformation
        )
        for i in range(12):
            tile = MemoryCard(self.back)
            tile.clicked.connect(lambda checked=False, idx=i: self.flip(idx))
            self.tiles.append(tile)
            grid.addWidget(tile, i // 4, i % 4)
        b.addLayout(grid)
        b.addWidget(
            label(
                "每次翻开两张牌，找齐 6 对就能获得 8 枚星币。10 步内完成奖励提升到 12 枚。",
                13,
                MUTED,
                wrap=True,
            )
        )
        memory.addWidget(board)
        layout.addWidget(self.memory_board, 1)
        self.flip_timer = QTimer(self)
        self.flip_timer.setSingleShot(True)
        self.flip_timer.timeout.connect(self.resolve)
        self.faces = [
            self.sprite(name, n)
            for name, n in (
                ("angry", 5),
                ("happy", 4),
                ("sleep", 9),
                ("grab_hold", 2),
                ("sit", 6),
                ("blink", 1),
            )
        ]
        self.fly_board, flight = box(gap=12)
        self.courier = CourierField(self.c)
        self.mail_record = label("", 15, PURPLE, True)
        self.mail_button = button("开始飞行", self.courier.toggle, "primary", "feather")
        flight.addWidget(row(self.mail_record, None, label("每趟 40 秒", 13, MUTED), self.mail_button))
        flight.addWidget(self.courier, 1)
        help_box, h = box(card=True, pad=14, gap=7)
        h.addWidget(
            label("鼠标上下移动或按 ↑ ↓ 控制高度，空格暂停。切换页面或窗口会自动暂停。", 14, INK, wrap=True)
        )
        h.addWidget(
            label(
                "白信 +1，金信 +3，雷云 −2。每连收 5 封多得 1 分。每 3 分换 1 星币，向上取整，最多 18 枚。",
                13,
                MUTED,
                wrap=True,
            )
        )
        flight.addWidget(help_box)
        self.courier.finished.connect(self.mail_finished)
        self.courier.changed.connect(self.mail_status)
        layout.addWidget(self.fly_board, 1)
        self.switch_game(0)
        self.restart()
        return body

    def switch_game(self, i):
        self.game_tabs.button(i).setChecked(True)
        self.memory_board.setVisible(i == 0)
        self.fly_board.setVisible(i == 1)
        if i == 1:
            self.courier.setFocus()
        self.mail_status()

    def mail_finished(self, score):
        self.c.react(self.j.deliver(score), "star")

    def mail_status(self):
        state = self.courier.run.state
        self.mail_button.setText(
            {"ready": "开始飞行", "running": "暂停", "paused": "继续", "finished": "再飞一次"}[state]
        )
        self.mail_record.setText(f"最佳记录  {self.j.best_mail} 分" if self.j.best_mail else "尚无飞行记录")

    def restart(self):
        self.flip_timer.stop()
        self.deck = list(range(6)) * 2
        random.shuffle(self.deck)
        self.pair = []
        self.matched = set()
        self.moves = 0
        self.paint_game()

    def flip(self, idx):
        if not self.flip_timer.isActive() and idx not in self.pair and idx not in self.matched:
            self.pair.append(idx)
            if len(self.pair) == 2:
                self.moves += 1
                self.flip_timer.start(630)
        self.paint_game()

    def resolve(self):
        if len(self.pair) != 2:
            return
        a, b = self.pair
        self.pair.clear()
        if self.deck[a] == self.deck[b]:
            self.matched.update((a, b))
            if len(self.matched) == len(self.deck):
                self.c.react(self.j.win(self.moves), "magic")
        self.paint_game()

    def paint_game(self):
        for i, tile in enumerate(self.tiles):
            up = i in self.pair or i in self.matched
            tile.display(self.faces[self.deck[i]], up, i in self.matched, self.j.options["effects"])
            tile.setAccessibleName(f"第 {i + 1} 张牌，" + (f"图案 {self.deck[i] + 1}" if up else "未翻开"))
        self.game_status.setText(
            ("全部配对成功！" if len(self.matched) == 12 else f"已配对  {len(self.matched) // 2} / 6")
            + f"      {self.moves} 步"
        )
        self.best.setText(f"最佳记录  {self.j.best} 步" if self.j.best else "尚无记录")

    def focus(self):
        body, layout = box(gap=15, pad=(0, 0, 4, 0))
        timer, t = box(pad=20, card=True, gap=12)
        self.time_left = label("25:00", 42, PURPLE, True)
        self.focus_caption = label("", 14, MUTED)
        self.timer_bar = meter("#936fcb", 8)
        self.duration = QSpinBox()
        self.duration.setRange(1, 180)
        self.duration.setValue(25)
        self.duration.setSuffix(" 分钟")
        self.duration.valueChanged.connect(self.update_focus)
        self.kind = QComboBox()
        self.kind.addItems(["专注", "休息"])
        self.kind.currentIndexChanged.connect(self.timer_preset)
        self.begin = button("开始", self.start_timer, "primary", "clock")
        self.cancel = button("结束计时", self.pet._cancel_focus_timer, "flat")
        t.addWidget(row(self.time_left, None, self.focus_caption))
        t.addWidget(self.timer_bar)
        t.addWidget(row(self.kind, self.duration, None, self.cancel, self.begin))
        layout.addWidget(timer)
        creator, g = box(card=True, pad=17, gap=11)
        g.addWidget(
            row(label("待办与提醒", 17, bold=True), None, label("本机保存  ·  程序运行时提醒", 12, MUTED))
        )
        self.task = QLineEdit()
        # QLineEdit.maxLength counts UTF-16 code units. Validate Unicode text
        # on submit so a valid journal entry can always be edited losslessly.
        self.task.setToolTip(f"最多 {TASK_LENGTH} 个字符")
        self.task.setPlaceholderText("下一件想做的事…")
        self.task.returnPressed.connect(self.add_task)
        self.repeat = QComboBox()
        self.repeat.addItems(["仅待办", "单次提醒", "每天提醒"])
        self.task_time = QDateTimeEdit(QDateTime.currentDateTime().addSecs(1800))
        self.task_time.setDateRange(QDate.currentDate(), QDate(2199, 12, 31))
        self.task_time.setCalendarPopup(True)
        self.task_time.hide()
        self.repeat.currentIndexChanged.connect(self.time_kind)
        self.task_button = button("添加", self.add_task, "primary", "plus")
        g.addWidget(row(self.task, self.repeat, self.task_time, self.task_button))
        self.cancel_edit = button("取消编辑", self.finish_edit, "flat")
        self.cancel_edit.hide()
        g.addWidget(self.cancel_edit)
        layout.addWidget(creator)
        self.inbox, ib = box(card=True, pad=14)
        self.inbox_title = label("", 15, PURPLE, True)
        ib.addWidget(row(symbol("mail"), self.inbox_title, None, button("全部已读", self.read_inbox, "flat")))
        self.notices = label("", 14, INK, wrap=True)
        ib.addWidget(self.notices)
        layout.addWidget(self.inbox)
        self.empty_tasks = label("清单还是空的。把想做的第一件小事写下来吧。", 14, MUTED)
        layout.addWidget(self.empty_tasks)
        tasks, self.task_list = box(gap=8)
        self.tasks_widget = tasks
        layout.addWidget(tasks)
        self.undo = button("撤销上次移除", self.undo_delete, "flat")
        self.undo.hide()
        layout.addWidget(self.undo)
        layout.addStretch()
        return body

    def read_inbox(self):
        self.j.inbox.clear()
        self.c.mark("已读提醒已清除，原待办仍保留。")

    def time_kind(self, idx):
        self.task_time.setDisplayFormat("yyyy/MM/dd HH:mm" if idx == 1 else "HH:mm")
        self.task_time.setCalendarPopup(idx == 1)
        self.task_time.setVisible(idx != 0)

    def timer_preset(self, idx):
        self.duration.setValue(5 if idx else 25)

    def start_timer(self):
        if self.j.timer:
            self.c.pause_timer()
        else:
            self.pet._start_focus_timer(self.duration.value() * 60, self.kind.currentText())

    def edit_task(self, idx):
        self._editing_task = item = self.j.errands[idx]
        self.task.setText(item["text"])
        self.repeat.setCurrentIndex(2 if item["minute"] >= 0 else 1 if item["due"] else 0)
        if item["due"]:
            self.task_time.setDateTime(QDateTime.fromSecsSinceEpoch(item["due"]))
        self._editing_schedule = (self.repeat.currentIndex(), self.task_time.text())
        self.task_button.setText("保存")
        self.cancel_edit.show()
        self.task.setFocus()
        self.task.selectAll()
        self._pages[4].ensureWidgetVisible(self.task)

    def finish_edit(self):
        self._editing_task = None
        self._editing_schedule = None
        self.task.clear()
        self.repeat.setCurrentIndex(0)
        self.task_button.setText("添加")
        self.cancel_edit.hide()

    def contains_key(self, value):
        if hasattr(self, "chat_pane"):
            return self.chat_pane.setup.contains_key(value)
        return secret_like(value)

    def add_task(self):
        idx = self.repeat.currentIndex()
        dt = self.task_time.dateTime().toPython()
        title = clean_line(self.task.text())
        if self.contains_key(title):
            self.task.clear()
            self.message("疑似 API Key，未保存。请在「悄悄话」的「连接设置」中填写。")
            return
        if len(title) > TASK_LENGTH:
            self.message(f"待办最多 {TASK_LENGTH} 个字符，请缩短后再保存。")
            return
        minute, due = -1, 0
        same_schedule = self._editing_task is not None and self._editing_schedule == (
            idx,
            self.task_time.text(),
        )
        if same_schedule:
            # Preserve the live due time even if the reminder fired while the
            # editor was open, or its original timestamp included seconds.
            minute = self._editing_task["minute"]
            due = self._editing_task["due"]
        elif idx == 1:
            try:
                due = int(dt.replace(second=0, microsecond=0).timestamp())
            except (OverflowError, OSError, ValueError):
                self.message("提醒时间无效，请重新选择。")
                return
            if due <= time.time():
                self.message("请选择将来的提醒时间。")
                return
        elif idx == 2:
            minute = dt.hour * 60 + dt.minute
            due = daily_next(time.time(), minute)
        if self._editing_task is not None:
            staged = type(self.j)()
            if not staged.add(title, due, minute):
                self.message("请输入待办内容。")
                return
            updated = staged.errands[0]
            updated["rewarded"] = self._editing_task["rewarded"]
            updated["done"] = self._editing_task["done"] and (same_schedule or not due)
            self._editing_task.update(updated)
            self.finish_edit()
            self.c.mark("待办已更新")
            return
        if not self.j.add(title, due, minute):
            self.message("请输入待办内容，最多保留 100 项。")
            return
        self.task.clear()
        self.c.mark("已添加提醒" if due else "已添加待办")

    def delete_task(self, idx):
        if self._editing_task is self.j.errands[idx]:
            self.finish_edit()
        self.deleted = (idx, self.j.errands.pop(idx))
        self.undo.show()
        self.c.mark("已移除，可在清单底部撤销。")

    def undo_delete(self):
        if self.deleted is None:
            return
        if len(self.j.errands) >= TASK_CAPACITY:
            self.message("清单已满，无法撤销。下次移除会替换这条记录。")
            return
        self.j.errands.insert(*self.deleted)
        self.deleted = None
        self.undo.hide()
        self.c.mark("已恢复待办")

    def check_task(self, idx):
        self.j.toggle(self.j.errands[idx])
        self.c.mark()

    def update_focus(self, *_):
        timer = self.j.timer
        if timer:
            left = timer["paused"] or self.pet.focus_timer.remaining_seconds()
            self.timer_bar.setValue(round(100 * (1 - left / timer["seconds"])))
            self.begin.setText("继续" if timer["paused"] else "暂停")
            title = timer["label"] + ("已暂停" if timer["paused"] else "进行中")
        else:
            left = self.duration.value() * 60
            self.timer_bar.setValue(0)
            self.begin.setText("开始")
            title = "准备就绪"
        self.time_left.setText(countdown(left))
        self.focus_caption.setText(title + f"    ·    今日已专注 {self.j.daily.get('focus', 0)} 分钟")
        self.kind.setEnabled(not timer)
        self.duration.setEnabled(not timer)
        self.cancel.setVisible(bool(timer))
        if self._last_inbox != self.j.inbox:
            self._last_inbox = self.j.inbox.copy()
            self.inbox.setVisible(bool(self.j.inbox))
            self.inbox_title.setText(f"到期提醒  ·  {len(self.j.inbox)}")
            self.notices.setText("\n".join(self.j.inbox))
        items = self.j.errands
        self.empty_tasks.setVisible(not items)
        self.tasks_widget.setVisible(bool(items))
        trim_rows(self.task_list, len(items))
        for idx, item in enumerate(items):
            if idx == self.task_list.count():
                self.task_list.addWidget(TaskRow(self, idx))
            self.task_list.itemAt(idx).widget().sync(item)

    def chat(self):
        self.chat_pane = ChatPane(self.c)
        return self.chat_pane

    def memories(self):
        body, layout = box(gap=15, pad=(0, 0, 4, 0))
        self.week_box, stats = box(card=True, pad=16, gap=12)
        self.week_total = label("", 14, PURPLE, True)
        stats.addWidget(row(symbol("clock"), label("近七日专注", 17, bold=True), None, self.week_total))
        bars, columns = box(False, gap=10)
        self.week_days = []
        for i in range(7):
            holder, column = box(gap=5)
            count = label("", 13, PURPLE, True)
            count.setAlignment(Qt.AlignCenter)
            column.addWidget(count)
            bar = QProgressBar()
            bar.setTextVisible(False)
            bar.setOrientation(Qt.Vertical)
            bar.setFixedSize(24, 62)
            color = "#966cd1" if i == 6 else "#75b8b4"
            bar.setStyleSheet(
                f"QProgressBar {{border:none;border-radius:4px;}} QProgressBar::chunk {{background:{color};border-radius:4px;}}"
            )
            column.addWidget(bar, 0, Qt.AlignHCenter)
            day = label("", 13, MUTED)
            day.setAlignment(Qt.AlignCenter)
            column.addWidget(day)
            columns.addWidget(holder, 1)
            self.week_days.append((count, bar, day))
        stats.addWidget(bars)
        layout.addWidget(self.week_box)
        self.badge_summary = label("", 14, MUTED)
        layout.addWidget(row(label("旅途勋章", 17, bold=True), None, self.badge_summary))
        self.medals = []
        grid = QGridLayout()
        grid.setSpacing(12)
        for i, (title, condition, key, goal) in enumerate(BADGES):
            card, c = box(card=True, pad=14, gap=7)
            sym = QLabel()
            progress = label("", 12, PURPLE, True)
            c.addWidget(row(sym, label(title, 15, bold=True), None, progress))
            c.addWidget(label(condition, 13, MUTED))
            bar = meter("#d8a048", 6)
            c.addWidget(bar)
            grid.addWidget(card, i // 3, i % 3)
            self.medals.append((sym, progress, bar))
        layout.addLayout(grid)
        log, content = box(card=True, pad=18, gap=13)
        content.addWidget(
            row(symbol("book"), label("旅行日记", 17, bold=True), None, label("最近 60 条", 13, MUTED))
        )
        events, self.events = box(gap=12)
        content.addWidget(events)
        layout.addWidget(log)
        layout.addStretch()
        return body

    def update_memories(self):
        week = self.j.week(time.time())
        minutes = sum(m for _, m in week)
        self.week_box.setVisible(bool(minutes))
        self.week_total.setText(f"共 {minutes} 分钟   ·   {sum(1 for _, value in week if value)} 天有记录")
        maximum = max(1, max(m for _, m in week))
        for i, ((date, value), (count, bar, day)) in enumerate(zip(week, self.week_days)):
            count.setText(str(value))
            bar.setRange(0, min(maximum, 1000000))
            bar.setValue(min(value, 1000000))
            day.setText("今天" if i == 6 else f"{date.month}/{date.day}")
            bar.setAccessibleName(f"{date.month} 月 {date.day} 日专注 {value} 分钟")
        total = 0
        for (_, _, key, goal), (sym, progress, bar) in zip(BADGES, self.medals):
            n = min(goal, self.j.badge_count(key))
            total += n == goal
            sym.setPixmap(icon("star", "#d59b38" if n == goal else "#c3bbd4", 22).pixmap(QSize(22, 22), 2.0))
            progress.setText("达成" if n == goal else f"{n}/{goal}")
            bar.setValue(round(n * 100 / goal))
        self.badge_summary.setText(f"已获得 {total} / {len(BADGES)}")
        if self._last_diary != self.j.events:
            self._last_diary = self.j.events.copy()
            lines = self.j.events or ["一起走过的每一步，都会成为回忆。"]
            trim_rows(self.events, len(lines))
            for i, text in enumerate(lines):
                if i == self.events.count():
                    self.events.addWidget(label(text, 14, MUTED, wrap=True))
                else:
                    self.events.itemAt(i).widget().setText(text)

    def settings(self):
        body, layout = box(gap=14, pad=(0, 0, 4, 0))

        def card(title, glyph):
            frame, l = box(pad=17, card=True, gap=11)
            l.addWidget(row(symbol(glyph), label(title, 17, bold=True), None))
            layout.addWidget(frame)
            return l

        appearance = card("桌面显示", "sun")
        self.nickname = QLineEdit()
        self.nickname.setToolTip(f"最多 {NICKNAME_LENGTH} 个字符")
        self.nickname.setPlaceholderText("旅行者")
        self.nickname.editingFinished.connect(self.rename)
        appearance.addWidget(
            row(
                label("我的称呼"),
                self.nickname,
                None,
                button("恢复大小", self.restore_scale),
                button("找回桌宠", self.recover),
            )
        )
        self.scene_choice = QComboBox()
        self.theme_choice = QComboBox()
        for text, value in (("明亮", "light"), ("夜色", "night"), ("跟随时间", "auto")):
            self.theme_choice.addItem(text, value)
        self.theme_choice.currentIndexChanged.connect(
            lambda _: self.c.option("theme", self.theme_choice.currentData())
        )
        for text, value in (("跟随时间", "auto"), ("晴日河畔", "morning"), ("暮色城堡", "twilight")):
            self.scene_choice.addItem(text, value)
        self.scene_choice.currentIndexChanged.connect(
            lambda _: self.c.option("scene", self.scene_choice.currentData())
        )
        appearance.addWidget(
            row(label("手帐主题"), self.theme_choice, None, label("首页风景"), self.scene_choice)
        )
        self.theme_choice.setToolTip("跟随时间时，晚上 7 点到次日早上 7 点使用夜色。")
        self.scene_choice.setToolTip("跟随时间时，早上 6 点到下午 5 点显示晴日河畔。")
        self.screen_choice = QComboBox()
        self.dock_choice = QComboBox()
        self.dock_choice.addItems(["右下角", "底部居中", "左下角"])
        self.screen_signature = None
        appearance.addWidget(
            row(
                label("停靠位置"),
                self.screen_choice,
                self.dock_choice,
                None,
                button("移到这里", self.dock_pet, "light", "pin"),
            )
        )
        for key, title, low, high in (
            ("scale", "角色大小", 16, 80),
            ("opacity", "不透明度", 30, 100),
            ("speed", "行走速度", 50, 200),
        ):
            slider = QSlider(Qt.Horizontal)
            slider.setRange(low, high)
            slider.setAccessibleName(title)
            value = label("", 13, PURPLE, True)
            value.setFixedWidth(62)
            self.sliders[key] = (slider, value)
            slider.valueChanged.connect(lambda n, k=key: self.slide(k, n))
            appearance.addWidget(row(label(title), slider, value, gap=16))
        groups = [
            (
                appearance,
                (
                    ("top", "窗口置顶"),
                    ("click_through", "鼠标穿透"),
                    ("remember", "记住位置与大小"),
                    ("remember_preferences", "记住运行设置"),
                    ("start_on_login", "开机启动"),
                    ("tray_start", "启动时隐藏"),
                ),
            ),
            (
                card("动作与陪伴", "wand"),
                (
                    ("auto_behavior", "自主活动"),
                    ("auto_walk", "自动行走"),
                    ("follow", "跟随鼠标散步"),
                    ("gravity", "左键抓起后下落"),
                    ("snap", "左键边缘吸附"),
                    ("effects", "魔法与光效"),
                    ("bubbles", "对话气泡"),
                    ("greeting", "启动问候"),
                    ("voice", "朗读回复与互动"),
                    ("petting", "轻抚帽子"),
                    ("ambient", "主动搭话"),
                ),
            ),
            (
                card("专注与提醒", "clock"),
                (
                    ("silent", "全局勿扰"),
                    ("quiet_focus", "计时期间勿扰"),
                    ("fullscreen", "全屏时隐藏"),
                    ("reading", "专注时读书"),
                    ("hourly", "整点报时"),
                    ("chime", "提示音"),
                    ("pause_hidden", "隐藏时暂停"),
                    ("counter", "桌面倒计时"),
                    ("game_sound", "互动音效"),
                ),
            ),
        ]
        for group, items in groups:
            grid = QGridLayout()
            grid.setSpacing(8)
            for i, (key, title) in enumerate(items):
                cb = QCheckBox(title)
                self._checks[key] = cb
                action = getattr(self.pet, f"_{key}_action", None)
                if action is not None:
                    self._actions[key] = action
                cb.clicked.connect(lambda value, k=key: self.checked(k, value))
                grid.addWidget(cb, i // 3, i % 3)
            group.addLayout(grid)
        self.startup_note = label(
            "已有开机启动项指向其他位置。勾选“开机启动”可将它改为当前程序。", 12, "#9d5530", wrap=True
        )
        appearance.addWidget(self.startup_note)
        appearance.addWidget(
            label(
                "记住运行设置会保存置顶、穿透、自主活动与自动行走。其他偏好会自动保存。", 12, MUTED, wrap=True
            )
        )
        groups[1][0].addWidget(
            label(
                "不用按键，在帽子上左右来回移动鼠标即可轻抚。主动搭话只在空闲时偶尔显示气泡。",
                12,
                MUTED,
                wrap=True,
            )
        )
        self.water = QSpinBox()
        self.water.setRange(0, 240)
        self.water.setSpecialValueText("关闭")
        self.water.setSuffix(" 分钟")
        self.water.valueChanged.connect(lambda v: self.c.option("water", v))
        groups[2][0].addWidget(row(label("喝水提醒间隔"), self.water, None, label("设为 0 关闭", 12, MUTED)))
        groups[2][0].addWidget(
            label("勿扰期间不显示气泡、不朗读或推送提醒，待办仍保留在清单中。", 12, MUTED, wrap=True)
        )
        voice = card("朗读音色", "mic")
        jp = self.c.japanese
        self.voice_choice = QComboBox()
        self.voice_choice.setAccessibleName("朗读音色")
        if jp.available:
            self.voice_choice.addItem("伊蕾娜 · 日语（自动）", "auto")
            self.voice_choice.addItem("伊蕾娜 · 日语（CPU）", "cpu")
        self.voice_choice.addItem("Windows · 系统中文", "system")
        self.voice_choice.setCurrentIndex(self.voice_choice.findData(jp.mode))
        self.voice_choice.activated.connect(self.choose_voice)
        voice.addWidget(row(self.voice_choice, button("试听", self.test_voice), button("停止", self.c.stop_voice), None))
        voice.addWidget(label(
            "文字保持中文。常用台词直接播放，新回复在本机翻译并合成。首次加载较慢，自动模式优先用独立显卡。"
            if jp.available else "当前使用系统中文。安装日语语音包后重新启动，即可选择伊蕾娜音色。",
            12, MUTED, wrap=True,
        ))
        self.voice_status = label("", 12, MUTED, wrap=True)
        jp.changed.connect(self.update_voice_status)
        voice.addWidget(self.voice_status)
        self.update_voice_status()
        dsh = card("DeepSeek Harness · 可选插件", "wand")
        self.dsh_check = QCheckBox("DSH 联动")
        self.dsh_check.setEnabled(self.c.dsh.directory is not None)
        self.dsh_check.clicked.connect(self.c.dsh.enable)
        self.dsh_status = label("", 13, PURPLE, wrap=True)
        dsh.addWidget(row(self.dsh_check, self.dsh_status, None,
                          button("复制插件路径", lambda: copy_plugin_path(self.c))))
        dsh.addWidget(label(
            "在 DSH 的「插件 → 添加插件」粘贴本机路径，安装并启用。日常只接收任务状态。"
            "在「悄悄话 → DSH 任务」用一次性任务码单独发送任务，审批仍在 DSH 中进行。",
            12, MUTED, wrap=True,
        ))
        self.c.dsh.changed.connect(self.update_dsh)
        self.update_dsh()
        system = card("快捷键与存档", "settings")
        for k, text in (
            ("hotkeys", "全局快捷键    Ctrl + Alt + E  打开手帐     Ctrl + Alt + H  显示或隐藏桌宠"),
            ("economy", "节能模式    降低动作刷新频率"),
        ):
            cb = self._checks[k] = QCheckBox(text)
            cb.clicked.connect(lambda value, key=k: self.checked(key, value))
            system.addWidget(cb)
        system.addWidget(
            label("按住 Ctrl 滚轮缩放，鼠标中键打开手帐。开启穿透后可从系统托盘恢复。", 13, MUTED, wrap=True)
        )
        system.addWidget(
            row(
                button("导出手帐", self.export_data),
                button("导入手帐", self.import_data),
                button("打开数据目录", self.folder),
                None,
                label(f"v{VERSION}", 12, MUTED),
            )
        )
        system.addWidget(
            label(
                "手帐保存在本机，包含养成进度、偏好、旅行记录和待办，不含聊天内容或 API 密钥。导出的 JSON 为明文，请妥善保管。",
                12,
                MUTED,
                wrap=True,
            )
        )
        layout.addStretch()
        return body

    def update_dsh(self):
        self.dsh_check.setChecked(self.c.dsh.enabled)
        self.dsh_status.setText(self.c.dsh.status)

    def update_voice_status(self):
        self.voice_status.setText(self.c.japanese.status)
        self.voice_status.setVisible(bool(self.c.japanese.status))

    def choose_voice(self, index):
        self.c.stop_voice()
        if not self.c.japanese.choose(self.voice_choice.itemData(index)):
            self.voice_choice.setCurrentIndex(self.voice_choice.findData(self.c.japanese.mode))
        elif self.j.options["voice"]:
            self.c.speak(GREETING)

    def test_voice(self):
        if self.c.quiet:
            self.message("勿扰期间不会朗读。")
        else:
            self.c.speak(GREETING, preview=True)

    def rename(self):
        name = clean_line(self.nickname.text()) or "旅行者"
        if self.contains_key(name):
            self.nickname.setText(self.j.options["nickname"])
            self.message("疑似 API Key，已保留原称呼。")
            return
        if len(name) > NICKNAME_LENGTH:
            self.nickname.setText(self.j.options["nickname"])
            self.message(f"称呼最多 {NICKNAME_LENGTH} 个字符，已保留原称呼。")
            return
        self.nickname.setText(name)
        if self.j.options["nickname"] != name:
            self.c.option("nickname", name)

    def restore_scale(self):
        self.pet._restore_scale()
        self.update_settings()

    def dock_pet(self):
        index = self.screen_choice.currentIndex()
        screens = QApplication.screens()
        if 0 <= index < len(screens):
            self.pet.dock(screens[index], ("right", "center", "left")[self.dock_choice.currentIndex()])
        self.refresh()

    def checked(self, key, value):
        if key in self._actions:
            a = self._actions[key]
            if a.isEnabled() and a.isChecked() != value:
                a.trigger()
        else:
            self.c.option(key, value)
        self.update_settings()

    def slide(self, key, value):
        if key == "scale":
            self.pet._set_scale(value / 100)
        else:
            self.c.option(key, value)
        self.update_settings()

    def update_settings(self):
        self.startup_note.setVisible(self.pet.startup_manager.stale)
        screens = QApplication.screens()
        signature = [(screen.name(), screen.availableGeometry()) for screen in screens]
        if self.screen_signature != signature:
            self.screen_signature = signature
            self.screen_choice.clear()
            for idx, screen in enumerate(screens):
                size = screen.size()
                self.screen_choice.addItem(f"屏幕 {idx + 1}   {size.width()} × {size.height()}")
            if self.pet.screen() in screens:
                self.screen_choice.setCurrentIndex(screens.index(self.pet.screen()))
        with QSignalBlocker(self.scene_choice):
            self.scene_choice.setCurrentIndex(self.scene_choice.findData(self.j.options["scene"]))
        with QSignalBlocker(self.theme_choice):
            self.theme_choice.setCurrentIndex(self.theme_choice.findData(self.j.options["theme"]))
        if not self.nickname.hasFocus():
            self.nickname.setText(self.j.options["nickname"])
        for key, cb in self._checks.items():
            if key in self._actions:
                a = self._actions[key]
                cb.setEnabled(a.isEnabled())
                cb.setChecked(a.isChecked())
            else:
                cb.setChecked(self.j.options[key])
        self._checks["follow"].setEnabled(
            self.pet.behavior.auto_behavior_enabled and self.pet.behavior.auto_walk_enabled
        )
        with QSignalBlocker(self.water):
            self.water.setValue(self.j.options["water"])
        for k, (slider, value) in self.sliders.items():
            n = round(self.pet.settings["window"]["scale"] * 100) if k == "scale" else self.j.options[k]
            with QSignalBlocker(slider):
                slider.setValue(n)
            value.setText(f"{n} %")

    def folder(self):
        if self.c.store:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.c.store.path.parent)))

    def export_data(self):
        path, _ = QFileDialog.getSaveFileName(self, "导出手帐", "Elaina-journal.json", "JSON (*.json)")
        if path:
            try:
                self.c.export_to(Path(path))
                self.message("已导出手帐。")
            except (ValueError, OSError):
                self.message("导出失败，请检查路径与权限。")

    def import_data(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入手帐", "", "JSON (*.json)")
        if not path:
            return
        if (
            QMessageBox.question(
                self,
                "确认恢复手帐",
                "这将替换养成进度和待办，并在本机备份当前手帐。保留本机偏好和正在进行的计时。继续吗？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        try:
            self.c.import_from(Path(path))
            self.deleted = None
            if hasattr(self, "undo"):
                self.undo.hide()
                self.finish_edit()
            if hasattr(self, "tiles"):
                self.restart()
                self.courier.reset()
        except (OSError, ValueError, RecursionError):
            self.message("恢复失败，请检查文件格式、版本与本机数据目录。")

    def refresh(self):
        now = datetime.now()
        self.date.setText(f"  {now.month} 月 {now.day} 日   星期{'一二三四五六日'[now.weekday()]}")
        self.coins.setText(f"{self.j.coins} 星币")
        self.bond.setText(f"{self.j.bond} 亲密度")
        update = (
            self.update_home,
            self.update_shop,
            self.update_travel,
            self.paint_game,
            self.update_focus,
            None,
            self.update_memories,
            self.update_settings,
        )[self.current]
        if update:
            update()
        self.nav[4].setText("  专注清单" + ("  •" if self.j.inbox else ""))
        self.show_pet.setText("隐藏桌宠" if self.pet.isVisible() else "显示桌宠")

    def live(self):
        if self.current == 0:
            self.update_home_actions()
            self.update_landscape()
        elif self.current == 4:
            self.update_focus()
        elif self.current == 2:
            self.update_travel()
        elif self.current == 7:
            self.update_settings()
        self.show_pet.setText("隐藏桌宠" if self.pet.isVisible() else "显示桌宠")
