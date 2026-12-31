"""Connect persistent features to the desktop pet without a second animation clock."""

from __future__ import annotations

import logging
import math
import time
from collections import deque
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QPixmap, QTransform
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from .artwork import artwork_path
from .cues import Sounds
from .desktop import Shortcuts, fullscreen
from .dsh_link import DshLink, FLAG as DSH_FLAG, LINK as DSH_LINK
from .effects import Effects
from .interaction import HeadStroke, TimerBadge
from .journal import Journal, JournalStore, atomic_write, encode, read_save
from .japanese_voice import JapaneseVoice, PREFERENCE as VOICE_CHOICE
from .voice_lines import GREETING
from .memories import FILENAME as MEMORY_FILE, MemoryStore
from .state_machine import PetState
from .style import MENU_STYLE, NIGHT_MENU, dark_mode
from .walk_system import WalkDirection
from .wardrobe import Wardrobe

DEFERRED_NOTICE = "勿扰期间有新消息，请查看专注清单和旅行日记。"


def countdown(seconds):
    m, s = divmod(max(0, int(seconds)), 60)
    return f"{m:02d}:{s:02d}"


class Companion(QObject):
    changed = Signal()
    feedback = Signal(str)

    def __init__(self, pet, path: Path | None):
        super().__init__(pet)
        self.pet = pet
        self.store = JournalStore(path) if path is not None else None
        self.data = self.store.load() if self.store else Journal()
        self.memories = MemoryStore(path.with_name(MEMORY_FILE) if path else None)
        self.panel = self.voice = None
        self._waiting_actions = deque(maxlen=2)
        self._action_voice_active = False
        self.japanese = JapaneseVoice(self)
        self.japanese.notice.connect(self.feedback.emit)
        self.japanese.finished.connect(self._next_action_voice)
        self.dsh = DshLink(self)
        self.dsh.event.connect(self.dsh_reaction)
        self.dsh.notice.connect(self.feedback.emit)
        self._dsh_reading = False
        self.dsh.changed.connect(self._check_dsh_reading)
        self._last_dsh_motion = -1e9
        self.listening = False
        self.flight = None
        self.pose = None
        self.pose_left = 0
        self._specials = {}
        self.pin = Wardrobe(pet)
        self.overlay = Effects(pet)
        self.badge = TimerBadge(pet)
        self.stroke = HeadStroke()
        self.sounds = Sounds(pet.root)
        self._talk_at = time.monotonic() + 15 * 60
        self.error = self.store.warning if self.store else ""
        self.full_hidden = False
        self.closing = False
        self._dirty = False
        self._follow_session = None
        self._deferred = False
        self._startup_notices = []
        self._speed = pet.movement.max_speed
        self._hour = datetime.now().hour
        self._last_follow = self._last_pat = -1e9
        self.shortcuts = Shortcuts(QApplication.instance(), self.open, self.toggle)
        self.save_timer = QTimer(self)
        self.save_timer.setSingleShot(True)
        self.save_timer.timeout.connect(self.flush)
        self.pulse = QTimer(self)
        self.pulse.setInterval(1000)
        self.pulse.timeout.connect(self.tick)
        if self.store:
            self.apply_options()
            self.pulse.start()

    @property
    def quiet(self):
        return (
            self.full_hidden
            or self.data.options["silent"]
            or (self.pet.focus_timer.active and self.pet._quiet_during_focus)
        )

    def start(self):
        self._starting = True
        self.resume_timer()
        self.tick(offline=True)
        self._starting = False
        if self._startup_notices:
            self.notify(" · ".join(dict.fromkeys(self._startup_notices)))
            self._startup_notices.clear()
            return
        if self.error:
            self.notify(self.error, force=True)
        elif not self.data.signed and self.data.options["greeting"] and self.pet.isVisible():
            self.pet._show_bubble("初次见面！右键或点鼠标中键，打开旅行手帐。")
        elif self.data.options["greeting"] and self.pet.isVisible():
            hour = datetime.now().hour
            greeting = "早上好" if hour < 11 else "午安" if hour < 14 else "下午好" if hour < 18 else "晚上好"
            self.pet._show_bubble(f"{greeting}，{self.data.options['nickname']}。今天也一起旅行吧。")

    def open(self, page=0):
        if self.closing:
            return
        if self.panel is None:
            from .panel import TravelPanel

            self.panel = TravelPanel(self)
        self.panel.sync_layer()
        self.panel.navigate(page)
        if self.panel.isMinimized():
            self.panel.showNormal()
        self.panel.show()
        if not self.panel.testAttribute(Qt.WA_DontShowOnScreen):
            self.panel.raise_()
            self.panel.activateWindow()

    def toggle(self):
        if self.full_hidden:
            self.restore_fullscreen()
        elif self.pet.isVisible() and not QSystemTrayIcon.isSystemTrayAvailable():
            self.pet._show_bubble("系统托盘不可用，暂时不能隐藏。", important=True)
        else:
            self.pet._toggle_visible()

    def restore_fullscreen(self):
        if self.full_hidden:
            self.full_hidden = False
            self.pet._set_pause_reason("fullscreen", False)
            self.pet.show()
            self.pet._ensure_on_screen()
            self.pet._refresh_tray_watchdog()

    def mark(self, message=""):
        self._dirty = True
        self.badge.sync(self.data, self.pet.focus_timer)
        if self.store and not self.save_timer.isActive() and not self.store.blocked:
            self.save_timer.start(450)
        self.changed.emit()
        if message:
            self.feedback.emit(message)

    def flush(self):
        self.save_timer.stop()
        if self.store and self._dirty and self.store.blocked:
            return False
        if self.store and self._dirty:
            try:
                self.store.save(self.data)
                self._dirty = False
                if self.error.startswith("保存失败"):
                    self.error = ""
            except (ValueError, OSError):
                logging.warning("Journal write failed")
                self.error = "保存失败，请检查磁盘空间或导出手帐。"
                self.feedback.emit(self.error)
                return False
        return True

    def export_to(self, path):
        if self.store and path.resolve().parent == self.store.path.parent.resolve():
            protected = {
                self.store.path.name,
                self.store.backup.name,
                self.store.rollback.name,
                MEMORY_FILE,
                "agent-v1.json",
                "runtime-preferences-v1.json",
                "window-layout-v1.json",
                VOICE_CHOICE,
                DSH_FLAG,
                DSH_LINK,
                "session.lock",
            }
            name = path.resolve().name.casefold()
            if (
                name in protected
                or name.endswith(".preserved")
                or name.startswith(("before-import-", "elaina.log"))
            ):
                raise ValueError
        atomic_write(path, encode(self.data))

    def import_from(self, path):
        new = read_save(path)
        if self.store is None:
            raise ValueError
        # An imported file must not activate OS integrations or alter local preferences.
        new.options = self.data.options.copy()
        new.water_due = self.data.water_due
        new.timer = self.data.timer.copy()
        self.error = self.store.restore(self.data, new)
        self.data = new
        self._dirty = False
        self.save_timer.stop()
        self.pin.fit(new.pin, self.pet.current_render_pixmap())
        self.tick(offline=True)
        self.changed.emit()
        self.feedback.emit(self.error or "手帐已恢复，保留本机偏好和当前计时。")

    def apply_options(self):
        o, p = self.data.options, self.pet
        self.apply_theme()
        p.setWindowOpacity(o["opacity"] / 100)
        p.movement.max_speed = self._speed * o["speed"] / 100
        if p.walk_session:
            p.movement.target_speed = p.movement.max_speed
        # Startup happens before the first show. Defer hidden pause to the visibility decision.
        p._pause_when_hidden = o["pause_hidden"]
        p._hidden_pause_action.setChecked(p._pause_when_hidden)
        p.settings.setdefault("behavior", {})["show_bubbles"] = o["bubbles"]
        p._set_focus_quiet(o["quiet_focus"])
        if o["hotkeys"] and not self.shortcuts.enable():
            o["hotkeys"] = False
            self.error = "全局快捷键已被占用，未启用。"

    def apply_theme(self):
        self.pet.tray_menu.setStyleSheet(NIGHT_MENU if dark_mode(self.data.options) else MENU_STYLE)
        if self.panel is not None:
            self.panel.apply_theme()

    def option(self, key, value):
        p = self.pet
        if key == "hotkeys":
            if value and not self.shortcuts.enable():
                value = False
                self.feedback.emit("快捷键已被占用，未启用。")
            if not value:
                self.shortcuts.close()
        self.data.options[key] = value
        if key == "opacity":
            p.setWindowOpacity(value / 100)
        elif key == "speed":
            p.movement.max_speed = self._speed * value / 100
            if p.walk_session:
                p.movement.target_speed = p.movement.max_speed
        elif key == "theme":
            self.apply_theme()
        elif key == "bubbles":
            if p._focus_quiet_restore is not None:
                p._focus_quiet_restore = value
            else:
                p.settings.setdefault("behavior", {})["show_bubbles"] = value
            if not value:
                p._hide_bubble(keep_dialogue=True)
        elif key == "pause_hidden":
            p._set_pause_when_hidden(value)
        elif key == "quiet_focus":
            p._set_focus_quiet(value)
        elif key == "reading" and not value and self.pose == "read":
            self.end_pose()
        elif key == "follow" and not value and p.walk_session and self._follow_session is p.walk_session:
            p._stop_walk("FOLLOW_DISABLED")
            self._follow_session = None
        elif key == "water":
            self.data.water_due = int(time.time()) + value * 60 if value else 0
        elif key == "fullscreen" and not value:
            self.restore_fullscreen()
        elif key == "silent" and value:
            self.stop_voice()
            p._hide_bubble()
        elif key in ("chime", "game_sound") and not value:
            self.sounds.stop()
        elif key == "voice":
            if value:
                self.speak(GREETING)
            else:
                self.stop_voice()
        self.mark()

    def speak(self, message, *, preview=False):
        # A new conversation reply, notification or preview takes precedence.
        self._action_voice_active = False
        self._waiting_actions.clear()
        self._read_aloud(message, preview=preview)

    def _read_aloud(self, message, *, preview=False):
        if self.listening or self.quiet or self.closing or self.pet.isolated or not (preview or self.data.options["voice"]):
            return
        if self.japanese.mode != "system":
            self.japanese.say(message)
            return
        try:
            if self.voice is None:
                from PySide6.QtCore import QLocale
                from PySide6.QtTextToSpeech import QTextToSpeech

                self.voice = QTextToSpeech("sapi", self)
                voices = [v for v in self.voice.availableVoices() if v.locale().language() == QLocale.Chinese]
                if not voices:
                    raise RuntimeError
                self.voice.setVoice(voices[0])
                self.voice.stateChanged.connect(self._system_voice_changed)
            self.voice.say(message)
        except (RuntimeError, ImportError):
            self.voice = None
            self.data.options["voice"] = False
            self.mark("未找到系统中文语音，请先安装 Windows 中文语音包。")

    def _voice_busy(self):
        if self.japanese.mode == "system" and self.voice is not None:
            return self.voice.state() not in (self.voice.State.Ready, self.voice.State.Error)
        return bool(self.japanese.status)

    def speak_interaction(self, message, *, automatic=False):
        if self._voice_busy():
            if not (automatic or self.quiet or self.listening or self.closing) and self.data.options["voice"]:
                self._waiting_actions.append((time.monotonic() + 7, message))
            return
        self.speak(message)
        self._action_voice_active = self._voice_busy()

    def _system_voice_changed(self, state):
        if self.voice is not None and state == self.voice.State.Ready:
            self._next_action_voice()

    def _next_action_voice(self):
        self._action_voice_active = False
        p = self.pet
        if (self.closing or self.listening or self.quiet or not self.data.options["voice"]
                or p._paused_at is not None or not p.isVisible() or p._bubble_important):
            self._waiting_actions.clear()
            return
        while self._waiting_actions:
            expires, text = self._waiting_actions.popleft()
            if time.monotonic() <= expires:
                self._read_aloud(text)
                self._action_voice_active = self._voice_busy()
                return

    def stop_panel_voice(self):
        # A public interaction continues on the desktop after the journal closes.
        # Conversation replies, dictation and voice previews remain panel-bound.
        if not self._action_voice_active or self.listening or not self._voice_busy():
            self.stop_voice()

    def stop_voice(self):
        self._action_voice_active = False
        self._waiting_actions.clear()
        self.japanese.stop()
        if self.listening and self.panel and hasattr(self.panel, "chat_pane"):
            self.panel.chat_pane.dictation.stop()
        if self.voice is not None:
            self.voice.stop()
        self.sounds.stop()

    def play(self, name):
        if self.listening or self.pet.isolated or self.quiet:
            return
        if self.data.options["chime" if name == "chime" else "game_sound"]:
            self.sounds.play(name)

    def _check_dsh_reading(self):
        if not self.dsh.ready and self._dsh_reading and not self.closing:
            self.end_pose()

    def dsh_reaction(self, state):
        p = self.pet
        if self._dsh_reading and state not in ("thinking", "working") and not self.closing:
            self.end_pose()
        if (self.quiet or self.listening or self.closing or self.full_hidden or self.flight
                or not p.isVisible() or p._paused_at is not None or p._context_menu_open
                or p._press_active or p._bubble_important or p.focus_timer.active):
            return
        current = p.state_machine.current
        if current not in (PetState.IDLE, PetState.BLINK, PetState.READ):
            return
        now = time.monotonic()
        line = ""
        if state == "thinking" and now - self._last_dsh_motion > 12 and not self.pose:
            if self.show_pose("read"):
                self._dsh_reading = True
                self._last_dsh_motion = now
                line = "让我翻翻书，想一想。"
        elif state == "working" and now - getattr(self, "_last_dsh_magic", -1e9) > 10:
            self.overlay.burst("magic")
            self._last_dsh_magic = now
            line = "我来试试这个办法。"
        elif state in ("approval", "done", "cancelled", "failed"):
            line = {
                "approval": "DSH 在等你确认或回答，去看一眼吧。",
                "done": "DSH 这次的任务完成啦！",
                "cancelled": "这次 DSH 任务已停止。",
                "failed": "DSH 这次没能完成，去看看原因吧。",
            }[state]
            if state in ("done", "failed") and current != PetState.READ:
                p._request_debug_action("happy" if state == "done" else "angry")
            if state == "done":
                self.overlay.burst("star")
            p._show_bubble(line)
        # DSH supplies a state only. Never read a task, approval code or tool result.
        if line and self.data.options["ambient"]:
            self.speak_interaction(line, automatic=True)

    def notify(self, message, force=False):
        if getattr(self, "_starting", False):
            self._startup_notices.append(message)
            return
        if self.quiet:
            if not force:
                self._deferred = True
            return
        self.feedback.emit(message)
        if self.pet.isVisible():
            self.pet._show_bubble(message, important=True)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.pet.tray.showMessage("伊蕾娜 · 旅行手帐", message, QSystemTrayIcon.Information, 6000)
        self.play("chime")
        if not force:
            self.speak(message)

    def react(self, message, kind="heart", animate=True, *, category=None):
        p = self.pet
        line = p._show_random_dialogue(category, fallback=message, speak=False) if category else None
        self.mark(line or message)
        if kind in ("magic", "star"):
            self.play("magic")
        if p._paused_at is not None or not p.isVisible():
            return
        if animate and not self.flight and p.state_machine.current in (PetState.IDLE, PetState.BLINK):
            p._request_debug_action("happy")
        self.overlay.burst(kind)
        if not category:
            p._show_bubble(message)
        if not p._bubble_important and (not category or line):
            self.speak_interaction(line or message)

    def pat(self, point=None):
        if time.monotonic() - self._last_pat < 0.65:
            return
        self._last_pat = time.monotonic()
        self.data.touch(time.time())
        if point is not None:
            self.overlay.burst(
                "heart", (point.x() / max(1, self.pet.width()), point.y() / max(1, self.pet.height()))
            )
            self.mark()
        else:
            self.react("帽子会歪的……好吧，再摸一下。", category="pat")

    def wear(self, name):
        previous = self.data.pin
        result = self.data.wear(name)
        self.pin.fit(self.data.pin, self.pet.current_render_pixmap())
        self.mark(result)
        if self.data.pin != previous:
            self.pet._show_random_dialogue("pin_" + name)

    def feed(self, key):
        available = self.data.bag[key]
        text = self.data.feed(key)
        if available:
            shown = self.show_pose(key)
            self.react(text, animate=not shown, category=key)
        else:
            self.feedback.emit(text)
            self.pet._show_bubble(text)

    def special_frame(self, name):
        if name not in self._specials:
            if name in ("left", "right"):
                pm = self.pet.assets.pixmap_path("special/fly.png")
                if name == "left":
                    pm = pm.transformed(QTransform().scale(-1, 1))
            elif name == "read":
                pm = self.pet.assets.pixmap_path("special/read.png")
            else:
                atlas = QPixmap(artwork_path(self.pet.assets.elaina_root / "special/snacks.png"))
                i = ("bread", "tea", "cake").index(name)
                width = atlas.width() // 3
                pm = atlas.copy(i * width, 0, width, atlas.height())
            self._specials[name] = self.pet.assets.fit_to_canvas(pm)
        return self._specials[name]

    def show_pose(self, name):
        p = self.pet
        if p._paused_at is not None or self.flight or p._press_active or not p.isVisible():
            return False
        if p.state_machine.current not in (
            PetState.IDLE,
            PetState.BLINK,
            PetState.WALK_LEFT,
            PetState.WALK_RIGHT,
            PetState.READ,
            PetState.EAT,
        ):
            return False
        pm = self.special_frame(name)
        if pm.isNull():
            return False
        p._interrupt_walk()
        p._cancel_blink_timer()
        p.player.stop()
        p.state_machine.request_transition(
            PetState.READ if name == "read" else PetState.EAT, name, force=True
        )
        self._dsh_reading = False
        self.pose = name
        self.pose_left = 2.6
        p._set_scaled_pixmap(pm)
        return True

    def end_pose(self):
        if self.pose:
            self._dsh_reading = False
            self.pose = None
            self.pet.state_machine.request_transition(PetState.IDLE, "pose complete", force=True)
            self.pet.player.play("idle")
            self.pet._last_activity = time.monotonic()
            self.pet._schedule_blink()

    def magic(self):
        self.react("好啦，把这一小片星空送给你。", "magic", category="magic")

    def fly(self, *, trip=None):
        p = self.pet
        # A booked trip is independent of the optional take-off animation.
        if trip is not None:
            p._show_random_dialogue(f"trip_{trip}")
        if p._paused_at is not None or p._press_active or self.flight:
            return
        self.end_pose()
        if p.state_machine.current not in (
            PetState.IDLE,
            PetState.BLINK,
            PetState.WALK_LEFT,
            PetState.WALK_RIGHT,
        ):
            if trip is None:
                self.feedback.emit("等我站好再起飞吧。")
                p._show_bubble("等我站好再起飞吧。")
            return
        p._interrupt_walk()
        p._cancel_blink_timer()
        area = p.screen().availableGeometry()
        left, right = area.left() + 8, max(area.left() + 8, area.right() - p.width() - 8)
        sign = 1 if p.x() < (left + right) / 2 else -1
        dest = min(right, max(left, p.x() + sign * min(520, area.width() * 0.42)))
        p.state_machine.request_transition(PetState.FLY, "magic flight", force=True)
        p.player.stop()
        p._set_scaled_pixmap(p.assets.pixmap("happy", 2))
        self._fly_frame = "launch"
        p.clock.setInterval(16)
        self.flight = (p.pos(), dest, min(210, max(0, p.y() - area.top())), 0.0)
        self.overlay.burst("magic")
        if trip is None:
            p._show_random_dialogue("fly")

    def end_flight(self):
        if self.flight:
            origin = self.flight[0]
            self.flight = None
            self.pet.move(self.pet.x(), origin.y())
            self.pet.state_machine.request_transition(PetState.IDLE, "flight complete", force=True)
            self.pet.player.play("idle")
            self.pet._last_activity = time.monotonic()
            self.pet._schedule_blink()
            self.pet._ensure_on_screen()

    def frame(self, elapsed):
        p = self.pet
        self.overlay.tick(elapsed, self.data.options, self.data.aura, bool(self.flight), self.pose)
        if self.pose:
            if self.pose != "read":
                self.pose_left -= elapsed
                if self.pose_left <= 0:
                    self.end_pose()
            return True
        if not self.flight:
            return False
        origin, goal, height, t = self.flight
        if p._context_menu_open:
            return True
        t = min(1.0, t + elapsed / 2.15)
        self.flight = (origin, goal, height, t)
        x = origin.x() + (goal - origin.x()) * (3 * t * t - 2 * t**3)
        y = origin.y() - height * math.sin(t * math.pi) ** 1.35
        frame = "launch" if t < 0.075 else "land" if t >= 0.93 else "right" if goal > origin.x() else "left"
        if self._fly_frame != frame:
            pm = p.assets.pixmap("happy", 5) if frame == "land" else self.special_frame(frame)
            p._set_scaled_pixmap(pm)
            self._fly_frame = frame
        p.move(round(x), round(y))
        if t >= 1.0:
            self.end_flight()
            if p._bubble_category == "fly" and p._dialogue_active():
                p._show_random_dialogue("fly_land")
        return True

    def begin_timer(self, seconds, label):
        self.data.timer = dict(
            label=label, seconds=int(seconds), due=math.ceil(time.time() + seconds), paused=0
        )
        self.mark()

    def resume_timer(self):
        t = self.data.timer
        if not t:
            return
        if t["paused"]:
            self.pet._focus_status_action.setText("已暂停  " + countdown(t["paused"]))
            self.badge.sync(self.data, self.pet.focus_timer)
            return
        left = max(0, min(t["seconds"], t["due"] - time.time()))
        if left <= 0:
            self.finish_timer(t["label"])
            return
        self.pet._start_focus_timer(left, t["label"], restoring=True)
        self.badge.sync(self.data, self.pet.focus_timer)

    def pause_timer(self):
        t = self.data.timer
        if not t:
            return
        if t["paused"]:
            t.update(due=int(time.time()) + t["paused"], paused=0)
            self.resume_timer()
        else:
            left = self.pet.focus_timer.remaining_seconds()
            if left <= 0:
                self.pet._update_focus_timer()
                return
            t.update(paused=left, due=0)
            self.pet._cancel_focus_timer(pausing=True)
            self.pet._focus_status_action.setText("已暂停  " + countdown(left))
        self.mark()

    def finish_timer(self, label):
        t = self.data.timer
        if label == "专注" and t:
            self.data.finish_focus(t["seconds"], min(time.time(), t["due"]))
        self.data.timer = {}
        self.mark()
        message = "专注结束，起来活动一下吧。" if label == "专注" else "休息结束，可以继续专注了。"
        if self._deferred and not self.quiet:
            self._deferred = False
            message += " · " + DEFERRED_NOTICE
        self.notify(message)

    def stroke_hat(self, point):
        p = self.pet
        if (
            not self.data.options["petting"]
            or p._paused_at is not None
            or p._press_active
            or p._context_menu_open
            or p.state_machine.current not in (PetState.IDLE, PetState.BLINK)
        ):
            self.stroke.reset()
            return
        now = time.monotonic()
        if self.stroke.move(point.x() / max(1, p.width()), point.y() / max(1, p.height()), now):
            p._last_activity = now
            self.pat(point)
            p._request_debug_action("happy")
            p._show_random_dialogue("stroke")

    def ambient_line(self):
        p, j = self.pet, self.data
        now = time.monotonic()
        if (
            now < self._talk_at
            or self.quiet
            or not j.options["ambient"]
            or not j.options["bubbles"]
            or not p.behavior.auto_behavior_enabled
            or p._paused_at is not None
            or p._context_menu_open
            or p._press_active
            or p.focus_timer.active
            or not p.isVisible()
            or p.state_machine.current != PetState.IDLE
            or p._bubble_timer.isActive()
            or now - p._last_activity < 6
        ):
            return
        category = (
            "hungry"
            if j.food <= 35
            else "tired"
            if j.energy <= 30
            else "companion"
            if j.level >= 3 and p.behavior.rng.random() < 0.5
            else "journey"
        )
        p._show_random_dialogue(category, automatic=True)
        self._talk_at = now + p.behavior.rng.uniform(25 * 60, 45 * 60)

    def tick(self, offline=False):
        p, j = self.pet, self.data
        now = time.time()
        o = j.options
        if o["fullscreen"]:
            hide = QSystemTrayIcon.isSystemTrayAvailable() and fullscreen(p)
            if hide and p.isVisible() and not p._press_active and not p._context_menu_open:
                self.full_hidden = True
                p._set_pause_reason("fullscreen", True)
                self.stop_voice()
                p.hide()
                p._refresh_tray_watchdog()
            elif not hide:
                self.restore_fullscreen()
        due = any(e["due"] and e["due"] <= now for e in j.errands)
        before = (j.last, j.day, j.water_due)
        notices = j.advance(now, sleeping=p.state_machine.current == PetState.SLEEP, offline=offline)
        if due or notices or before != (j.last, j.day, j.water_due):
            self.mark()
        # Coalesce one tick so a chime cannot displace a due task or read it twice.
        local = datetime.now()
        hour = local.hour
        if hour != self._hour and o["theme"] == "auto":
            self.apply_theme()
        if not self.quiet and self._deferred:
            self._deferred = False
            notices.append(DEFERRED_NOTICE)
        if hour != self._hour and o["hourly"] and local.minute == 0 and not p._bubble_important:
            notices.append(f"现在是 {hour} 点整。")
        if notices:
            self.notify(" · ".join(list(dict.fromkeys(notices))[:2]))
        self._hour = hour
        self.badge.sync(j, p.focus_timer)
        if not offline and not notices:
            self.ambient_line()
        if (
            p.focus_timer.active
            and p.focus_timer.label == "专注"
            and o["reading"]
            and not self.pose
            and p.state_machine.current == PetState.IDLE
            and time.monotonic() - p._last_activity > 4
        ):
            self.show_pose("read")
        if (
            o["follow"]
            and p.behavior.auto_behavior_enabled
            and p.behavior.auto_walk_enabled
            and p.isVisible()
            and p._paused_at is None
            and not p._context_menu_open
            and not self.flight
            and not p._press_active
            and p.state_machine.current == PetState.IDLE
            and time.monotonic() - self._last_follow > 3
        ):
            pos = QCursor.pos()
            dx = pos.x() - p.geometry().center().x()
            if abs(dx) > p.width() * 0.6 and p.screen().availableGeometry().contains(pos):
                self._last_follow = time.monotonic()
                if p._request_walk(WalkDirection.RIGHT if dx > 0 else WalkDirection.LEFT, automatic=True):
                    self._follow_session = p.walk_session
                    p._walk_target_distance = min(p._walk_target_distance or 0, abs(dx) - p.width() * 0.42)
        p.set_tray_status(
            f"伊蕾娜  Lv.{j.level}   ·   {j.coins} 星币"
            + ("   ·   " + countdown(p.focus_timer.remaining_seconds()) if p.focus_timer.active else "")
        )
        if self.panel and self.panel.isVisible():
            self.panel.live()

    def shutdown(self):
        if self.closing:
            return
        self.closing = True
        self.pulse.stop()
        self.dsh.close()
        self.japanese.stop(unload=True)
        self.shortcuts.close()
        self.stop_voice()
        if self.panel:
            self.panel.close()
            self.panel.deleteLater()
        self.flush()
