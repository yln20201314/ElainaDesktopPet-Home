"""Review fixed actions in a local UI. No network, shell, or free-form program paths."""

from __future__ import annotations

import ctypes
import sys
import time
from pathlib import Path
from urllib.parse import quote_plus

from PySide6.QtCore import QProcess, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QTextBrowser, QVBoxLayout, QWidget

from . import agent_files
from .agent import APPS, PETS
from .journal import daily_next
from .state_machine import PetState
from .style import PURPLE, button, label, row, symbol
from .voice_input import speech_environment


def launch(app):
    if sys.platform != "win32":
        return False
    path = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetSystemDirectoryW(path, len(path))
    if not 0 < length < len(path):
        return False
    binary = {"calculator": "calc.exe", "notepad": "notepad.exe"}[app]
    process = QProcess()
    process.setProgram(str(Path(path.value) / binary))
    process.setWorkingDirectory(path.value)
    process.setProcessEnvironment(speech_environment())
    # The instance overload returns bool on PySide 6.12. Other bindings
    # can include a process ID, so use the success flag in either case.
    started = process.startDetached()
    return started[0] if isinstance(started, tuple) else started


def browse(words):
    return QDesktopServices.openUrl(QUrl("https://www.bing.com/search?q=" + quote_plus(words)))


