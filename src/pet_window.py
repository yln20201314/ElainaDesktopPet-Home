from __future__ import annotations

import logging
import time
from collections import OrderedDict
from functools import partial
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QContextMenuEvent, QCursor, QIcon, QPixmap
from PySide6.QtWidgets import QApplication, QLabel, QMenu, QMessageBox, QSystemTrayIcon, QWidget

from .animation import AnimationPlayer
from .artwork import artwork_exists
from .asset_manager import AssetManager
from .behavior_engine import BehaviorEngine
from .companion import Companion
from .configuration import load_json
from .emotion_system import EmotionSystem
from .focus_timer import FocusTimer
from .interaction import DialogueDeck, HeadStroke, SpeechBubble
from .movement import MovementController
from .runtime_preferences import RuntimePreferences, RuntimePreferencesStore
from .screen_layout import anchored_resize_position, dock_position, floor_position, visible_position
from .startup_manager import StartupManager
from .state_machine import PetState, StateMachine
from .style import MENU_STYLE, NIGHT_MENU, dark_mode, icon
from .version import AUTHOR_HANDLE
from .walk_system import WalkAssetMap, WalkDirection, WalkDirector, WalkPhase, turn_name_for
from .window_memory import WindowMemory, WindowMemoryStore


class PetWindow(QWidget):
    closed = Signal()

    def __init__(
        self,
        root: Path,
        config: dict,
        clips: dict,
        behavior_config: dict,
        *,
        window_memory_path: Path | None = None,
        runtime_preferences_path: Path | None = None,
        journal_path: Path | None = None,
        isolated=False,
    ):

        window_config = config.get("window", {})
        runtime_store = (
            RuntimePreferencesStore(runtime_preferences_path) if runtime_preferences_path is not None else None
        )
        initial_preferences = runtime_store.load() if runtime_store is not None else RuntimePreferences()
        if initial_preferences.enabled:
            for key, value in (
                ("always_on_top", initial_preferences.always_on_top),
                ("click_through", initial_preferences.click_through),
            ):
                if value is not None:
                    window_config[key] = value
            runtime_behavior = config.setdefault("behavior", {})
            if initial_preferences.auto_behavior is not None:
                runtime_behavior["enabled"] = initial_preferences.auto_behavior
            if initial_preferences.auto_walk is not None:
                runtime_behavior["auto_walk"] = initial_preferences.auto_walk
                behavior_config.setdefault("walk", {})["enabled"] = initial_preferences.auto_walk
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
        if window_config.get("always_on_top", True):
            flags |= Qt.WindowType.WindowStaysOnTopHint
        if window_config.get("click_through", False):
            if QSystemTrayIcon.isSystemTrayAvailable():
                flags |= Qt.WindowType.WindowTransparentForInput
            else:
                logging.warning("Click-through disabled because the system tray is unavailable")

        super().__init__(None, flags)

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)

        self.setMouseTracking(True)

        self.root = root
        self.dialogue_config = load_json(root / "config" / "dialogue.json", {})
        self._dialogue = DialogueDeck(self.dialogue_config)

        self.settings = config
        self._runtime_preferences_store = runtime_store
        self._remember_runtime_preferences = initial_preferences.enabled
        self._default_scale = float(window_config.get("scale", 0.42))
        self.isolated = isolated
        self.startup_manager = StartupManager("ElainaDesktopPetSource", root / "main.py")
        if isolated:
            self.startup_manager.available = False
        try:
            self._start_on_login = self.startup_manager.is_enabled()
        except OSError:
            logging.exception("Could not read login startup setting")
            self._start_on_login = False
        self._window_memory_store = (
            WindowMemoryStore(window_memory_path) if window_memory_path is not None else None
        )
        self._initial_window_memory = (
            self._window_memory_store.load() if self._window_memory_store else WindowMemory()
        )
        self._remember_window = self._initial_window_memory.enabled
        self._restoring_window = True
        if self._remember_window and self._initial_window_memory.scale is not None:
            self.settings.setdefault("window", {})["scale"] = self._initial_window_memory.scale
        self._wheel_delta = 0

        self.assets = AssetManager(root / "assets", pixmap_cache_bytes=36 * 1024 * 1024)
        self.assets.prepare_display(
            round(1254 * float(window_config.get("scale", 0.24))) * self.devicePixelRatioF()
        )

        self.state_machine = StateMachine()

        emotion_cfg = behavior_config.get("emotion", {})

        self.emotion = EmotionSystem(
            anger_decay_per_second=float(emotion_cfg.get("anger_decay_per_second", 7)),
            anger_trigger=float(emotion_cfg.get("anger_trigger", 32)),
            anger_recover=float(emotion_cfg.get("anger_recover", 12)),
        )

        self.behavior = BehaviorEngine(
            self.emotion,
            cooldowns=behavior_config.get("cooldowns"),
            happy_timing=behavior_config.get("happy"),
            angry_timing=behavior_config.get("angry"),
        )

        self.player = AnimationPlayer(clips)

        # Decode and prepare the most commonly used frames after the first
        # window paint. Spreading this over short timer ticks prevents the
        # first blink or sit action from paying the full PNG decode cost.
        warmup_frames = []
        warmup_seen = set()
        for clip_name, clip in clips.items():
            if clip_name not in {"idle", "blink", "sit_enter", "sit"} and not clip_name.startswith("sit_cycle_"):
                continue
            for frame in clip.sequence:
                key = (clip.source, frame)
                if key not in warmup_seen:
                    warmup_seen.add(key)
                    warmup_frames.append(key)
        self._asset_warmup_frames = warmup_frames
        self._asset_warmup_index = 0
        self._asset_warmup_timer = QTimer(self)
        self._asset_warmup_timer.setInterval(42)
        self._asset_warmup_timer.timeout.connect(self._warm_next_asset_frame)

        self.player.on_frame = self._show_frame
        self.player.on_pixmap = self._show_external_pixmap

        self.player.on_finished = self._animation_finished

        self.movement = MovementController(
            **{k: v for k, v in behavior_config.get("movement", {}).items() if k in {"max_speed", "edge_margin"}}
        )
        self.walk_config = behavior_config.get("walk", {})
        settings_behavior = config.get("behavior", {})
        self.behavior.auto_behavior_enabled = bool(settings_behavior.get("enabled", True))
        self.behavior.auto_walk_enabled = bool(self.walk_config.get("enabled", False)) and bool(
            settings_behavior.get("auto_walk", False)
        )
        try:
            self.walk_assets = WalkAssetMap.load(root / "config" / "walk.json")
        except (FileNotFoundError, OSError, ValueError):
            logging.warning(
                "WALK assets/config unavailable; keeping WALK debug code disabled for this run", exc_info=True
            )
            self.walk_assets = WalkAssetMap({})
        self.walk_assets.resolve_missing_frames(self.assets.elaina_root)
        # Keep idle/blink/sit resident. Loading every walk and turn here evicts
        # those frames before their first use.
        if self.behavior.auto_walk_enabled and not any(
            self.walk_assets.walk_pool(direction) for direction in WalkDirection
        ):
            logging.warning("Saved auto-walk preference ignored because no walk frames are available")
            self.behavior.auto_walk_enabled = False
            self.walk_config["enabled"] = False
            config.setdefault("behavior", {})["auto_walk"] = False
        self.walk_director = WalkDirector(self.walk_assets, rng=self.behavior.rng)
        self.walk_session = None
        self._walk_target_distance = None
        self._auto_walk_session = False
        self.walk_phase_elapsed_ms = 0
        self.walk_frame_index = 0
        self.walk_frame_started_ms = 0
        self.walk_session_frames = 0
        self.walk_cooldown_until = 0.0
        self.walk_last_stop_reason = None
        self.walk_facing = WalkDirection.RIGHT
        self._walk_after_turn = None
        self.turn_frames = []
        self.turn_index = 0
        self.turn_elapsed_ms = 0
        self.turn_name = None
        self.turn_target_direction = None
        self._render_pixmap = QPixmap()
        self._render_owner = "none"
        self._render_source_path = None
        self._render_cache_key = None
        self._scaled_pixmap_cache = OrderedDict()
        self._scaled_pixmap_cache_bytes = 0
        self._scaled_pixmap_cache_limit_bytes = 24 * 1024 * 1024
        self._walk_debug_timer = QTimer(self)
        self._walk_debug_timer.setInterval(500)
        self._walk_debug_timer.timeout.connect(self._walk_debug_frame_tick)
        self._walk_debug_active = False
        self._walk_debug_frames = []
        self._walk_debug_index = 0
        self._walk_debug_original_pos = QPoint()

        self.label = QLabel(self)

        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self._drag_offset = QPoint()

        self._dragging = False

        self._last_tap_ms = 0

        self._tap_count = 0
        self._press_global_pos = QPoint()
        self._press_moved = False
        self._press_in_sit = False
        self._press_in_sleep = False
        self._press_in_physics = False
        self._press_in_grab = False
        self._grab_triggered = False
        self._press_started_at = 0.0
        self._press_dragged = False
        self._press_active = False
        self._right_pressed = False
        self._suppress_drag_menu = False
        self._ignore_left_release = False
        self.grab_hold_threshold_ms = int(behavior_config.get("grab", {}).get("hold_threshold_ms", 300))
        self._long_press_timer = QTimer(self)
        self._long_press_timer.setSingleShot(True)
        self._long_press_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._long_press_timer.setInterval(self.grab_hold_threshold_ms)
        self._long_press_timer.timeout.connect(self._begin_grab)
        self._sit_prepare_timer = QTimer(self)
        self._sit_prepare_timer.setSingleShot(True)
        self._sit_prepare_timer.timeout.connect(self._finish_sit_prepare)
        self._physics_timer = QTimer(self)
        self._physics_timer.setInterval(16)
        self._physics_timer.timeout.connect(self._tick_physics)
        self._blink_timer = QTimer(self)
        self._blink_timer.setSingleShot(True)
        self._blink_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._blink_timer.timeout.connect(self._on_blink_timer)
        blink_cfg = behavior_config.get("blink", {})
        self._blink_interval_min_s = float(blink_cfg.get("interval_min_s", 4.0))
        self._blink_interval_max_s = float(blink_cfg.get("interval_max_s", 8.0))
        self._blink_next_interval_s = None
        self._grab_anchor_offset = QPoint()
        self._grab_ground_y = 0
        self._fall_velocity = 0.0
        self._fall_y = 0.0
        self._fall_last_tick = 0.0
        self._drag_threshold = 12
        self._sit_exit_requested = False
        self._sit_last_direction = None

        self._last_tick = time.monotonic()

        self._last_activity = time.monotonic()
        self._auto_walk_activity_marker = self._last_activity
        self._auto_walk_due_at = None

        self._idle_wait = 6.0

        self._stable_resume_at = 0.0

        self._bubble = None
        self._bubble_category = None
        self._bubble_important = False
        self._bubble_since = -1e9
        self._bubble_timer = QTimer(self)
        self._bubble_timer.setSingleShot(True)
        self._bubble_timer.timeout.connect(self._hide_bubble)
        rest_cfg = behavior_config.get("rest", {})
        self._auto_rest = None
        self._auto_rest_until = None
        self._auto_rest_durations = {
            "sit": (float(rest_cfg.get("sit_min_s", 20)), float(rest_cfg.get("sit_max_s", 40))),
            "sleep": (float(rest_cfg.get("sleep_min_s", 45)), float(rest_cfg.get("sleep_max_s", 90))),
        }
        self._debug_mode = False
        self._idle_render_mode = str(config.get("debug", {}).get("idle_render_mode", "B")).upper()
        self._idle_render_origin = QPoint(0, 0)
        self._idle_render_scale = float(config.get("window", {}).get("scale", 0.42))
        self._pending_steps = []
        self._context_menu_open = False
        self._paused_at = None
        self._paused_timers = []
        self._pause_reasons = set()
        self._pause_when_hidden = False
        self.focus_timer = FocusTimer()
        self._focus_ui_timer = QTimer(self)
        self._focus_ui_timer.setInterval(1000)
        self._focus_ui_timer.timeout.connect(self._update_focus_timer)
        self._focus_status_action = None
        self._quiet_during_focus = False
        self._focus_quiet_restore = None
        self._journal_path = journal_path

        self._last_valid_pixmap = self.assets.initial_pixmap()

        self._screen_check_timer = QTimer(self)
        self._screen_check_timer.setSingleShot(True)
        self._screen_check_timer.timeout.connect(self._ensure_on_screen)
        app = QApplication.instance()
        if app:
            app.screenRemoved.connect(self._queue_screen_check)
            app.screenAdded.connect(self._watch_screen)
            for screen in app.screens():
                self._watch_screen(screen)

        self._tray_watchdog = QTimer(self)
        self._tray_watchdog.setInterval(3000)
        self._tray_watchdog.timeout.connect(self._check_tray_availability)
        self._window_memory_timer = QTimer(self)
        self._window_memory_timer.setSingleShot(True)
        self._window_memory_timer.setInterval(750)
        self._window_memory_timer.timeout.connect(self._save_window_memory)

        self._setup_tray()
        if self.windowFlags() & Qt.WindowType.WindowTransparentForInput:
            self._tray_watchdog.start()

        self._apply_initial_image()
        self._restoring_window = False

        self._start_clock()
        self.companion = Companion(self, journal_path)
        self.tray.activated.connect(self._tray_activated)
        # Qt does not identify which Windows notification was clicked.
        self.tray.messageClicked.connect(lambda: self.companion.open(7 if self.companion.error else 0))

    def _apply_initial_image(self):

        # The requested initial file is presented before any animation decision.

        pixmap = self.assets.initial_pixmap()

        self._last_valid_pixmap = pixmap

        self._set_scaled_pixmap(pixmap)

        self._place_initial()
        if (
            self._remember_window
            and self._initial_window_memory.x is not None
            and self._initial_window_memory.y is not None
        ):
            self.move(self._initial_window_memory.x, self._initial_window_memory.y)
            self._ensure_on_screen()

        self.state_machine.request_transition(PetState.IDLE, "startup", force=True)

        # Show the requested initial image first; start the normalized idle frame
        # on the next event-loop turn so the first window paint is not delayed.
        QTimer.singleShot(0, self._start_initial_idle)

    def _start_initial_idle(self):
        if self._paused_at is not None:
            return
        if not self.isVisible() and self._render_pixmap.isNull():
            return
        if self.state_machine.current == PetState.IDLE and self.player.current is None:
            self.player.play("idle")
            self._schedule_blink()
            if self._asset_warmup_frames:
                self._asset_warmup_timer.start()

    def _warm_next_asset_frame(self):
        if self._asset_warmup_index >= len(self._asset_warmup_frames):
            self._asset_warmup_timer.stop()
            return
        source, frame = self._asset_warmup_frames[self._asset_warmup_index]
        self._asset_warmup_index += 1
        if source == "__path__":
            pixmap = self.assets.pixmap_path(frame)
        else:
            pixmap = self.assets.pixmap(source, frame)
        if source == "sit" and not pixmap.isNull():
            path = str(self.assets.frame_path(source, frame))
            anchor = str(self.assets.frame_path("sit", 5))
            self.assets.normalize_to_canvas(pixmap, cache_key=path, anchor_path=anchor)
        if self._asset_warmup_index >= len(self._asset_warmup_frames):
            self._asset_warmup_timer.stop()

    def _cancel_blink_timer(self):
        self._blink_timer.stop()

    def _schedule_blink(self):
        if (
            self._paused_at is not None
            or self.state_machine.current != PetState.IDLE
            or (hasattr(self, "companion") and self.companion.flight)
        ):
            return
        self._blink_timer.stop()
        lo = min(self._blink_interval_min_s, self._blink_interval_max_s)
        hi = max(self._blink_interval_min_s, self._blink_interval_max_s)
        self._blink_next_interval_s = self.behavior.rng.uniform(lo, hi)
        self._blink_timer.start(max(1, round(self._blink_next_interval_s * 1000)))

    def _on_blink_timer(self):
        if self._paused_at is not None:
            return
        if self.state_machine.current != PetState.IDLE or self.player.current is None:
            self._schedule_blink()
            return
        self.clock.setInterval(30)
        self._start_clip("blink", PetState.BLINK)

    def _start_clock(self):

        self.clock = QTimer(self)

        self.clock.setInterval(33)

        self.clock.timeout.connect(self._tick)

        self.clock.start()

        self.behavior_timer = QTimer(self)

        self.behavior_timer.setInterval(850)

        self.behavior_timer.timeout.connect(self._consider_behavior)

        self.behavior_timer.start()

    def _tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.companion.open()
        elif reason == QSystemTrayIcon.ActivationReason.MiddleClick:
            self.companion.toggle()

    def _journal_actions(self, menu):
        dark = hasattr(self, "companion") and dark_mode(self.companion.data.options)
        menu.setStyleSheet(NIGHT_MENU if dark else MENU_STYLE)
        for text, glyph, page in (
            ("旅行手帐", "book", 0),
            ("和伊蕾娜聊天", "chat", 5),
            ("专注与提醒", "clock", 4),
            ("个性设置", "settings", 7),
        ):
            action = menu.addAction(icon(glyph), text)
            action.triggered.connect(lambda checked=False, i=page: self.companion.open(i))
        menu.addSeparator()

    def set_tray_status(self, status):
        self.tray.setToolTip(f"{status}\n非官方同人桌宠 · 开发者 @{AUTHOR_HANDLE}")

    def _open_author(self):
        companion = self.companion
        if companion.closing:
            return
        companion.open(companion.panel.current if companion.panel is not None else 0)
        companion.panel.open_author()

    def _setup_tray(self):
        self.tray = QSystemTrayIcon(self)
        tray_icon = QIcon(str(self.root / "assets/icons/elaina-shortcut.ico"))
        self.tray.setIcon(tray_icon if not tray_icon.isNull() else QIcon(self.assets.initial_pixmap()))
        self.set_tray_status("伊蕾娜 · 旅行手帐")
        self.tray_menu = QMenu(self)
        self._journal_actions(self.tray_menu)
        self.tray_menu.addAction("显示/隐藏", lambda: self.companion.toggle())
        self.tray_menu.addAction("找回桌宠", self._recover_position)
        self._tray_interactions = self.tray_menu.addMenu("互动动作")
        self._add_interaction_actions(self._tray_interactions, self._on_tray_pet_action)
        self._add_focus_timer_menu(self.tray_menu, show_status=True)
        self._add_size_menu(self.tray_menu)
        options = self.tray_menu.addMenu("桌面选项")
        (
            self._top_action,
            self._auto_behavior_action,
            self._auto_walk_action,
            self._click_through_action,
            self._remember_action,
            self._remember_preferences_action,
            self._start_on_login_action,
            self._hidden_pause_action,
        ) = self._add_runtime_options(options)
        options.addSeparator()
        credit = options.addAction(icon("feather"), f"@{AUTHOR_HANDLE} · 权利说明")
        credit.triggered.connect(self._open_author)
        self._pause_action = self.tray_menu.addAction("暂停动作", self._toggle_pause)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction("退出", self._quit)
        self.tray.setContextMenu(self.tray_menu)
        self.context_menu = None
        if not self.isolated:
            self.tray.show()

    def _quit(self):
        if self.close():
            QApplication.quit()

    def _toggle_pause(self, checked=False):
        self._set_pause_reason("manual", "manual" not in self._pause_reasons)

    def _set_pause_reason(self, reason: str, enabled: bool):
        was_paused = bool(self._pause_reasons)
        if enabled:
            self._pause_reasons.add(reason)
        else:
            self._pause_reasons.discard(reason)
        is_paused = bool(self._pause_reasons)
        if is_paused and not was_paused:
            self._pause_runtime()
        elif was_paused and not is_paused:
            self._resume_runtime()
        self._pause_action.setText("继续动作" if "manual" in self._pause_reasons else "暂停动作")
        self._tray_interactions.setEnabled("manual" not in self._pause_reasons)

    def _set_pause_when_hidden(self, enabled: bool):
        self._pause_when_hidden = bool(enabled)
        if hasattr(self, "companion") and self.companion.data.options["pause_hidden"] != bool(enabled):
            self.companion.data.options["pause_hidden"] = bool(enabled)
            self.companion.mark()
        self._hidden_pause_action.setChecked(self._pause_when_hidden)
        if self.context_menu is not None:
            for action in self.context_menu.actions():
                if action.text() == "隐藏时暂停":
                    action.setChecked(self._pause_when_hidden)
        self._set_pause_reason("hidden", self._pause_when_hidden and not self.isVisible())

    def _pause_runtime(self):
        if self._paused_at is not None:
            return
        self._finish_right_drag()
        if self.state_machine.current in {PetState.GRAB_ENTER, PetState.GRAB_HOLD}:
            screen = (
                QApplication.screenAt(self.frameGeometry().center())
                or self.screen()
                or QApplication.primaryScreen()
            )
            if screen:
                self._grab_ground_y = floor_position(screen.availableGeometry(), self.height())
            self._start_drop()
        elif self._dragging:
            self._dragging = False
            self._pending_steps.clear()
            self._auto_rest = None
            self._auto_rest_until = None
            self.state_machine.request_transition(PetState.IDLE, "pause during drag", force=True)
            self.player.play("idle")
            self._schedule_blink()
            self._last_activity = time.monotonic()
        self._paused_at = time.monotonic()
        self._long_press_timer.stop()
        self._ignore_left_release = True
        self._press_in_grab = False
        self._press_in_sleep = False
        self._press_in_sit = False
        self._press_in_physics = False
        self._press_active = False
        self._press_started_at = 0.0
        self._tap_count = 0
        self._last_tap_ms = 0
        self._paused_timers = []
        for timer in (
            self.clock,
            self.behavior_timer,
            self._blink_timer,
            self._physics_timer,
            self._walk_debug_timer,
            self._sit_prepare_timer,
        ):
            if timer.isActive():
                self._paused_timers.append(
                    (timer, max(1, timer.remainingTime()) if timer.isSingleShot() else None)
                )
                timer.stop()
        self._hide_bubble()
        self._tray_interactions.setEnabled(False)
        self._pause_action.setText("继续动作")

    def _resume_runtime(self):
        if self._paused_at is None:
            return
        now = time.monotonic()
        pause_duration = max(0.0, now - self._paused_at)
        self._last_activity += pause_duration
        if self._stable_resume_at > self._paused_at:
            self._stable_resume_at += pause_duration
        if self.walk_cooldown_until > self._paused_at:
            self.walk_cooldown_until += pause_duration
        if self._auto_rest_until is not None:
            self._auto_rest_until += pause_duration
        for name in ("happy_started_at", "happy_end_time", "anger_started_at", "anger_end_time"):
            value = getattr(self.behavior, name)
            if value is not None:
                setattr(self.behavior, name, value + pause_duration)
        if self.behavior.walk_last_time > -1e8:
            self.behavior.walk_last_time += pause_duration
        self._last_tick = now
        self._fall_last_tick = now
        self._paused_at = None
        if self._auto_walk_session and (
            not self.behavior.auto_walk_enabled or not self.behavior.auto_behavior_enabled
        ):
            self._stop_walk("AUTO_DISABLED")
        if (
            self._walk_after_turn is not None
            and self._walk_after_turn[3]
            and (not self.behavior.auto_walk_enabled or not self.behavior.auto_behavior_enabled)
        ):
            self._interrupt_walk()
        if self.state_machine.current == PetState.IDLE and self.player.current is None:
            self._start_initial_idle()
        for timer, remaining in self._paused_timers:
            if remaining is None:
                timer.start()
            else:
                timer.start(remaining)
        self._paused_timers.clear()
        if self.state_machine.current == PetState.IDLE and not self._blink_timer.isActive():
            self._schedule_blink()
        self._tray_interactions.setEnabled(True)
        self._pause_action.setText("暂停动作")

    def set_debug_mode(self, enabled: bool):
        self._debug_mode = enabled

    def _debug_print(self, message: str):
        if self._debug_mode:
            print(message, flush=True)

    def _on_pet_action(self, action_name: str, checked: bool = False, *, chat_reply=False):
        """Return False for a rejected request, otherwise an optional dialogue line."""
        if self._paused_at is not None:
            return False
        self._debug_print(f"PET ACTION: {action_name.upper()}")
        self.companion.end_flight()
        self.companion.end_pose()
        if action_name in ("magic", "fly", "bread", "pat"):
            {
                "magic": self.companion.magic,
                "fly": self.companion.fly,
                "bread": lambda: self.companion.feed("bread"),
                "pat": self.companion.pat,
            }[action_name]()
            return
        if action_name == "happy":
            # Keep the action routed through the existing BehaviorEngine/state path.
            was_active = self.state_machine.current in {PetState.HAPPY_ENTER, PetState.HAPPY}
            if self._request_debug_action("happy"):
                self._show_random_dialogue("happy")
            else:
                return False
            if was_active:
                self._debug_print("HAPPY EXTENDED")
                if self.behavior.happy_end_time is not None:
                    self._debug_print(f"new happy_end_time = {self.behavior.happy_end_time:.3f}")
        elif action_name == "angry":
            was_active = self.state_machine.current in {PetState.ANGRY_ENTER, PetState.ANGRY}
            if self._request_debug_action("angry"):
                self._show_random_dialogue("angry")
            else:
                return False
            if was_active:
                self._debug_print("ANGRY EXTENDED")
                if self.behavior.anger_end_time is not None:
                    self._debug_print(f"new anger_end_time = {self.behavior.anger_end_time:.3f}")
        elif action_name == "wake":
            if self._request_wake():
                return self._show_random_dialogue("greeting", speak=not chat_reply)
            return False
        elif action_name in {"sit", "stand", "sleep"}:
            before = self.state_machine.current
            if not self._request_debug_action(action_name):
                return False
            seated = before in {PetState.SIT, PetState.SIT_ENTER, PetState.SIT_EXIT}
            if action_name == "stand" and not seated:
                if self.state_machine.current == PetState.SLEEP_EXIT:
                    self._show_random_dialogue("greeting", speak=not chat_reply)
                return
            category = "sleep_seated" if action_name == "sleep" and seated else action_name
            return self._show_random_dialogue(category, speak=not chat_reply)
        elif action_name in {"walk_left", "walk_right"}:
            direction = WalkDirection.LEFT if action_name == "walk_left" else WalkDirection.RIGHT
            if self.state_machine.current != PetState.IDLE or not self.walk_assets.walk_pool(direction):
                self._show_bubble("等当前动作结束后再走路吧。")
                return False
            if self._request_walk(direction, automatic=False):
                self._last_activity = time.monotonic()
                self._auto_walk_due_at = None
                self._show_random_dialogue(action_name)
            else:
                return False
        elif action_name == "walk_stop":
            moving = self.walk_session is not None
            self._stop_walk("USER_REQUEST")
            if moving:
                self._show_random_dialogue("walk_stop")
        elif action_name == "status":
            self._show_status()
        elif action_name == "reset":
            self._reset_state()

    def _on_tray_pet_action(self, action_name: str, checked: bool = False):
        if "manual" in self._pause_reasons:
            return
        if "hidden" in self._pause_reasons:
            self._set_pause_reason("hidden", False)
        if self._paused_at is not None:
            return
        if not self.isVisible():
            self._ensure_on_screen()
            self.show()
            self._refresh_tray_watchdog()
        self._on_pet_action(action_name, checked)

    def _add_interaction_actions(self, menu: QMenu, handler):
        for label, action_name in (
            ("摸摸头", "pat"),
            ("喂面包", "bread"),
            ("星光魔法", "magic"),
            ("飞行", "fly"),
            ("重置状态", "reset"),
            ("开心", "happy"),
            ("生气", "angry"),
            ("坐下", "sit"),
            ("起身", "stand"),
            ("睡觉", "sleep"),
            ("唤醒", "wake"),
        ):
            action = menu.addAction(label)
            action.triggered.connect(partial(handler, action_name))
        walk_menu = menu.addMenu("走路")
        walk_menu.addAction("向左走", partial(handler, "walk_left"))
        walk_menu.addAction("向右走", partial(handler, "walk_right"))
        walk_menu.addSeparator()
        walk_menu.addAction("停止行走", partial(handler, "walk_stop"))

    def _add_focus_timer_menu(self, menu: QMenu, *, show_status=False):
        focus_menu = menu.addMenu("专注计时")
        if show_status:
            self._focus_status_action = focus_menu.addAction("未启动")
            self._focus_status_action.setEnabled(False)
            focus_menu.addSeparator()
        presets = [
            focus_menu.addAction(f"{label} {minutes} 分钟", partial(self._start_focus_timer, minutes * 60, label))
            for label, minutes in (("专注", 25), ("专注", 45), ("休息", 5))
        ]
        pause = focus_menu.addAction("暂停计时", lambda: self.companion.pause_timer())
        stop = focus_menu.addAction("取消计时", self._cancel_focus_timer)

        def update_timer_actions():
            timer = self.companion.data.timer
            for preset in presets:
                preset.setEnabled(not timer)
            pause.setEnabled(bool(timer))
            stop.setEnabled(bool(timer))
            pause.setText("继续计时" if timer.get("paused") else "暂停计时")

        focus_menu.aboutToShow.connect(update_timer_actions)
        focus_menu.addSeparator()
        quiet_action = focus_menu.addAction("计时期间勿扰")
        quiet_action.setCheckable(True)
        quiet_action.setChecked(self._quiet_during_focus)
        quiet_action.triggered.connect(self._set_focus_quiet)
        return focus_menu

    def _set_focus_quiet(self, enabled: bool):
        self._quiet_during_focus = bool(enabled)
        if hasattr(self, "companion") and self.companion.data.options["quiet_focus"] != bool(enabled):
            self.companion.data.options["quiet_focus"] = bool(enabled)
            self.companion.mark()
        if self.focus_timer.active and self._quiet_during_focus:
            self._hide_bubble()
            if hasattr(self, "companion"):
                self.companion.stop_voice()
            if self._focus_quiet_restore is None:
                self._focus_quiet_restore = bool(self.settings.get("behavior", {}).get("show_bubbles", True))
            self.settings.setdefault("behavior", {})["show_bubbles"] = False
        elif self._focus_quiet_restore is not None:
            self.settings.setdefault("behavior", {})["show_bubbles"] = self._focus_quiet_restore
            self._focus_quiet_restore = None
        for menu in (self.tray_menu, self.context_menu):
            if menu is None:
                continue
            for action in menu.actions():
                if action.menu() is not None and action.text() == "专注计时":
                    for child in action.menu().actions():
                        if child.text() == "计时期间勿扰":
                            child.setChecked(self._quiet_during_focus)

    def _start_focus_timer(self, duration_seconds: int, label: str, checked=False, *, restoring=False):
        if self._quiet_during_focus and self._focus_quiet_restore is None:
            self._focus_quiet_restore = bool(self.settings.get("behavior", {}).get("show_bubbles", True))
            self.settings.setdefault("behavior", {})["show_bubbles"] = False
        if hasattr(self, "companion") and self.companion.pose == "read":
            self.companion.end_pose()
        self.focus_timer.start(duration_seconds, label)
        if hasattr(self, "companion") and label == "专注" and self.companion.data.options["reading"]:
            self.companion.show_pose("read")
        if not restoring:
            self.companion.begin_timer(duration_seconds, label)
        if self._quiet_during_focus:
            self._hide_bubble()
            if hasattr(self, "companion"):
                self.companion.stop_voice()
        self._focus_ui_timer.start()
        self._update_focus_timer()
        message = f"{label}计时开始"
        self._show_bubble(message)
        if (not restoring and not self.companion.quiet and not self._bubble_important
                and label in ("专注", "休息") and self.isVisible() and self._paused_at is None):
            self.companion.speak_interaction(message)

    def _cancel_focus_timer(self, checked=False, *, pausing=False):
        if self.companion.pose == "read":
            self.companion.end_pose()
        previous = self.focus_timer.cancel()
        self._focus_ui_timer.stop()
        if self._focus_quiet_restore is not None:
            self.settings.setdefault("behavior", {})["show_bubbles"] = self._focus_quiet_restore
            self._focus_quiet_restore = None
        if self._focus_status_action is not None:
            self._focus_status_action.setText("未启动")
        if not pausing:
            self.companion.data.timer.clear()
            self.companion.mark()
            if previous is not None:
                self._show_bubble("计时已取消")

    def _update_focus_timer(self):
        finished_label = self.focus_timer.finish_if_due()
        if finished_label is not None:
            if self.companion.pose == "read":
                self.companion.end_pose()
            self._focus_ui_timer.stop()
            if self._focus_quiet_restore is not None:
                self.settings.setdefault("behavior", {})["show_bubbles"] = self._focus_quiet_restore
                self._focus_quiet_restore = None
            if self._focus_status_action is not None:
                self._focus_status_action.setText("已结束")
            self.companion.finish_timer(finished_label)
            return
        remaining = self.focus_timer.remaining_seconds()
        minutes, seconds = divmod(remaining, 60)
        label = self.focus_timer.label or "计时"
        if self._focus_status_action is not None:
            self._focus_status_action.setText(f"{label}中  {minutes:02d}:{seconds:02d}")

    def _create_pet_context_menu(self) -> QMenu:
        menu = QMenu(self)
        self._journal_actions(menu)
        actions = menu.addMenu("互动动作")
        self._add_interaction_actions(actions, self._on_pet_action)
        actions.setEnabled(self._paused_at is None)
        self._add_focus_timer_menu(menu)
        self._add_size_menu(menu)
        self._add_runtime_options(menu)
        menu.addSeparator()
        menu.addAction("隐藏桌宠", self.companion.toggle)
        menu.addAction("继续动作" if "manual" in self._pause_reasons else "暂停动作", self._toggle_pause)
        menu.addSeparator()
        menu.addAction("退出", self._quit)
        return menu

    def _add_size_menu(self, menu: QMenu):
        size_menu = menu.addMenu("大小")
        size_menu.addAction("放大", partial(self._adjust_scale, 1))
        size_menu.addAction("缩小", partial(self._adjust_scale, -1))
        size_menu.addAction("恢复默认大小", self._restore_scale)
        return size_menu

    def _add_runtime_options(self, menu: QMenu):
        top = menu.addAction("窗口置顶")
        top.setCheckable(True)
        top.setChecked(bool(self.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))
        top.triggered.connect(self._set_always_on_top)
        behavior = menu.addAction("自主活动")
        behavior.setCheckable(True)
        behavior.setChecked(self.behavior.auto_behavior_enabled)
        behavior.triggered.connect(self._set_auto_behavior)
        walk = menu.addAction("自动行走")
        walk.setCheckable(True)
        walk.setChecked(self.behavior.auto_walk_enabled)
        walk.setEnabled(self.behavior.auto_behavior_enabled)
        walk.triggered.connect(self._set_auto_walk)
        click_through = menu.addAction("鼠标穿透")
        click_through.setCheckable(True)
        click_through.setChecked(bool(self.windowFlags() & Qt.WindowType.WindowTransparentForInput))
        click_through.triggered.connect(self._set_click_through)
        if menu.title() != "桌面选项":
            menu = menu.addMenu("更多选项")
        remember = menu.addAction("记住位置和大小")
        remember.setCheckable(True)
        remember.setChecked(self._remember_window)
        remember.setEnabled(self._window_memory_store is not None)
        remember.triggered.connect(self._set_remember_window)
        remember_preferences = menu.addAction("记住运行设置")
        remember_preferences.setCheckable(True)
        remember_preferences.setChecked(self._remember_runtime_preferences)
        remember_preferences.setEnabled(self._runtime_preferences_store is not None)
        remember_preferences.triggered.connect(self._set_remember_runtime_preferences)
        startup = menu.addAction("开机启动")
        startup.setCheckable(True)
        startup.setChecked(self._start_on_login)
        if self.startup_manager.stale:
            startup.setToolTip("开机启动指向其他位置，勾选后切换至当前程序。")
        startup.setEnabled(self.startup_manager.available)
        startup.triggered.connect(self._set_start_on_login)
        hidden_pause = menu.addAction("隐藏时暂停")
        hidden_pause.setCheckable(True)
        hidden_pause.setChecked(self._pause_when_hidden)
        hidden_pause.triggered.connect(self._set_pause_when_hidden)
        return top, behavior, walk, click_through, remember, remember_preferences, startup, hidden_pause

    def _set_window_hint(self, hint, enabled: bool):
        was_visible, position = self.isVisible(), self.pos()
        self.setWindowFlag(hint, enabled)
        if was_visible:
            self.show()
        self.move(position)
        if was_visible:
            self._ensure_on_screen()

    def _set_always_on_top(self, enabled: bool):
        enabled = bool(enabled)
        self.settings.setdefault("window", {})["always_on_top"] = enabled
        self._set_window_hint(Qt.WindowType.WindowStaysOnTopHint, enabled)
        self._top_action.setChecked(enabled)
        if self.companion.panel:
            self.companion.panel.sync_layer()
        self._save_runtime_preferences()

    def _set_click_through(self, enabled: bool):
        enabled = bool(enabled)
        busy = (
            self._dragging
            or self._press_in_grab
            or self._press_in_sit
            or self._press_in_sleep
            or self.state_machine.current in {PetState.GRAB_ENTER, PetState.GRAB_HOLD}
        )
        if enabled and (not QSystemTrayIcon.isSystemTrayAvailable() or busy):
            logging.warning("Cannot enable click-through while the tray is unavailable or a drag is active")
            self._show_bubble("请先结束拖动并确认系统托盘可用", important=True)
            enabled = False
        active = bool(self.windowFlags() & Qt.WindowType.WindowTransparentForInput)
        if active != enabled:
            self._set_window_hint(Qt.WindowType.WindowTransparentForInput, enabled)
        self.settings.setdefault("window", {})["click_through"] = enabled
        self._click_through_action.setChecked(enabled)
        if self.context_menu is not None:
            for action in self.context_menu.actions():
                if action.text() == "鼠标穿透":
                    action.setChecked(enabled)
        self._refresh_tray_watchdog()
        self._save_runtime_preferences()

    def _refresh_tray_watchdog(self):
        if not self.isVisible() or self.windowFlags() & Qt.WindowType.WindowTransparentForInput:
            if not self._tray_watchdog.isActive():
                self._tray_watchdog.start()
        else:
            self._tray_watchdog.stop()

    def _check_tray_availability(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            logging.warning("System tray unavailable; restoring pet visibility and mouse interaction")
            if self.windowFlags() & Qt.WindowType.WindowTransparentForInput:
                self._set_click_through(False)
            if not self.isVisible():
                self._set_pause_reason("hidden", False)
                self._ensure_on_screen()
                self.show()
            self._refresh_tray_watchdog()

    def _set_auto_behavior(self, enabled: bool):
        enabled = bool(enabled)
        self.behavior.auto_behavior_enabled = enabled
        self.settings.setdefault("behavior", {})["enabled"] = enabled
        self._auto_behavior_action.setChecked(enabled)
        self._auto_walk_action.setEnabled(enabled)
        if self.context_menu is not None:
            for action in self.context_menu.actions():
                if action.text() == "自主活动":
                    action.setChecked(enabled)
                elif action.text() == "自动行走":
                    action.setEnabled(enabled)
        if not enabled and self._auto_walk_session and self._paused_at is None:
            self._stop_walk("AUTO_DISABLED")
        elif (
            not enabled
            and self._walk_after_turn is not None
            and self._walk_after_turn[3]
            and self._paused_at is None
        ):
            self._interrupt_walk()
        elif enabled:
            self._last_activity = self._paused_at if self._paused_at is not None else time.monotonic()
        self._save_runtime_preferences()

    def _window_memory_snapshot(self) -> WindowMemory:
        flight = self.companion.flight if hasattr(self, "companion") else None
        y = flight[0].y() if flight else self.y()
        return WindowMemory(True, self.x(), y, float(self.settings.get("window", {}).get("scale", 0.42)))

    def _set_remember_window(self, enabled: bool):
        if self._window_memory_store is None:
            return
        previous = self._remember_window
        try:
            self._window_memory_store.save(self._window_memory_snapshot() if enabled else WindowMemory())
            self._remember_window = bool(enabled)
            if not enabled:
                self._window_memory_timer.stop()
        except (OSError, ValueError):
            logging.exception("Could not save window memory setting")
            self._remember_window = previous
            self._show_bubble("无法保存窗口设置", important=True)
        self._remember_action.setChecked(self._remember_window)
        if self.context_menu is not None:
            for action in self.context_menu.actions():
                if action.text() == "记住位置和大小":
                    action.setChecked(self._remember_window)

    def _queue_window_memory_save(self):
        if getattr(self, "_remember_window", False) and not getattr(self, "_restoring_window", True):
            self._window_memory_timer.start()

    def _save_window_memory(self):
        if not self._remember_window or self._window_memory_store is None:
            return
        try:
            self._window_memory_store.save(self._window_memory_snapshot())
        except (OSError, ValueError):
            logging.exception("Could not save window position and size")

    def moveEvent(self, event):
        super().moveEvent(event)
        self._queue_window_memory_save()
        if self._bubble is not None and self._bubble.isVisible():
            self._position_bubble()

    def _set_auto_walk(self, enabled: bool):
        enabled = bool(enabled)
        if enabled and not any(self.walk_assets.walk_pool(direction) for direction in WalkDirection):
            logging.warning("Cannot enable auto walk: no walk frames available")
            self._show_bubble("没有可用的行走素材", important=True)
            enabled = False
        self.behavior.auto_walk_enabled = enabled
        self.settings.setdefault("behavior", {})["auto_walk"] = enabled
        self.walk_config["enabled"] = enabled
        self._auto_walk_action.setChecked(enabled)
        if not enabled and self._auto_walk_session and self._paused_at is None:
            self._stop_walk("AUTO_DISABLED")
        elif (
            not enabled
            and self._walk_after_turn is not None
            and self._walk_after_turn[3]
            and self._paused_at is None
        ):
            self._interrupt_walk()
        self._save_runtime_preferences()

    def _runtime_preferences_snapshot(self) -> RuntimePreferences:
        return RuntimePreferences(
            True,
            always_on_top=bool(self.windowFlags() & Qt.WindowType.WindowStaysOnTopHint),
            click_through=bool(self.windowFlags() & Qt.WindowType.WindowTransparentForInput),
            auto_behavior=bool(self.behavior.auto_behavior_enabled),
            auto_walk=bool(self.behavior.auto_walk_enabled),
        )

    def _save_runtime_preferences(self):
        if not self._remember_runtime_preferences or self._runtime_preferences_store is None:
            return
        try:
            self._runtime_preferences_store.save(self._runtime_preferences_snapshot())
        except (OSError, ValueError):
            logging.exception("Could not save runtime preferences")
            self._show_bubble("无法保存运行设置", important=True)

    def _set_remember_runtime_preferences(self, enabled: bool):
        if self._runtime_preferences_store is None:
            return
        previous = self._remember_runtime_preferences
        try:
            enabled = bool(enabled)
            self._runtime_preferences_store.save(
                self._runtime_preferences_snapshot() if enabled else RuntimePreferences()
            )
            self._remember_runtime_preferences = enabled
        except (OSError, ValueError):
            logging.exception("Could not update runtime preference storage")
            self._remember_runtime_preferences = previous
            self._show_bubble("无法保存运行设置", important=True)
        self._remember_preferences_action.setChecked(self._remember_runtime_preferences)
        if self.context_menu is not None:
            for action in self.context_menu.actions():
                if action.text() == "记住运行设置":
                    action.setChecked(self._remember_runtime_preferences)

    def _set_start_on_login(self, enabled: bool):
        previous = self._start_on_login
        try:
            self.startup_manager.set_enabled(bool(enabled))
            self._start_on_login = bool(enabled)
        except OSError:
            logging.exception("Could not update login startup setting")
            self._start_on_login = previous
            self._show_bubble("无法修改开机启动设置", important=True)
        self._start_on_login_action.setChecked(self._start_on_login)
        if self.context_menu is not None:
            for action in self.context_menu.actions():
                if action.text() == "开机启动":
                    action.setChecked(self._start_on_login)

    def _on_walk_action(self, command: str, checked: bool = False):
        if command == "walk_left":
            self._request_walk(WalkDirection.LEFT)
        elif command == "walk_right":
            self._request_walk(WalkDirection.RIGHT)
        elif command == "step_right_foot":
            self._request_walk(self.walk_facing, target_steps=1, first_phase=WalkPhase.RIGHT_FOOT_FORWARD)
        elif command == "step_left_foot":
            self._request_walk(self.walk_facing, target_steps=1, first_phase=WalkPhase.LEFT_FOOT_FORWARD)
        elif command == "turn_left_to_right":
            self._start_turn("left_to_right")
        elif command == "turn_right_to_left":
            self._start_turn("right_to_left")
        elif command == "walk_status":
            self._show_walk_status()
        elif command == "walk_debug_static":
            self._start_static_walk_debug()
        elif command == "walk_stop":
            self._stop_walk("USER_REQUEST")

    def _request_walk(self, direction: WalkDirection, target_steps=None, first_phase=None, *, automatic=False):
        if (
            self._paused_at is not None
            or (self._context_menu_open and automatic)
            or self._dragging
            or self.walk_session is not None
            or self.turn_frames
            or self.state_machine.current != PetState.IDLE
        ):
            return False
        if automatic and (
            time.monotonic() < self._stable_resume_at
            or not self.behavior.auto_behavior_enabled
            or not self.behavior.auto_walk_enabled
            or not self.walk_config.get("enabled", False)
        ):
            return False
        if not self.walk_assets.walk_pool(direction):
            logging.warning("No walk frames available for %s", direction.value)
            return False
        if direction is not self.walk_facing:
            # A requested direction should start moving that way immediately.
            # The turn sprites contain a visible stepping motion of their own,
            # which can look like the pet briefly walks the wrong direction.
            self.walk_facing = direction
        state = PetState.WALK_LEFT if direction is WalkDirection.LEFT else PetState.WALK_RIGHT
        if not self.state_machine.request_transition(state, "walk session request", force=False):
            return False
        self._cancel_blink_timer()
        self.clock.setInterval(16)
        target_distance = None
        if target_steps is None:
            screen = self.screen()
            if screen is not None:
                area = screen.availableGeometry()
                margin = int(self.walk_config.get("screen_margin", 12))
                min_x = area.left() + margin
                max_x = area.right() - self.width() - margin
                available = max(0, max_x - self.x() if direction is WalkDirection.RIGHT else self.x() - min_x)
                low = max(1, int(self.walk_config.get("distance_min_px", 180)))
                high = max(low, int(self.walk_config.get("distance_max_px", 620)))
                target_distance = min(available, self.behavior.rng.randint(low, high))
                duration_ms = max(1, int(self.walk_config.get("frame_duration_ms", 105)))
                estimated_px_per_frame = max(1.0, self.movement.max_speed * duration_ms / 1000.0 * 0.72)
                target_steps = max(1, round(target_distance / estimated_px_per_frame))
        self._walk_target_distance = target_distance
        self.walk_session = self.walk_director.new_session(
            direction,
            int(self.walk_config.get("min_frames", 8)),
            int(self.walk_config.get("max_frames", 30)),
            time.monotonic(),
            target_steps,
        )
        self._auto_walk_session = automatic
        if first_phase is not None:
            self.walk_session.next_phase = first_phase
        self.walk_phase_elapsed_ms = 0
        self.walk_frame_index = 0
        self.walk_frame_started_ms = 0
        self.walk_session_frames = 0
        self.movement.start(direction.sign)
        self._debug_print("WALK SESSION START")
        self._debug_print(f"direction={direction.value}")
        self._debug_print(f"target_steps={self.walk_session.target_steps}")
        self._advance_walk_phase()
        return True

    def _advance_walk_phase(self, *, present=True):
        if not self.walk_session or not self.walk_session.active:
            return
        variant = self.walk_assets.next_walk(self.walk_session.direction)
        self.walk_session.current_variant = variant
        self.walk_session.last_variant = variant
        self.walk_session.completed_steps += 1
        self.walk_session.stop_reason = (
            "TARGET_STEPS_COMPLETE"
            if self.walk_session.completed_steps >= self.walk_session.target_steps
            else None
        )
        self.walk_frame_index += 1
        self.walk_session_frames += 1
        if present:
            self.player.present_pixmap(self.assets.pixmap_path(variant), metadata=variant)
        self._debug_print("WALK FRAME")
        self._debug_print(f"{self.walk_frame_index} / {self.walk_session.target_steps}")
        self._debug_print(f"file={Path(variant).name}")

    def _stop_walk(self, reason: str, *, turn_at_edge=False):
        if self._walk_debug_active:
            self._stop_static_walk_debug()
            self.state_machine.request_transition(PetState.IDLE, "walk debug stopped", force=True)
            self.player.play("idle")
            return
        if not self.walk_session:
            return
        if self.walk_session.stop_reason is None or reason != "TARGET_STEPS_COMPLETE":
            self.walk_session.stop(reason)
        self.walk_last_stop_reason = self.walk_session.stop_reason or reason
        direction = self.walk_session.direction
        was_automatic = self._auto_walk_session
        self._debug_print("WALK SESSION STOP")
        self._debug_print(f"reason={self.walk_last_stop_reason}")
        self.movement.stop()
        self.walk_session = None
        self._auto_walk_session = False
        self._walk_target_distance = None
        cooldown = self.behavior.rng.uniform(
            float(self.walk_config.get("cooldown_min", 3)), float(self.walk_config.get("cooldown_max", 10))
        )
        self.walk_cooldown_until = time.monotonic() + cooldown
        if was_automatic:
            self._last_activity = time.monotonic()
            self._auto_walk_activity_marker = self._last_activity
            self._auto_walk_due_at = None
        if turn_at_edge:
            self._start_turn(turn_name_for(direction))
        else:
            self.state_machine.request_transition(PetState.IDLE, "walk complete", force=False)
            self.player.play("idle")
            self._schedule_blink()

    def _start_turn(self, name: str):
        frames = self.walk_assets.turn_frames(name)
        target = WalkDirection.RIGHT if name == "left_to_right" else WalkDirection.LEFT
        if not frames:
            logging.warning("Missing turn assets: %s", name)
            self.walk_facing = target
            self.state_machine.request_transition(PetState.IDLE, "missing turn assets", force=True)
            self.player.play("idle")
            self._schedule_blink()
            return False
        if self.state_machine.current not in {
            PetState.IDLE,
            PetState.WALK_LEFT,
            PetState.WALK_RIGHT,
            PetState.TURN,
        }:
            return False
        self.state_machine.request_transition(
            PetState.TURN, f"turn {name}", force=self.state_machine.current == PetState.IDLE
        )
        self.movement.stop()
        self.turn_frames = frames
        self.turn_index = 0
        self.turn_elapsed_ms = 0
        self.turn_name = name
        self.turn_target_direction = target
        self.player.present_pixmap(self.assets.pixmap_path(frames[0]), metadata=name)
        self._debug_print("TURN START")
        self._debug_print(name.upper())
        return True

    def _tick_turn(self, elapsed):
        if not self.turn_frames:
            return
        self.turn_elapsed_ms += elapsed
        duration = max(1, round(1000 / self.walk_assets.turn_fps(self.turn_name)))
        while self.turn_elapsed_ms >= duration and self.turn_frames:
            self.turn_elapsed_ms -= duration
            self.turn_index += 1
            if self.turn_index >= len(self.turn_frames):
                self.walk_facing = self.turn_target_direction
                self.turn_frames = []
                self.turn_name = None
                self.turn_target_direction = None
                self.state_machine.request_transition(PetState.IDLE, "turn complete", force=False)
                self.player.play("idle")
                self._schedule_blink()
                pending = self._walk_after_turn
                self._walk_after_turn = None
                self._debug_print("TURN COMPLETE")
                self._debug_print(f"direction={self.walk_facing.value}")
                self._debug_print("STATE -> IDLE")
                if pending is not None:
                    direction, target_steps, first_phase, automatic = pending
                    self._request_walk(direction, target_steps, first_phase, automatic=automatic)
                return
            self.player.present_pixmap(
                self.assets.pixmap_path(self.turn_frames[self.turn_index]), metadata=self.turn_name
            )

    def _show_walk_status(self):
        s = self.walk_session
        text = f"Direction: {(s.direction.value if s else self.walk_facing.value)}\nCurrentFrame: {(Path(s.current_variant).name if s and s.current_variant else '(none)')}\nFrameIndex: {self.walk_frame_index}\nSessionFrames: {self.walk_session_frames}\nTargetFrames: {(s.target_steps if s else 0)}\nCooldown: {max(0, self.walk_cooldown_until - time.monotonic()):.1f}s\nDistance: {(s.distance_walked if s else 0):.1f}\nStopReason: {self.walk_last_stop_reason or '(none)'}"
        logging.info(text.replace("\n", " | "))
        self._show_bubble(text)

    def _start_static_walk_debug(self):
        self._walk_debug_active = True
        self._walk_debug_timer.stop()
        self._pending_steps.clear()
        self.walk_session = None
        self._auto_walk_session = False
        self.turn_frames = []
        self.movement.stop()
        self.player.stop()
        self.state_machine.request_transition(PetState.WALK_RIGHT, "static walk render diagnostic", force=True)
        self._walk_debug_original_pos = self.pos()
        self._walk_debug_frames = self.walk_assets.walk_pool(self.walk_facing)
        self._walk_debug_index = 0
        self._debug_print("STATIC WALK DEBUG START")
        self._debug_print(f"position={self.x()},{self.y()}")
        self._walk_debug_frame_tick()
        self._walk_debug_timer.start()

    def _walk_debug_frame_tick(self):
        if not self._walk_debug_active or not self._walk_debug_frames:
            return
        path = self._walk_debug_frames[self._walk_debug_index % len(self._walk_debug_frames)]
        self._walk_debug_index += 1
        absolute = (self.assets.elaina_root / path).resolve()
        pixmap = self.assets.pixmap_path(path)
        self._debug_print("WALK FRAME TICK")
        self._debug_print(f"index={self._walk_debug_index}")
        self._debug_print(f"path={absolute}")
        self._debug_print(f"exists={artwork_exists(absolute)}")
        self._debug_print(f"pixmap_null={pixmap.isNull()}")
        self._debug_print(f"pixmap_size={pixmap.width()}x{pixmap.height()}")
        self._debug_print(f"cache_key={pixmap.cacheKey()}")
        self.player.present_pixmap(pixmap, metadata=path)
        self._debug_print(f"render_owner={self._render_owner}")
        self._debug_print(f"render_source={self._render_source_path}")
        self._debug_print(f"render_cache_key={self._render_cache_key}")
        if self.pos() != self._walk_debug_original_pos:
            self._debug_print(f"STATIC WALK POSITION CHANGED: {self.pos().x()},{self.pos().y()}")

    def _stop_static_walk_debug(self):
        if not self._walk_debug_active:
            return
        self._walk_debug_active = False
        self._walk_debug_timer.stop()
        self.movement.stop()
        self._debug_print("STATIC WALK DEBUG STOP")

    def current_render_pixmap(self):
        return self._render_pixmap

    def _commit_render_pixmap(self, pixmap: QPixmap, owner: str, source_path=None):
        if pixmap.isNull():
            pixmap = self._last_valid_pixmap
        if pixmap.isNull():
            return
        self._render_pixmap = pixmap
        self._render_owner = owner
        self._render_source_path = str(source_path) if source_path is not None else None
        self._render_cache_key = pixmap.cacheKey()
        self._set_scaled_pixmap(pixmap, commit=False)
        self.update()
        self.label.update()
        if self._debug_mode and owner in {"walk", "turn"}:
            self._debug_print(
                f"FINAL RENDER owner={owner} cache_key={self._render_cache_key} path={self._render_source_path}"
            )

    def _request_debug_action(self, action_name: str) -> bool:
        if self._paused_at is not None:
            return False
        if self.state_machine.current in {
            PetState.DROP_FALL,
            PetState.LAND_IMPACT,
            PetState.FALLEN,
            PetState.GET_UP,
        }:
            return False
        if self.state_machine.current == PetState.BLINK:
            self.state_machine.request_transition(PetState.IDLE, "interrupt blink", force=True)
        self._interrupt_walk()
        self._auto_rest = None
        self._auto_rest_until = None
        if action_name == "turn" and "turn" not in self.player.clips:
            logging.warning("Turn animation requires manual frame confirmation.")
            self._show_bubble("Turn animation requires manual frame confirmation.")
            return False
        if action_name == "happy":
            self._debug_print("HAPPY REQUESTED")
            if self.state_machine.current in {PetState.HAPPY_ENTER, PetState.HAPPY}:
                self._pending_steps.clear()
                self.behavior.clear_happy_lifetime()
                self._start_clip("happy_enter", PetState.HAPPY_ENTER)
                return True
        elif action_name == "angry":
            self._debug_print("ANGRY REQUESTED")
        try:
            steps = self.behavior.request_action(
                action_name, current=self.state_machine.current, source="context_menu"
            )
        except ValueError:
            logging.exception("Unknown context menu action: %s", action_name)
            return False
        if not steps:
            if action_name == "sit" and self.state_machine.current == PetState.SIT_ENTER:
                self._pending_steps.clear()
            if self._debug_mode:
                self._show_status()
            return action_name in ("angry", "sit", "sleep")
        self._pending_steps.clear()
        self._pending_steps.extend(steps)
        # A second command may arrive while the previous expression is still
        # winding down. Keep only the latest plan for the clip's return to idle.
        if self.state_machine.current in (
            PetState.HAPPY_EXIT,
            PetState.ANGRY_EXIT,
            PetState.SLEEP_EXIT,
            PetState.SIT_EXIT,
        ) and not self.state_machine.can_transition(steps[0].state):
            return True
        return self._run_next_step()

    def _run_next_step(self):
        if self._pending_steps:
            return self._start_step(self._pending_steps.pop(0))
        return False

    def _start_step(self, step):
        if step.state == PetState.SLEEP:
            self._sit_prepare_timer.stop()
            self._sit_exit_requested = False
            if self.state_machine.current == PetState.SIT_ENTER:
                # Finish lowering once. The clip's completion will run this step from SIT.
                self._pending_steps.insert(0, step)
                return True
        if step.state == PetState.WALK_LEFT:
            self.movement.direction = -1
        if step.state == PetState.WALK_RIGHT:
            self.movement.direction = 1
        if not self.state_machine.request_transition(step.state, step.reason, force=False):
            self._pending_steps.clear()
            return False
        if step.clip in self.player.clips:
            if step.clip == "happy_enter":
                self._debug_print("HAPPY_ENTER START")
            elif step.clip == "angry_enter":
                self._debug_print("ANGRY_ENTER START")
            self.player.play(step.clip)
            if step.state == PetState.SLEEP:
                self._last_activity = time.monotonic()
                self._arm_auto_rest(step.state)
            return True
        self._pending_steps.clear()
        return False

    def _reset_state(self):
        self._finish_right_drag()
        self.companion.end_pose()
        self.companion.end_flight()
        self._pending_steps.clear()
        self.player.stop()
        self._long_press_timer.stop()
        self._physics_timer.stop()
        self._walk_debug_timer.stop()
        self._sit_prepare_timer.stop()
        self._walk_debug_active = False
        self.walk_session = None
        self.turn_frames = []
        self._auto_walk_session = False
        self.movement.stop()
        self._dragging = False
        self._press_in_grab = False
        self._sit_exit_requested = False
        self._press_in_sleep = False
        self._press_in_sit = False
        self._press_in_physics = False
        self._press_active = False
        self._press_moved = False
        self._press_dragged = False
        self._grab_triggered = False
        self._press_started_at = 0.0
        self._tap_count = 0
        self._last_tap_ms = 0
        self._stable_resume_at = 0.0
        self.behavior.clear_happy_lifetime()
        self.behavior.clear_angry_lifetime()
        self._auto_rest = None
        self._auto_rest_until = None
        self.state_machine.request_transition(PetState.IDLE, "context menu reset", force=True)
        self.emotion.anger = self.emotion.happiness = self.emotion.sleepiness = 0.0
        self.emotion.anger_hold_until = 0.0
        self._set_scaled_pixmap(self.assets.initial_pixmap())
        self.player.play("idle")
        self._last_activity = time.monotonic()
        self._schedule_blink()
        self._show_random_dialogue("reset", fallback="好啦，重新出发。")

    def _show_status(self):
        clip = self.player.current.name if self.player.current else "(none)"
        text = f"State: {self.state_machine.current.value}\nClip: {clip}\nAnger: {self.emotion.anger:.0f}\nHappiness: {self.emotion.happiness:.0f}\nSleepiness: {self.emotion.sleepiness:.0f}"
        logging.info(text.replace("\n", " | "))
        self._show_bubble(text)

    def _can_show_bubble(self, important=False):
        return (
            self.settings.get("behavior", {}).get("show_bubbles", True)
            and not (hasattr(self, "companion") and self.companion.quiet)
            and (important or not self._bubble_important or not self._bubble_timer.isActive())
        )

    def _show_bubble(self, text: str, *, important=False, category=None):
        if not self._can_show_bubble(important):
            return
        self._bubble_important = important
        self._bubble_category = category
        self._bubble_since = time.monotonic()
        if self._bubble is None:
            self._bubble = SpeechBubble(self)
        bubble = self._bubble
        bubble.setText(text)
        bubble.fit_text()
        self._position_bubble()
        if self.isVisible():
            bubble.show()
        self._bubble_timer.start(4200)

    def _position_bubble(self):
        b = self._bubble
        screen = QApplication.screenAt(self.geometry().center()) or self.screen()
        if b is None or screen is None:
            return
        area = screen.availableGeometry()
        x = self.x() + (self.width() - b.width()) // 2
        y = self.y() - b.height() - 6
        if y < area.top():
            y = self.y() + self.height() + 6
        b.move(
            max(area.left(), min(x, area.right() + 1 - b.width())),
            max(area.top(), min(y, area.bottom() + 1 - b.height())),
        )

    def event(self, event):
        if event.type() == QEvent.Type.UngrabMouse and getattr(self, "_right_pressed", False):
            self._finish_right_drag()
        return super().event(event)

    def hideEvent(self, event):
        self._finish_right_drag()
        self._hide_bubble()
        super().hideEvent(event)

    def _dialogue_active(self):
        # Voice-only interactions need the same repeat window and flight ownership
        # as captions, without starting an invisible bubble timer.
        return self._bubble_timer.isActive() or (
            self._bubble_category is not None and time.monotonic() - self._bubble_since < 4.2
        )

    def _show_random_dialogue(self, category: str, *, automatic=False, fallback="", speak=True):
        """Pick one line for the caption, voice, and optional chat response."""
        c = self.companion
        if self._paused_at is not None or not self.isVisible() or c.quiet or c.closing:
            return
        if self._bubble_important and self._bubble_timer.isActive():
            return
        caption = self._can_show_bubble()
        if not caption and speak and not c.data.options["voice"]:
            return
        if automatic and (not c.data.options["ambient"] or self.focus_timer.active):
            return
        if self._dialogue_active():
            previous = self._bubble_category
            if automatic:
                return
            repeated_tap = category in ("tap", "hat") and previous in ("tap", "hat")
            if (previous == category or repeated_tap) and time.monotonic() - self._bubble_since < 1.8:
                return
        phrase = self._dialogue.draw(category, fallback)
        if phrase:
            if caption:
                self._show_bubble(phrase, category=category)
            else:
                self._bubble_category = category
                self._bubble_since = time.monotonic()
            if speak:
                c.speak_interaction(phrase, automatic=automatic)
            return phrase

    def _hide_bubble(self, *, keep_dialogue=False):
        self._bubble_timer.stop()
        self._bubble_important = False
        if not keep_dialogue:
            self._bubble_category = None
        if self._bubble is not None:
            self._bubble.hide()

    def _toggle_visible(self):
        if self.isVisible():
            self.hide()
            if self._pause_when_hidden:
                self._set_pause_reason("hidden", True)
        else:
            self._set_pause_reason("hidden", False)
            self._ensure_on_screen()
            self.show()
        self._refresh_tray_watchdog()

    def _adjust_scale(self, steps: int, checked=False):
        current = float(self.settings.get("window", {}).get("scale", 0.42))
        self._set_scale(current * (1.1**steps))

    def _restore_scale(self, checked=False):
        self._set_scale(self._default_scale)

    def _set_scale(self, scale: float) -> bool:
        if (
            self._dragging
            or self._press_in_grab
            or self.state_machine.current in {PetState.GRAB_ENTER, PetState.GRAB_HOLD}
        ):
            return False
        self.companion.end_flight()
        scale = max(0.16, min(0.8, float(scale)))
        window_settings = self.settings.setdefault("window", {})
        if abs(scale - float(window_settings.get("scale", 0.42))) < 1e-9:
            return False
        old_rect = self.frameGeometry()
        screen = QApplication.screenAt(old_rect.center()) or self.screen() or QApplication.primaryScreen()
        work_area = screen.availableGeometry() if screen else None
        window_settings["scale"] = scale
        self._idle_render_scale = scale
        self._scaled_pixmap_cache.clear()
        self._scaled_pixmap_cache_bytes = 0
        self._refresh_dpi()
        self.move(anchored_resize_position(old_rect, self.size(), work_area))
        if self.state_machine.current == PetState.DROP_FALL:
            self._fall_y = float(self.y())
            self._fall_last_tick = time.monotonic()
            if work_area is not None:
                self._grab_ground_y = floor_position(work_area, self.height())
        self._queue_window_memory_save()
        return True

    def _refresh_dpi(self, *_):
        if not hasattr(self, "companion"):
            return
        if self._bubble is not None and self._bubble.isVisible():
            self._bubble.fit_text()
            self._position_bubble()
        scale = self.settings["window"]["scale"]
        if self.assets.prepare_display(round(1254 * scale) * self.devicePixelRatioF()):
            self.companion._specials.clear()
            if self.companion.pose:
                self._set_scaled_pixmap(self.companion.special_frame(self.companion.pose))
                return
            if self.player.current and not (self.walk_session or self.turn_frames or self._walk_debug_active):
                self._show_frame(self.player.current, self.player.current_frame)
                return
        self._set_scaled_pixmap(self._render_pixmap, commit=False)

    def showEvent(self, event):
        super().showEvent(event)
        handle = self.windowHandle()
        if handle and getattr(self, "_dpi_handle", None) is not handle:
            self._dpi_handle = handle
            handle.screenChanged.connect(self._refresh_dpi)
            self._refresh_dpi()

    def wheelEvent(self, event):
        if not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            event.ignore()
            return
        self._wheel_delta += event.angleDelta().y()
        steps = int(self._wheel_delta / 120)
        if steps:
            self._wheel_delta -= steps * 120
            self._adjust_scale(steps)
        event.accept()

    def _watch_screen(self, screen):
        screen.availableGeometryChanged.connect(self._queue_screen_check)
        screen.logicalDotsPerInchChanged.connect(self._refresh_dpi)
        self._queue_screen_check()

    def _queue_screen_check(self, *_args):
        self._screen_check_timer.start(0)

    def _ensure_on_screen(self):
        areas = [screen.availableGeometry() for screen in QApplication.screens()]
        position = visible_position(self.frameGeometry(), areas)
        if position != self.pos():
            self.move(position)
            if self.state_machine.current == PetState.DROP_FALL:
                screen = QApplication.screenAt(position) or QApplication.primaryScreen()
                if screen:
                    self._grab_ground_y = floor_position(screen.availableGeometry(), self.height())
                    self._fall_y = float(position.y())
                    self._fall_last_tick = time.monotonic()
            self._queue_window_memory_save()

    def _recover_position(self):
        self.dock(QApplication.primaryScreen(), "right")

    def dock(self, screen, location):
        if self._press_active or self._dragging:
            self.companion.feedback.emit("请先松开桌宠。")
            return
        self.companion.end_flight()
        self.companion.restore_fullscreen()
        self._interrupt_walk()
        self._set_pause_reason("hidden", False)
        if screen:
            area = screen.availableGeometry()
            self.move(dock_position(area, self.size(), location))
            if self.state_machine.current == PetState.DROP_FALL:
                self._grab_ground_y = floor_position(area, self.height())
                self._fall_y = float(self.y())
                self._fall_last_tick = time.monotonic()
        self._last_activity = time.monotonic()
        self.show()
        self._refresh_tray_watchdog()
        self._queue_window_memory_save()

    def _place_initial(self):

        screen = self.screen() or QApplication.primaryScreen()

        if screen:
            area = screen.availableGeometry()

            x = self.settings.get("window", {}).get("x", -1)
            y = self.settings.get("window", {}).get("y", -1)
            self.move(
                int(x) if x != -1 else area.right() - self.width() - 36,
                int(y) if y != -1 else area.bottom() - self.height() - 18,
            )
            self._ensure_on_screen()

    def _set_scaled_pixmap(self, pixmap: QPixmap, *, commit=True):

        if pixmap.isNull():
            pixmap = self._last_valid_pixmap

        if pixmap.isNull():
            return

        self._last_valid_pixmap = pixmap
        if commit:
            self._render_pixmap = pixmap
            self._render_owner = "normal"
            self._render_cache_key = pixmap.cacheKey()

        scale = float(self.settings.get("window", {}).get("scale", 0.42))

        size = max(160, round(1254 * scale))

        dpr = max(1.0, self.devicePixelRatioF())
        physical = round(size * dpr)
        key = (pixmap.cacheKey(), size, dpr)
        rendered = self._scaled_pixmap_cache.get(key)
        if rendered is None:
            rendered = pixmap.scaled(
                physical, physical, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            rendered.setDevicePixelRatio(dpr)
            rendered_bytes = rendered.width() * rendered.height() * ((rendered.depth() + 7) // 8)
            if rendered_bytes <= self._scaled_pixmap_cache_limit_bytes:
                while (
                    self._scaled_pixmap_cache
                    and self._scaled_pixmap_cache_bytes + rendered_bytes > self._scaled_pixmap_cache_limit_bytes
                ):
                    _, old_pixmap = self._scaled_pixmap_cache.popitem(last=False)
                    self._scaled_pixmap_cache_bytes -= (
                        old_pixmap.width() * old_pixmap.height() * ((old_pixmap.depth() + 7) // 8)
                    )
                self._scaled_pixmap_cache[key] = rendered
                self._scaled_pixmap_cache_bytes += rendered_bytes
        else:
            self._scaled_pixmap_cache.move_to_end(key)

        self.label.setPixmap(rendered)

        logical = rendered.deviceIndependentSize().toSize()
        self.label.resize(logical)
        self.resize(logical)
        if hasattr(self, "companion"):
            self.companion.pin.fit(self.companion.data.pin, pixmap)
        if self._bubble and self._bubble.isVisible():
            self._position_bubble()

    def _show_external_pixmap(self, pixmap, metadata=None):
        owner = (
            "turn"
            if self.state_machine.current == PetState.TURN
            else "walk"
            if self.state_machine.current in {PetState.WALK_LEFT, PetState.WALK_RIGHT}
            else "external"
        )
        source = metadata if isinstance(metadata, str) else None
        if owner == "walk" and source:
            direction = (
                WalkDirection.LEFT if self.state_machine.current == PetState.WALK_LEFT else WalkDirection.RIGHT
            )
            pool = self.walk_assets.walk_pool(direction)
            if source in pool:
                frame_path = self.assets.elaina_root / source
                anchor_path = self.assets.elaina_root / pool[0]
                pixmap = self.assets.normalize_to_canvas(
                    pixmap, cache_key=str(frame_path), anchor_path=str(anchor_path)
                )
        elif owner == "turn" and self.turn_frames:
            anchor_path = self.assets.elaina_root / self.turn_frames[0]
            pixmap = self.assets.normalize_to_canvas(pixmap, anchor_path=str(anchor_path))
        self._commit_render_pixmap(pixmap, owner, source)

    def _show_frame(self, clip, frame):

        if self._walk_debug_active or self.state_machine.current in {
            PetState.WALK_LEFT,
            PetState.WALK_RIGHT,
            PetState.TURN,
        }:
            return
        if frame is None:
            return

        pixmap = self.assets.pixmap(clip.source, frame)

        if pixmap.isNull():
            pixmap = self._last_valid_pixmap

        if clip.name in {"idle", "blink"}:
            # A/B diagnostic: mode A is the previous bbox-normalized renderer;
            # mode B keeps the source PNG's fixed canvas/origin and is the
            # production default for same-sized IDLE/BLINK frames.
            if self._idle_render_mode == "A":
                idle_anchor = str(self.assets.frame_path("idle", 1))
                pixmap = self.assets.normalize_to_canvas(
                    pixmap, cache_key=str(self.assets.frame_path(clip.source, frame)), anchor_path=idle_anchor
                )
            else:
                self._idle_render_origin = QPoint(0, 0)
        elif clip.source == "sit":
            sit_anchor = str(self.assets.frame_path("sit", 5))
            sit_frame = str(self.assets.frame_path(clip.source, frame))
            pixmap = self.assets.normalize_to_canvas(pixmap, cache_key=sit_frame, anchor_path=sit_anchor)
        elif clip.name == "get_up":
            pixmap = self.assets.normalize_to_canvas(
                pixmap, cache_key=str(self.assets.frame_path(clip.source, frame))
            )
        elif clip.name in {"grab_enter", "grab_hold", "drop_fall", "land_impact", "fallen"}:
            pixmap = self.assets.fit_to_canvas(pixmap)
        self._set_scaled_pixmap(pixmap)
        if clip.name in {"idle", "blink"} and self._debug_mode:
            self._debug_print(
                f"IDLE_RENDER mode={self._idle_render_mode} frame={frame:03d} window={self.pos().x()},{self.pos().y()} size={self.size().width()}x{self.size().height()} label={self.label.pos().x()},{self.label.pos().y()} label_size={self.label.size().width()}x{self.label.size().height()} origin={self._idle_render_origin.x()},{self._idle_render_origin.y()} scale={self._idle_render_scale}"
            )
        if clip.name == "sit" or clip.name.startswith("sit_cycle_"):
            self._debug_print("SIT LOOP FRAME")
            self._debug_print(f"{frame:03d}.png")
        elif clip.name == "sit_exit":
            self._debug_print("SIT_EXIT FRAME")
            self._debug_print(f"{frame:03d}")

    def _arm_auto_rest(self, target):
        if self._auto_rest and target == {"sit": PetState.SIT, "sleep": PetState.SLEEP}[self._auto_rest]:
            lo, hi = sorted(self._auto_rest_durations[self._auto_rest])
            self._auto_rest_until = time.monotonic() + self.behavior.rng.uniform(max(0.0, lo), max(0.0, hi))

    def _animation_finished(self, clip):
        if clip.next_state:
            target = PetState(clip.next_state)
            self.state_machine.request_transition(target, f"clip finished: {clip.name}", force=True)
            if clip.name == "happy_enter":
                self.behavior.clear_happy_lifetime()
                self._debug_print("HAPPY_ENTER COMPLETE")
                self._debug_print("HAPPY START")
            elif clip.name == "angry_enter" and target == PetState.ANGRY:
                end_time = self.behavior.begin_angry(time.monotonic())
                self._debug_print("ANGRY_ENTER COMPLETE")
                self._debug_print("ANGRY START")
                self._debug_print(f"anger_end_time = {end_time:.3f}")
            elif clip.name == "sit_enter" and target == PetState.SIT:
                self._debug_print("SIT_ENTER COMPLETE")
                self._debug_print("STATE -> SIT")
            self._arm_auto_rest(target)
            if self._pending_steps:
                self._run_next_step()
            elif target == PetState.IDLE:
                self.player.play("idle")
                self._schedule_blink()
            elif target == PetState.SIT:
                self._play_random_sit_cycle()
            elif target == PetState.SLEEP:
                self.player.play("sleep")
            elif target == PetState.HAPPY:
                self.player.play("happy")
            elif target == PetState.ANGRY:
                self.player.play("angry")
            elif target == PetState.GRAB_HOLD:
                self.player.play("grab_hold")
                # A quick drag should have just one line when she lands.
                self._show_random_dialogue("grab")
            elif target == PetState.FALLEN:
                self.player.play("fallen")
            elif target == PetState.GET_UP:
                self.player.play("get_up")
        elif clip.name == "sit" or clip.name.startswith("sit_cycle_"):
            if self.state_machine.current == PetState.SIT:
                self._play_random_sit_cycle()
        elif clip.name == "turn":
            self.state_machine.request_transition(
                PetState.WALK_RIGHT if self.movement.direction > 0 else PetState.WALK_LEFT,
                "turn finished",
                force=True,
            )
            self.player.play("walk")
        if clip.name == "happy_exit":
            self.behavior.clear_happy_lifetime()
            self._debug_print("HAPPY_EXIT COMPLETE")
            self._debug_print("STATE -> IDLE")
        if clip.name == "angry_exit":
            self.behavior.clear_angry_lifetime()
            self._debug_print("ANGRY_EXIT COMPLETE")
            self._debug_print("STATE -> IDLE")
        if clip.name == "land_impact":
            self.state_machine.request_transition(PetState.FALLEN, "impact complete", force=True)
            self.player.play("fallen")
        if clip.name == "sit_exit":
            self._debug_print("SIT_EXIT COMPLETE")
            self._debug_print("STATE -> IDLE")
            self._sit_exit_requested = False
        if clip.name in {
            "sit_enter",
            "sleep_enter",
            "happy_enter",
            "angry_enter",
            "sit_exit",
            "sleep_exit",
            "happy_exit",
            "angry_exit",
        }:
            self._last_activity = time.monotonic()

    def _play_random_sit_cycle(self):
        choices = (
            ("sit", "right", 2),
            ("sit_cycle_left", "left", 2),
            ("sit_cycle_soft_right", "right", 3),
            ("sit_cycle_soft_left", "left", 3),
            ("sit_cycle_pause_short", None, 2),
            ("sit_cycle_pause_long", None, 1),
        )
        if self._sit_last_direction is not None:
            alternates = tuple(choice for choice in choices if choice[1] != self._sit_last_direction)
            if alternates:
                choices = alternates
        names, directions, weights = zip(*choices)
        selected = self.behavior.rng.choices(names, weights=weights, k=1)[0]
        self._sit_last_direction = next(direction for name, direction, _weight in choices if name == selected)
        self.player.play(selected)

    def _tick(self):

        if self._paused_at is not None:
            return

        now = time.monotonic()
        real_elapsed = max(0, round((now - self._last_tick) * 1000))
        elapsed = min(200, real_elapsed)
        self._last_tick = now

        self.behavior.tick(real_elapsed)
        special = self.companion.frame(elapsed / 1000)
        if self.companion.store:
            interval = (
                16
                if self.walk_session or self.companion.flight
                else (
                    100
                    if self.state_machine.current in (PetState.IDLE, PetState.SLEEP, PetState.READ)
                    and not self.companion.overlay.isVisible()
                    else 33
                )
            )
            if self.companion.data.options["economy"]:
                interval = max(interval, 48)
            if self.clock.interval() != interval:
                self.clock.setInterval(interval)

        if special:
            return
        if self._dragging:
            self.state_machine.request_transition(PetState.DRAGGING, "mouse drag", force=True)

            return

        state = self.state_machine.current

        if self._context_menu_open and (self.walk_session or self.turn_frames):
            return

        if self._walk_debug_active:
            return

        if state == PetState.DROP_FALL:
            self.player.update(elapsed, coalesce_frames=True)
            return

        if state == PetState.HAPPY and self.behavior.happy_timed_out(time.monotonic()):
            self._debug_print("HAPPY TIMEOUT")
            self._debug_print("HAPPY_EXIT START")
            self.behavior.clear_happy_lifetime()
            self._start_clip("happy_exit", PetState.HAPPY_EXIT)
            state = self.state_machine.current

        if state == PetState.TURN and self.turn_frames:
            self._tick_turn(elapsed)
        elif self.walk_session and state in {PetState.WALK_LEFT, PetState.WALK_RIGHT}:
            self._tick_walk(elapsed)
        else:
            self.player.update(elapsed, coalesce_frames=True)

        if state == PetState.WALK_LEFT or state == PetState.WALK_RIGHT:
            pass
        elif state == PetState.ANGRY and self.behavior.angry_timed_out(time.monotonic()):
            self._debug_print("ANGRY TIMEOUT / ANGER RECOVER")
            self._debug_print("ANGRY_EXIT START")
            self._start_clip("angry_exit", PetState.ANGRY_EXIT)

    def _tick_walk(self, elapsed):
        if not self.walk_session:
            return
        self.walk_frame_started_ms += elapsed
        frame_duration = max(1, int(self.walk_config.get("frame_duration_ms", 105)))
        screen = self.screen()
        if not screen:
            return
        area = screen.availableGeometry()
        margin = int(self.walk_config.get("screen_margin", 12))
        min_x = area.left() + margin
        max_x = area.right() - self.width() - margin
        previous_x = self.x()
        x, at_edge = self.movement.tick(elapsed, previous_x, min_x, max_x)
        moved = abs(x - previous_x)
        reached_walk_target = (
            self._walk_target_distance is not None
            and self.walk_session.distance_walked + moved >= self._walk_target_distance
        )
        if reached_walk_target and not at_edge:
            remaining = max(0.0, self._walk_target_distance - self.walk_session.distance_walked)
            x = previous_x + round(self.walk_session.direction.sign * remaining)
            x = max(min_x, min(max_x, x))
            moved = abs(x - previous_x)
            at_edge = False
        self.move(x, self.y())
        self.walk_session.add_distance(moved)
        if reached_walk_target and not at_edge:
            self._stop_walk("TARGET_DISTANCE_COMPLETE")
            return
        if at_edge:
            self._debug_print(f"WALK EDGE DETECTED\ndirection={self.walk_session.direction.value}")
            self._stop_walk("SCREEN_EDGE", turn_at_edge=True)
            return
        advanced = False
        while self.walk_session and self.walk_frame_started_ms >= frame_duration:
            self.walk_frame_started_ms -= frame_duration
            if self.walk_session.stop_reason == "TARGET_STEPS_COMPLETE":
                self._stop_walk("TARGET_COMPLETE")
            else:
                self._advance_walk_phase(present=False)
                advanced = True
        if advanced and self.walk_session:
            frame = self.walk_session.current_variant
            self.player.present_pixmap(self.assets.pixmap_path(frame), metadata=frame)

    def _consider_behavior(self):
        if self._paused_at is not None:
            return
        if self._context_menu_open or self.companion.flight or self.companion.pose or self._press_active:
            return
        if self._dragging or time.monotonic() < self._stable_resume_at:
            return
        if self.walk_session or self.turn_frames:
            return
        state = self.state_machine.current
        if self._auto_rest_until is not None:
            if time.monotonic() >= self._auto_rest_until:
                if (
                    state == PetState.SIT
                    and self._auto_rest == "sit"
                    and self.behavior.auto_behavior_enabled
                    and self.companion.data.energy < 18
                ):
                    self._start_request(PetState.SLEEP_ENTER, "low energy")
                    self._show_random_dialogue("sleep_seated", automatic=True)
                    return
                action = "stand" if self._auto_rest == "sit" else "wake"
                self._request_debug_action(action)
            return
        if state == PetState.ANGRY:
            return
        if state in {PetState.SIT_ENTER, PetState.SIT, PetState.SIT_EXIT}:
            return
        if self.player.current and self.player.current.name in {
            "blink",
            "sit_enter",
            "sleep_enter",
            "happy_enter",
            "angry_enter",
            "turn",
        }:
            return
        now = time.monotonic()
        walk_cfg = self.walk_config
        if (
            state == PetState.IDLE
            and self.behavior.auto_behavior_enabled
            and self.companion.data.energy < 18
            and now - self._last_activity > 12
        ):
            self._start_request(PetState.SLEEP_ENTER, "low energy")
            self._last_activity = now
            self._show_random_dialogue("sleep", automatic=True)
            return
        if self._auto_walk_activity_marker != self._last_activity:
            self._auto_walk_activity_marker = self._last_activity
            self._auto_walk_due_at = None
        walk_enabled = (
            walk_cfg.get("enabled", False)
            and self.behavior.auto_behavior_enabled
            and self.behavior.auto_walk_enabled
            and state == PetState.IDLE
        )
        if walk_enabled and now >= self.walk_cooldown_until:
            if self._auto_walk_due_at is None:
                idle_min, idle_max = sorted(
                    (float(walk_cfg.get("idle_delay_min", 10.0)), float(walk_cfg.get("idle_delay_max", 22.0)))
                )
                self._auto_walk_due_at = self._last_activity + self.behavior.rng.uniform(
                    max(0.0, idle_min), max(0.0, idle_max)
                )
            probability = max(0.0, min(1.0, float(walk_cfg.get("trigger_probability", 0.30))))
            if now >= self._auto_walk_due_at and self.behavior.rng.random() < probability:
                directions = [direction for direction in WalkDirection if self.walk_assets.walk_pool(direction)]
                if self.screen():
                    area = self.screen().availableGeometry()
                    room = {
                        WalkDirection.LEFT: self.x() - area.left(),
                        WalkDirection.RIGHT: area.right() - self.geometry().right(),
                    }
                    directions = [d for d in directions if room[d] > 55]
                    if len(directions) == 2 and min(room.values()) < 160:
                        directions = [max(directions, key=room.get)]
                if directions and self._request_walk(self.behavior.rng.choice(directions), automatic=True):
                    self.behavior.record_auto_walk(now)
                    self._last_activity = now
                    self._auto_walk_due_at = None
                    return
        else:
            self._auto_walk_due_at = None
        if now - self._last_activity < self._idle_wait:
            return
        # A sit/sleep draw used to reset idle time before the walk delay could elapse.
        if walk_enabled and self._auto_walk_due_at and now < self._auto_walk_due_at:
            return
        if state != PetState.IDLE or self.behavior.rng.random() > 0.18:
            return
        request = self.behavior.choose_idle_activity(state, allow_blink=False)
        if request:
            self._start_request(request.state, request.reason)
            self._last_activity = now
            self._idle_wait = 4.5 + self.behavior.rng.random() * 6

    def _start_request(self, target: PetState, reason: str):
        self._auto_rest = {PetState.SIT_ENTER: "sit", PetState.SLEEP_ENTER: "sleep"}.get(target)
        self._auto_rest_until = None
        if target == PetState.SLEEP_ENTER:
            self._pending_steps[:] = self.behavior.request_action(
                "sleep", current=self.state_machine.current, source=reason
            )
            self._run_next_step()
            return
        if target == PetState.WALK_LEFT:
            self._request_walk(WalkDirection.LEFT, automatic=True)
            return
        if target == PetState.WALK_RIGHT:
            self._request_walk(WalkDirection.RIGHT, automatic=True)
            return

        names = {
            PetState.BLINK: "blink",
            PetState.SIT_ENTER: "sit_enter",
            PetState.HAPPY_ENTER: "happy_enter",
            PetState.ANGRY_ENTER: "angry_enter",
        }

        if target in names:
            self._start_clip(names[target], target)
            return

    def _start_clip(self, clip_name: str, target: PetState, direction: int | None = None):

        self._interrupt_walk()

        if self.state_machine.current == PetState.IDLE and target != PetState.IDLE:
            self._cancel_blink_timer()
        if not self.state_machine.request_transition(target, f"play {clip_name}", force=True):
            return

        if direction is not None:
            self.movement.direction = direction

        self.player.play(clip_name)

    def _interrupt_walk(self):
        if self.walk_session or self._walk_debug_active:
            self._stop_walk("INTERRUPTED")
        elif self.turn_frames:
            self.turn_frames = []
            self.turn_name = None
            self.turn_target_direction = None
            self._walk_after_turn = None
            self.movement.stop()
            self.state_machine.request_transition(PetState.IDLE, "turn interrupted", force=True)
            self.player.play("idle")

    def _request_wake(self):
        """Start the existing sleep-exit clip once; later clicks are consumed."""
        if self.state_machine.current not in {PetState.SLEEP, PetState.SLEEP_ENTER}:
            return False
        self._pending_steps.clear()
        return self._request_debug_action("wake")

    def _start_sit_exit(self):
        if self._sit_exit_requested:
            return
        self._sit_exit_requested = True
        self.player.stop()
        self._debug_print("SIT_EXIT START")
        self._start_clip("sit_exit", PetState.SIT_EXIT)

    def _request_sit_stand(self, *, chat_reply=False):
        if self.state_machine.current not in {PetState.SIT, PetState.SIT_ENTER}:
            return
        self._pending_steps.clear()
        self._auto_rest = None
        self._auto_rest_until = None
        if self._sit_exit_requested:
            return
        self._debug_print("SIT CLICK -> STAND REQUEST")
        line = self._show_random_dialogue("stand", speak=not chat_reply)
        if self.state_machine.current == PetState.SIT_ENTER:
            self._start_sit_exit()
            return line
        current_frame = self.player.current_frame
        if current_frame in {6, 8}:
            self._debug_print("SIT EXIT PREPARE")
            self._debug_print(f"{current_frame:03d} -> 005")
            self._sit_exit_requested = True
            self.player.stop()
            self._set_scaled_pixmap(self.assets.pixmap("sit", 5))
            self._sit_prepare_timer.start(150)
        else:
            self._start_sit_exit()
        return line

    def _finish_sit_prepare(self):
        if (
            self._paused_at is not None
            or not self._sit_exit_requested
            or self.state_machine.current != PetState.SIT
        ):
            return
        self._sit_exit_requested = False
        self._start_sit_exit()

    def _grab_allowed(self):
        return (
            self._paused_at is None
            and not self._dragging
            and self.state_machine.current not in {PetState.STARTING, PetState.GRAB_ENTER, PetState.GRAB_HOLD}
        )

    def _begin_grab(self, global_pos=None):
        if self._paused_at is not None:
            return
        if not self.companion.data.options["gravity"]:
            return
        if not self._press_in_grab or self._grab_triggered or self._press_dragged:
            return
        elapsed_ms = (time.monotonic() - self._press_started_at) * 1000.0
        if global_pos is None and elapsed_ms < self.grab_hold_threshold_ms:
            self._long_press_timer.start(max(1, self.grab_hold_threshold_ms - round(elapsed_ms)))
            return
        if not self._grab_allowed():
            return
        cursor = global_pos if global_pos is not None else QCursor.pos()
        self._play_grab(cursor - self.pos())

    def _play_grab(self, anchor):
        """Both buttons use the same animated pickup, independent of release physics."""
        self._grab_triggered = True
        self._pending_steps.clear()
        self._long_press_timer.stop()
        self._sit_prepare_timer.stop()
        self._physics_timer.stop()
        self._sit_exit_requested = False
        self._press_in_sleep = False
        self._press_in_sit = False
        self._press_in_physics = False
        self._auto_rest = None
        self._auto_rest_until = None
        self._interrupt_walk()
        self._cancel_blink_timer()
        self._dragging = False
        self.state_machine.request_transition(PetState.GRAB_ENTER, "long press grab", force=True)
        self.player.play("grab_enter")
        self._grab_anchor_offset = anchor
        screen = self.screen() or QApplication.primaryScreen()
        self._grab_ground_y = floor_position(screen.availableGeometry(), self.height()) if screen else self.y()

    def _snap_position(self):
        self._ensure_on_screen()
        if not self.screen() or not self.companion.data.options["snap"]:
            return
        area = self.screen().availableGeometry()
        x, y = self.x(), self.y()
        for edge in (area.left(), area.right() + 1 - self.width()):
            if abs(x - edge) <= 36:
                x = edge
        for edge in (area.top(), area.bottom() + 1 - self.height()):
            if abs(y - edge) <= 36:
                y = edge
        self.move(x, y)

    def _start_drop(self):
        if self.state_machine.current not in {PetState.GRAB_ENTER, PetState.GRAB_HOLD}:
            return
        self._long_press_timer.stop()
        self._press_in_grab = False
        self._snap_position()
        self._fall_velocity = 0.0
        self._fall_y = float(self.y())
        self._fall_last_tick = time.monotonic()
        self.state_machine.request_transition(PetState.DROP_FALL, "release grab", force=True)
        self.player.play("drop_fall")
        self._physics_timer.start()

    def _tick_physics(self):
        if self._paused_at is not None:
            return
        if self.state_machine.current != PetState.DROP_FALL:
            self._physics_timer.stop()
            return
        now = time.monotonic()
        dt = min(0.05, max(0.0, now - self._fall_last_tick))
        self._fall_last_tick = now
        acceleration, speed_limit = 5468.75, 2000.0
        accelerating = min(dt, max(0.0, (speed_limit - self._fall_velocity) / acceleration))
        self._fall_y += self._fall_velocity * accelerating + 0.5 * acceleration * accelerating**2
        self._fall_velocity = min(self._fall_velocity + acceleration * accelerating, speed_limit)
        self._fall_y += self._fall_velocity * (dt - accelerating)
        next_y = round(self._fall_y)
        if next_y >= self._grab_ground_y:
            self.move(self.x(), self._grab_ground_y)
            self._physics_timer.stop()
            self.state_machine.request_transition(PetState.LAND_IMPACT, "landed", force=True)
            self.player.play("land_impact")
            self._show_random_dialogue("land")
        else:
            self.move(self.x(), next_y)

    def _past_drag_threshold(self, pos):
        delta = pos - self._press_global_pos
        return delta.x() * delta.x() + delta.y() * delta.y() > self._drag_threshold**2

    def _move_right_drag(self, pos):
        if not self._grab_triggered:
            if not self._past_drag_threshold(pos) or not self._grab_allowed():
                return
            # A plain right click must leave sleep, flight and other poses untouched.
            # Ending a flight can move the window. Keep the original cursor anchor.
            self._suppress_drag_menu = True
            self.companion.end_flight()
            self.companion.end_pose()
            self._tap_count = self._last_tap_ms = 0
            self._play_grab(self._drag_offset)
        self.move(pos - self._grab_anchor_offset)

    def _finish_right_drag(self, pos=None):
        if not self._right_pressed:
            return
        if pos is not None:
            # A quick flick can be delivered with no intermediate mouse moves.
            self._move_right_drag(pos)
        self._right_pressed = self._press_active = False
        self._press_in_grab = False
        if not self._grab_triggered:
            return
        self._grab_triggered = False
        self._physics_timer.stop()
        self._fall_velocity = 0.0
        self._ensure_on_screen()
        self._last_activity = time.monotonic()
        self._stable_resume_at = self._last_activity + 3.2
        self._auto_walk_due_at = None
        self.state_machine.request_transition(PetState.IDLE, "right drag placed", force=True)
        self.player.play("idle")
        self._schedule_blink()
        self._queue_window_memory_save()
        if pos is not None:
            self._show_random_dialogue("move")

    def mousePressEvent(self, event):
        if event.button() == Qt.MiddleButton:
            self.companion.open()
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            # The first pressed button owns the drag until release. Windows
            # sends the mouse context-menu event separately after button-up.
            if self._press_active:
                self._suppress_drag_menu = True
            else:
                self._suppress_drag_menu = False
                if self._paused_at is None:
                    self._right_pressed = self._press_active = True
                    self._press_global_pos = event.globalPosition().toPoint()
                    self._drag_offset = self._press_global_pos - self.pos()
                    self._grab_triggered = False
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            if self._right_pressed:
                self._ignore_left_release = True
                event.accept()
                return
            if self._paused_at is not None:
                event.accept()
                return
            self.companion.end_flight()
            self.companion.end_pose()
            self._ignore_left_release = False
            self._press_active = True
            self._drag_offset = event.globalPosition().toPoint() - self.pos()
            self._press_global_pos = event.globalPosition().toPoint()
            self._press_moved = False
            self._press_dragged = False
            self._press_in_sleep = False
            self._press_in_physics = False
            self._grab_triggered = False
            self._press_started_at = time.monotonic()
            if self.state_machine.current in {PetState.SLEEP, PetState.SLEEP_ENTER, PetState.SLEEP_EXIT}:
                self._press_in_sleep = True
                self._tap_count = 0
                if self.state_machine.current in {PetState.SLEEP, PetState.SLEEP_ENTER}:
                    self._on_pet_action("wake")
                if self._grab_allowed():
                    self._press_in_grab = True
                    self._long_press_timer.start(self.grab_hold_threshold_ms)
                event.accept()
                return
            if self.state_machine.current in {
                PetState.DROP_FALL,
                PetState.LAND_IMPACT,
                PetState.FALLEN,
                PetState.GET_UP,
            }:
                self._press_in_physics = True
                self._tap_count = 0
                if self._grab_allowed():
                    self._press_in_grab = True
                    self._long_press_timer.start(self.grab_hold_threshold_ms)
                event.accept()
                return
            if self.state_machine.current in {PetState.GRAB_ENTER, PetState.GRAB_HOLD}:
                self._press_in_grab = True
                event.accept()
                return
            now = round(time.monotonic() * 1000)
            if now - self._last_tap_ms < 420:
                self._tap_count += 1
            else:
                self._tap_count = 1
            self._last_tap_ms = now
            self._start_drag_global = event.globalPosition().toPoint()
            if self._grab_allowed():
                self._press_in_grab = True
                self._long_press_timer.start(self.grab_hold_threshold_ms)
            if self.state_machine.current in {PetState.SIT, PetState.SIT_ENTER}:
                self._press_in_sit = True
                self._dragging = False
            else:
                self._press_in_sit = False
                self._dragging = False
            event.accept()
        else:
            super().mousePressEvent(event)

    def contextMenuEvent(self, event):
        if event.reason() == QContextMenuEvent.Reason.Mouse and self._suppress_drag_menu:
            event.accept()
            return
        self._debug_print("CONTEXT MENU EVENT")
        self._debug_print("PET CONTEXT MENU OPEN")
        menu = self._create_pet_context_menu()
        self.context_menu = menu
        self._context_menu_open = True
        try:
            menu.exec(event.globalPos())
        finally:
            self._context_menu_open = False
            self._debug_print("PET CONTEXT MENU CLOSE")
            self.context_menu = None
            menu.deleteLater()

    def mouseMoveEvent(self, event):
        if self._right_pressed:
            if event.buttons() & Qt.MouseButton.RightButton:
                self._move_right_drag(event.globalPosition().toPoint())
            else:
                self._finish_right_drag()
            event.accept()
            return
        if not event.buttons():
            self.companion.stroke_hat(event.position())
            return
        if self._paused_at is not None:
            event.accept()
            return

        if (
            self.state_machine.current in {PetState.GRAB_ENTER, PetState.GRAB_HOLD}
            and event.buttons() & Qt.MouseButton.LeftButton
        ):
            self.move(event.globalPosition().toPoint() - self._grab_anchor_offset)
            event.accept()
            return

        if self._press_active and not self._dragging and event.buttons() & Qt.MouseButton.LeftButton:
            global_pos = event.globalPosition().toPoint()
            if self._past_drag_threshold(global_pos):
                self._begin_grab(self._press_global_pos)
                if self.state_machine.current in {PetState.GRAB_ENTER, PetState.GRAB_HOLD}:
                    self.move(global_pos - self._grab_anchor_offset)
                    event.accept()
                    return
                self._begin_direct_drag()

        if self._dragging and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)

            event.accept()

    def _begin_direct_drag(self):
        self._long_press_timer.stop()
        self._sit_prepare_timer.stop()
        self._physics_timer.stop()
        self._sit_exit_requested = False
        self._press_in_grab = False
        self._press_in_sit = False
        self._press_in_sleep = False
        self._press_in_physics = False
        self._press_dragged = True
        self._press_moved = True
        self._dragging = True
        self._pending_steps.clear()
        self._auto_rest = None
        self._auto_rest_until = None
        self._interrupt_walk()
        self._cancel_blink_timer()
        self._stable_resume_at = time.monotonic() + 3.2
        self.state_machine.request_transition(PetState.DRAGGING, "mouse drag", force=True)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            self._finish_right_drag(event.globalPosition().toPoint())
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            if self._right_pressed:
                self._ignore_left_release = False
                event.accept()
                return
            if self._paused_at is not None:
                self._ignore_left_release = True
                event.accept()
                return
            if self._ignore_left_release:
                self._ignore_left_release = False
                self._press_active = False
                event.accept()
                return
            if self.state_machine.current in {PetState.GRAB_ENTER, PetState.GRAB_HOLD}:
                self._press_active = False
                screen = (
                    QApplication.screenAt(self.frameGeometry().center())
                    or self.screen()
                    or QApplication.primaryScreen()
                )
                if screen:
                    self._grab_ground_y = floor_position(screen.availableGeometry(), self.height())
                self._start_drop()
                event.accept()
                return
            if self._press_active and not self._dragging:
                global_pos = event.globalPosition().toPoint()
                if self._past_drag_threshold(global_pos):
                    self._begin_grab(self._press_global_pos)
                    if self.state_machine.current in {PetState.GRAB_ENTER, PetState.GRAB_HOLD}:
                        self.move(global_pos - self._grab_anchor_offset)
                        self._press_active = False
                        self._start_drop()
                        event.accept()
                        return
                    self._begin_direct_drag()
                    self.move(global_pos - self._drag_offset)
            self._press_active = False
            self._long_press_timer.stop()
            elapsed_ms = (time.monotonic() - self._press_started_at) * 1000.0 if self._press_started_at else 0.0
            if (
                self._press_in_grab
                and not self._grab_triggered
                and not self._press_dragged
                and elapsed_ms >= self.grab_hold_threshold_ms
            ):
                self._begin_grab()
                if self.state_machine.current in {PetState.GRAB_ENTER, PetState.GRAB_HOLD}:
                    self._start_drop()
                    event.accept()
                    return
            self._press_in_grab = False
            if self._press_in_physics:
                self._press_in_physics = False
                self._tap_count = 0
                event.accept()
                return
            if self._press_in_sleep:
                self._press_in_sleep = False
                self._dragging = False
                self._press_moved = False
                self._tap_count = 0
                event.accept()
                return
            was_sit_press = self._press_in_sit
            was_moved = self._press_moved
            self._dragging = False
            self._press_in_sit = False
            self._press_moved = False
            if was_sit_press and not was_moved:
                self._tap_count = 0
                self._request_sit_stand()
                event.accept()
                return
            if self._press_dragged or was_moved:
                self._tap_count = 0
                self._auto_rest = None
                self._auto_rest_until = None
                self._snap_position()
                self.state_machine.request_transition(PetState.IDLE, "drag released", force=True)
                self.player.play("idle")
                self._schedule_blink()
                self._last_activity = time.monotonic()
                self._show_random_dialogue("move")
                event.accept()
                return
            if elapsed_ms >= self.grab_hold_threshold_ms:
                self._tap_count = 0
                event.accept()
                return
            self._pending_steps.clear()
            self._last_activity = time.monotonic()
            double_tap = self._tap_count >= 2
            request = self.behavior.on_double_tap() if double_tap else self.behavior.on_tap()
            if request.state == PetState.ANGRY_ENTER:
                if self.state_machine.current not in {PetState.ANGRY_ENTER, PetState.ANGRY}:
                    self._start_clip("angry_enter", PetState.ANGRY_ENTER)
                else:
                    self.behavior.extend_angry(time.monotonic())
            elif self.state_machine.current not in {
                PetState.HAPPY_ENTER,
                PetState.HAPPY,
                PetState.ANGRY_ENTER,
                PetState.ANGRY,
            }:
                self._start_clip("happy_enter", PetState.HAPPY_ENTER)
            if request.state != PetState.ANGRY_ENTER:
                self.companion.pat(event.position())
            if self.state_machine.current in (PetState.ANGRY_ENTER, PetState.ANGRY):
                self._show_random_dialogue("angry")
            else:
                x = event.position().x() / max(1, self.width())
                y = event.position().y() / max(1, self.height())
                self._show_random_dialogue("hat" if HeadStroke.on_hat(x, y) else "tap")
            if double_tap:
                self._tap_count = 0
            self._press_started_at = 0.0
            self._press_dragged = False
            self._grab_triggered = False
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def closeEvent(self, event):
        if hasattr(self, "companion"):
            c = self.companion
            if not c.closing and not c.flush():
                answer = QMessageBox.warning(
                    c.panel or self,
                    "手帐尚未保存",
                    "未能保存最新进度。选择“取消”可返回设置导出手帐，选择“放弃”将直接退出。",
                    QMessageBox.Cancel | QMessageBox.Discard,
                    QMessageBox.Cancel,
                )
                if answer != QMessageBox.Discard:
                    event.ignore()
                    c.open(7)
                    return
            c.shutdown()

        if hasattr(self, "_window_memory_timer"):
            self._window_memory_timer.stop()
            self._save_window_memory()

        if hasattr(self, "clock"):
            self.clock.stop()

        if hasattr(self, "behavior_timer"):
            self.behavior_timer.stop()
        if hasattr(self, "_long_press_timer"):
            self._long_press_timer.stop()
        if hasattr(self, "_physics_timer"):
            self._physics_timer.stop()
        if hasattr(self, "_blink_timer"):
            self._blink_timer.stop()
        if hasattr(self, "_sit_prepare_timer"):
            self._sit_prepare_timer.stop()
        if hasattr(self, "_walk_debug_timer"):
            self._walk_debug_timer.stop()
        if hasattr(self, "_bubble_timer"):
            self._bubble_timer.stop()
        if hasattr(self, "_tray_watchdog"):
            self._tray_watchdog.stop()
        if hasattr(self, "_asset_warmup_timer"):
            self._asset_warmup_timer.stop()
        if hasattr(self, "_focus_ui_timer"):
            self._focus_ui_timer.stop()

        if hasattr(self, "tray"):
            self.tray.hide()

        self.closed.emit()

        event.accept()