class Review(QWidget):
    def __init__(self, chat):
        super().__init__()
        self.chat = chat
        self.steps = ()
        self.files = None
        self.previous = None
        self.undoing = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.origin = label("", 13, PURPLE, wrap=True)
        self.details = QTextBrowser()
        self.details.setOpenLinks(False)
        self.details.setAccessibleName("待确认的操作清单")
        self.info = label("", 13, "#695d80", wrap=True)
        self.reject = button("取消", self.dismiss)
        self.choose = button("选择文件夹", self.select)
        self.confirm = button("确认执行", self.execute, "primary", "check")
        layout.addWidget(row(symbol("wand"), label("确认操作", 18, bold=True), None, self.origin))
        layout.addWidget(self.details, 1)
        layout.addWidget(self.info)
        # Keep confirmation clear of the send button, even on a double click.
        layout.addWidget(row(self.confirm, self.choose, None, self.reject))

    def show_plan(self, steps, source):
        self.discard()
        self.steps = steps
        self.origin.setText(source + "  ·  等待确认")
        selecting = steps[0].action == "organize"
        self.choose.setVisible(selecting)
        self.confirm.setEnabled(not selecting)
        self.confirm.setText("确认执行")
        if selecting:
            description = "只整理所选文件夹的第一层。图片、文档、音频、视频和压缩包将分类移入「伊蕾娜整理」。\n\n不会覆盖已有文件。快捷方式、程序、隐藏项和子目录会跳过。"
            self.info.setText("目录由你选择，文件名仅用于本机预览。请先关闭正在编辑的文件。")
        else:
            description = "\n\n".join(f"{i}.  {step.describe()}" for i, step in enumerate(steps, 1))
            note = "按顺序执行，失败时停止。已完成的步骤会保留。"
            if any(s.action == "search" for s in steps):
                note += " 搜索词会发往必应，浏览器可能保存记录。"
            self.info.setText(note)
        self.details.setPlainText(description)
        self.chat.pages.setCurrentWidget(self)
        self.reject.setFocus()

    def select(self):
        if not self.steps or self.steps[0].action != "organize" or self.chat.companion.pet.isolated:
            return
        original = self.steps
        folder = QFileDialog.getExistingDirectory(
            self, "选择要整理的文件夹", "", QFileDialog.ShowDirsOnly | QFileDialog.DontResolveSymlinks
        )
        if not folder or original is not self.steps or not self.isVisible():
            return
        self.files = None
        self.confirm.setEnabled(False)
        try:
            plan = agent_files.scan(Path(folder))
        except (ValueError, OSError):
            self.details.setPlainText(
                "无法预览此位置。请选择可读写的普通本机文件夹，避开程序、系统和链接目录。"
            )
            return
        self.files = plan
        self.describe_files()
        self.info.setText(
            f"将移动 {len(plan.moves)} 项，跳过 {plan.skipped} 项。本次运行可撤销最近一次整理，保留空目录。"
        )
        self.confirm.setEnabled(bool(plan.moves))
        self.confirm.setText(f"移动 {len(plan.moves)} 项")

    def describe_files(self):
        plan = self.files
        rows = [f"文件夹  ·  {plan.root}\n"]
        for source, target in plan.moves:
            if self.undoing:
                source, target = target, source
            rows.append(f"{source.relative_to(plan.root)}  →  {target.relative_to(plan.root)}")
        self.details.setPlainText("\n".join(rows))

    def undo(self):
        if not self.previous:
            self.chat.answer("这次运行还没有可以撤销的文件整理。", speak=False)
            return
        self.discard()
        self.files = self.previous
        self.undoing = True
        self.origin.setText("本机  ·  撤销整理")
        self.describe_files()
        self.info.setText("将原样移回未发生变化的文件。冲突项会跳过，不覆盖同名文件。")
        self.confirm.setEnabled(True)
        self.confirm.setText("确认撤销")
        self.choose.hide()
        self.chat.pages.setCurrentWidget(self)
        self.reject.setFocus()

    def discard(self):
        self.steps = ()
        self.files = None
        self.undoing = False
        self.details.clear()
        self.confirm.setEnabled(False)

    def dismiss(self):
        self.discard()
        self.chat.pages.setCurrentWidget(self.chat.conversation)
        self.chat.status.setText("已取消，没有执行操作。")
        self.chat.input.setFocus()

    def execute(self):
        if not self.isVisible() or not self.confirm.isEnabled() or self.window().isMinimized():
            return
        self.confirm.setEnabled(False)
        reports = []
        if self.files:
            result = self.files.undo() if self.undoing else self.files.apply()
            if self.undoing:
                self.previous = result.retry
                reports.append(f"已移回 {len(result.moves)} 项，跳过 {result.failed} 项。")
                if self.previous:
                    reports.append("处理同名冲突后可再次输入「撤销整理」。已改动的文件仍会跳过。")
            else:
                if result.moves:
                    self.previous = result
                reports.append(
                    f"已整理 {len(result.moves)} 项，跳过 {self.files.skipped + result.failed} 项。"
                )
                if result.moves:
                    reports.append("本次运行可输入「撤销整理」复核并移回。")
        else:
            for step in self.steps:
                try:
                    ok, message = self.run_step(step)
                except (OSError, ValueError, OverflowError):
                    ok, message = False, "操作未完成，请检查本机权限。"
                reports.append(message)
                if not ok:
                    break
        self.discard()
        self.chat.pages.setCurrentWidget(self.chat.conversation)
        self.chat.input.setFocus()
        if reports:
            self.chat.answer("\n".join(reports), speak=False)

    def run_step(self, step):
        c = self.chat.companion
        p, j = c.pet, c.data
        action, value = step.action, step.value
        if action == "pet":
            if p._paused_at is not None or not p.isVisible() or p._press_active:
                return False, "请先显示桌宠并继续动作。"
            if p.state_machine.current in (
                PetState.LAND_IMPACT,
                PetState.DROP_FALL,
                PetState.GET_UP,
                PetState.FALLEN,
                PetState.GRAB_HOLD,
                PetState.GRAB_ENTER,
                PetState.DRAGGING,
            ):
                return False, "等我落稳再试吧。"
            if value == "wake" and p.state_machine.current not in (PetState.SLEEP, PetState.SLEEP_ENTER):
                return False, "我已经醒着啦。"
            if value == "stand" and p.state_machine.current not in (PetState.SIT, PetState.SIT_ENTER):
                return False, "我现在没有坐着。"
            if value == "walk_stop" and not p.walk_session:
                return False, "我现在没有走路。"
            line = p._on_pet_action(value)
            if line is False:
                return False, "等我结束当前动作再试吧。"
            if value == "fly" and not c.flight:
                return False, "等我站好再起飞吧。"
            return True, line or f"已请求动作「{PETS[value]}」。"
        if action in ("open", "search"):
            if p.isolated:
                return False, "自检期间不启动其他应用。"
            if action == "open":
                return (True, f"已启动{APPS[value]}。") if launch(value) else (False, "应用未能启动。")
            return (True, "已将搜索交给默认浏览器。") if browse(value) else (False, "浏览器未能启动。")
        if action in ("focus", "rest"):
            if j.timer or p.focus_timer.active:
                return False, "已有进行中或暂停的计时，请先到「专注清单」处理。"
            p._start_focus_timer(int(value) * 60, "专注" if action == "focus" else "休息")
            report = "已开始" + step.describe() + "。"
        elif action in ("task", "daily", "remind"):
            minute, due, title = -1, 0, value
            if action == "daily":
                stamp, title = value.split("|")
                h, m = map(int, stamp.split(":"))
                minute = h * 60 + m
                due = daily_next(time.time(), minute)
            elif action == "remind":
                minutes, title = value.split("|")
                due = int(time.time()) + int(minutes) * 60
            if not j.add(title, due, minute):
                return False, "未能添加，请检查清单容量。"
            c.mark()
            report = "已加入「专注清单」" + ("，到时会提醒你。" if due else "。")
        else:
            return False, "未执行未知操作。"
        if not c.flush():
            return False, report + "本次更改仅在内存中生效，手帐保存失败。"
        return True, report
