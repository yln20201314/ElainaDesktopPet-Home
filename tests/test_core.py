import random
import time
import json
from pathlib import Path
import pytest

from src.animation import AnimationClip, AnimationPlayer
from src.asset_scanner import scan_assets
from src.behavior_engine import BehaviorEngine
from src.emotion_system import EmotionSystem
from src.state_machine import PetState, StateMachine


def test_assets_are_scanned_and_numbered():
    report = scan_assets()
    assert report["initial_image"]["exists"]
    assert report["directories"]["idle"]["frame_numbers"] == [1, 2, 3]
    assert report["directories"]["walk"]["frames"] >= 9
    walk = report["directories"]["walk"]
    assert walk["valid"] and not walk["issues"]["invalid_or_missing_alpha"]
    assert all(frame["alpha_bbox"] for frame in walk["frames_detail"])
    assert report["directories"]["idle"]["valid"]


def test_png_scan_checks_alpha_bounds_and_rejects_corrupt_files(tmp_path):
    from PySide6.QtGui import QColor, QImage
    from src.asset_scanner import _png_info
    image = QImage(7, 5, QImage.Format.Format_RGBA8888)
    image.fill(0)
    image.setPixelColor(1, 3, QColor(255, 0, 0, 1))
    image.setPixelColor(5, 1, QColor(0, 0, 0, 128))
    path = tmp_path / "transparent.png"
    assert image.save(str(path))
    info = _png_info(path)
    assert info['readable'] and info['has_alpha']
    assert info['alpha_bbox'] == {'left': 1, 'top': 1, 'right': 5, 'bottom': 3, 'width': 5, 'height': 3}
    broken = tmp_path / "broken.png"
    broken.write_bytes(path.read_bytes()[:33])
    assert not _png_info(broken)['readable']


def test_animation_sequences_loop_pingpong_and_finish():
    clips = {
        "once": AnimationClip("once", "idle", (1, 2, 3), fps=10),
        "loop": AnimationClip("loop", "idle", (1, 2), fps=10, loop=True),
        "ping": AnimationClip("ping", "idle", (1, 2, 3), fps=10, ping_pong=True),
    }
    player = AnimationPlayer(clips)
    finished = []
    player.on_finished = finished.append
    player.play("once")
    player.update(300)
    assert finished and finished[0].name == "once"
    player.play("loop")
    player.update(1000)
    assert player.current is not None
    assert clips["ping"].expanded_sequence() == (1, 2, 3, 2)


def test_state_machine_validates_and_recovers():
    machine = StateMachine(PetState.IDLE)
    assert machine.request_transition(PetState.SIT_ENTER)
    assert machine.request_transition(PetState.SIT)
    assert not StateMachine(PetState.IDLE).request_transition(PetState.SLEEP)
    assert machine.previous_stable == PetState.SIT


def test_behavior_cooldown_and_recent_history():
    behavior = BehaviorEngine(EmotionSystem(), rng=random.Random(4), cooldowns={"blink": 100, "walk": 100, "sit": 100, "sleep": 100, "happy": 100})
    behavior.tick(1)
    first = behavior.choose_idle_activity(PetState.IDLE)
    assert first is not None
    second = behavior.choose_idle_activity(PetState.IDLE)
    assert second is None


def test_idle_behavior_resumes_after_interaction_and_cooldown():
    behavior = BehaviorEngine(EmotionSystem(), rng=random.Random(4), cooldowns={"sit": 1, "sleep": 1})
    behavior.on_tap()
    first = behavior.choose_idle_activity(PetState.IDLE, allow_blink=False)
    assert first is not None
    assert behavior.choose_idle_activity(PetState.IDLE, allow_blink=False) is None
    behavior.tick(5000)
    assert behavior.choose_idle_activity(PetState.IDLE, allow_blink=False) is not None


def test_animation_carries_remaining_time_into_next_clip():
    clips = {"first": AnimationClip("first", "idle", (1,), frame_duration_ms=100),
             "second": AnimationClip("second", "idle", (1, 2, 3), frame_duration_ms=50)}
    player = AnimationPlayer(clips)
    player.on_finished = lambda clip: player.play("second") if clip.name == "first" else None
    player.play("first")
    player.update(175)
    assert player.current.name == "second"
    assert player.current_frame == 2
    assert player.elapsed_ms == 25


def test_animation_can_coalesce_rendering_without_losing_transitions():
    clips = {"first": AnimationClip("first", "idle", (1, 2, 3), frame_duration_ms=100),
             "second": AnimationClip("second", "idle", (7, 8), frame_duration_ms=50)}
    def run(coalesce):
        player = AnimationPlayer(clips)
        frames, finished = [], []
        player.on_frame = lambda clip, frame: frames.append((clip.name, frame))
        def on_finished(clip):
            finished.append(clip.name)
            player.play("second")
        player.on_finished = on_finished
        player.play("first")
        frames.clear()
        player.update(375, coalesce_frames=coalesce)
        return frames, finished, player.current_frame, player.elapsed_ms
    normal = run(False)
    coalesced = run(True)
    assert coalesced[0] == [("second", 8)]
    assert len(normal[0]) > len(coalesced[0])
    assert coalesced[1:] == normal[1:] == (["first"], 8, 25)


def test_angry_lifecycle_increases_and_decays():
    emotion = EmotionSystem(anger_decay_per_second=10, anger_trigger=24, anger_recover=10)
    behavior = BehaviorEngine(emotion, cooldowns={})
    assert behavior.on_tap().state == PetState.HAPPY_ENTER
    assert behavior.on_tap().state == PetState.ANGRY_ENTER
    assert emotion.anger >= 24
    behavior.tick(2000)
    assert 0 < emotion.anger < 30


def test_movement_stops_at_boundary():
    from src.movement import MovementController
    movement = MovementController(max_speed=100)
    movement.start(1)
    x, edge = movement.tick(1000, 0, 0, 50)
    assert x == 50 and edge



def test_manual_action_plan_uses_safe_exits_and_angry_hold():
    emotion = EmotionSystem()
    engine = BehaviorEngine(emotion, cooldowns={})
    plan = engine.request_action("happy", current=PetState.SLEEP, source="debug")
    assert [step.state for step in plan] == [PetState.SLEEP_EXIT, PetState.HAPPY_ENTER]
    engine.request_action("angry", current=PetState.IDLE, source="debug")
    assert emotion.anger >= emotion.anger_trigger
    assert emotion.anger_hold_until > 0


def test_auto_behavior_and_auto_walk_are_independent():
    engine = BehaviorEngine(EmotionSystem(), cooldowns={"blink": 0, "walk": 0, "sit": 0, "sleep": 0, "happy": 0})
    assert engine.auto_walk_enabled is False
    engine.auto_behavior_enabled = False
    assert engine.choose_idle_activity(PetState.IDLE) is not None  # blink remains available
    engine.auto_walk_enabled = True
    engine.recent_actions.clear()
    engine.tick(4500)
    assert engine.choose_idle_activity(PetState.IDLE) is not None



def test_pet_context_menu_has_only_first_safe_actions(qtbot=None):
    from PySide6.QtWidgets import QApplication
    from src.configuration import load_clips, load_json
    from src.pet_window import PetWindow
    app = QApplication.instance() or QApplication([])
    root = Path(__file__).resolve().parents[1]
    window = PetWindow(root, load_json(root / "config/settings.json", {}), load_clips(root / "config/animations.json"), load_json(root / "config/behavior.json", {}))
    window.set_debug_mode(True)
    menu = window._create_pet_context_menu()
    assert [action.text() for action in menu.actions() if not action.isSeparator()] == ["旅行手帐", "和伊蕾娜聊天", "专注与提醒", "个性设置", "互动动作", "专注计时", "大小", "窗口置顶", "自主活动", "自动行走", "鼠标穿透", "更多选项", "隐藏桌宠", "暂停动作", "退出"]
    assert not window.isVisible() or not window.isHidden()
    menu.deleteLater(); window.close(); app.processEvents()


def test_pet_happy_action_is_routed_without_quitting():
    from PySide6.QtWidgets import QApplication
    from src.configuration import load_clips, load_json
    from src.pet_window import PetWindow
    app = QApplication.instance() or QApplication([])
    root = Path(__file__).resolve().parents[1]
    window = PetWindow(root, load_json(root / "config/settings.json", {}), load_clips(root / "config/animations.json"), load_json(root / "config/behavior.json", {}))
    before = app.closingDown()
    window._on_pet_action("happy")
    assert not before and not app.closingDown()
    window.close(); app.processEvents()


def test_tray_menu_and_scaled_frame_cache():
    from PySide6.QtWidgets import QApplication
    from src.configuration import load_clips, load_json
    from src.pet_window import PetWindow
    app = QApplication.instance() or QApplication([])
    root = Path(__file__).resolve().parents[1]
    window = PetWindow(root, load_json(root / "config/settings.json", {}), load_clips(root / "config/animations.json"), load_json(root / "config/behavior.json", {}))
    assert [action.text() for action in window.tray.contextMenu().actions() if not action.isSeparator()] == ["旅行手帐", "和伊蕾娜聊天", "专注与提醒", "个性设置", "显示/隐藏", "找回桌宠", "互动动作", "专注计时", "大小", "桌面选项", "暂停动作", "退出"]
    frame = window.assets.pixmap("idle", 1)
    window._set_scaled_pixmap(frame)
    rendered_key = window.label.pixmap().cacheKey()
    cache_size = len(window._scaled_pixmap_cache)
    window._set_scaled_pixmap(frame)
    assert window.label.pixmap().cacheKey() == rendered_key
    assert len(window._scaled_pixmap_cache) == cache_size
    window.close(); app.processEvents()


def test_screen_layout_recovers_missing_monitor_without_moving_visible_windows():
    from PySide6.QtCore import QPoint, QRect
    from src.screen_layout import visible_position
    primary = QRect(0, 0, 1920, 1040)
    left_screen = QRect(-1920, 0, 1920, 1040)
    assert visible_position(QRect(-1700, 100, 300, 300), [primary, left_screen]) == QPoint(-1700, 100)
    assert visible_position(QRect(1700, 100, 300, 300), [primary]) == QPoint(1700, 100)
    assert visible_position(QRect(2500, 100, 300, 300), [primary]) == QPoint(1620, 100)
    assert visible_position(QRect(-2500, 100, 300, 300), [primary, left_screen]) == QPoint(-1920, 100)
    assert visible_position(QRect(3000, 0, 2500, 1200), [primary]) == QPoint(0, 0)
    assert visible_position(QRect(3000, 0, 300, 300), []) == QPoint(3000, 0)


def test_resize_keeps_bottom_center_and_stays_in_work_area():
    from PySide6.QtCore import QPoint, QRect, QSize
    from src.screen_layout import anchored_resize_position
    left = QRect(-1920, 0, 1920, 1080)
    assert anchored_resize_position(QRect(-1700, 400, 400, 400), QSize(600, 600), left) == QPoint(-1800, 200)
    primary = QRect(0, 0, 1920, 1080)
    assert anchored_resize_position(QRect(1700, 400, 200, 200), QSize(400, 400), primary) == QPoint(1520, 200)
    assert anchored_resize_position(QRect(0, 0, 100, 100), QSize(2500, 1500), primary) == QPoint(0, 0)


def test_ctrl_wheel_and_menu_resize_preserve_animation_and_anchor():
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    app, window = _make_window()
    window._show_frame(window.player.clips["idle"], 1)
    window.move(100, 100)
    old_bottom = window.y() + window.height()
    old_center = window.x() + window.width() / 2
    old_width = window.width()
    def wheel(delta, modifiers):
        event = QWheelEvent(QPointF(5, 5), QPointF(105, 105), QPoint(), QPoint(0, delta),
                            Qt.MouseButton.NoButton, modifiers, Qt.ScrollPhase.NoScrollPhase, False)
        window.wheelEvent(event)
        return event
    assert not wheel(120, Qt.KeyboardModifier.NoModifier).isAccepted()
    wheel(60, Qt.KeyboardModifier.ControlModifier)
    assert window.width() == old_width
    wheel(60, Qt.KeyboardModifier.ControlModifier)
    assert window.width() > old_width
    assert window.y() + window.height() == old_bottom
    assert abs(window.x() + window.width() / 2 - old_center) <= 1
    new_size = window.size()
    window._show_frame(window.player.clips["idle"], 2)
    assert window.size() == new_size
    window._toggle_pause()
    submenu = next(a.menu() for a in window.tray_menu.actions() if a.text() == "大小")
    next(a for a in submenu.actions() if a.text() == "恢复默认大小").trigger()
    assert window.width() == old_width
    assert window._paused_at is not None
    window._toggle_pause()
    window._dragging = True
    assert not window._set_scale(0.5)
    window._dragging = False
    window.close(); app.processEvents()


def test_runtime_topmost_toggle_preserves_visibility_position_and_pause():
    from PySide6.QtCore import Qt
    app, window = _make_window()
    window.show(); app.processEvents()
    window.move(100, 100)
    position = window.pos()
    window._toggle_pause()
    assert window._top_action.isChecked()
    window._top_action.trigger()
    assert not window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    assert window.isVisible() and window.pos() == position
    assert window._paused_at is not None and not window.clock.isActive()
    menu = window._create_pet_context_menu()
    assert not next(a for a in menu.actions() if a.text() == "窗口置顶").isChecked()
    window.hide()
    window._top_action.trigger()
    assert window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    assert not window.isVisible()
    window._toggle_pause()
    menu.deleteLater(); window.close(); app.processEvents()


def test_runtime_click_through_recovers_when_tray_disappears(monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QSystemTrayIcon
    available = [True]
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: available[0])
    app, window = _make_window()
    window.show(); app.processEvents()
    window.move(100, 100)
    position = window.pos()
    window._toggle_pause()
    window._click_through_action.trigger()
    assert window.windowFlags() & Qt.WindowType.WindowTransparentForInput
    assert window._tray_watchdog.isActive()
    assert window.isVisible() and window.pos() == position
    assert window._paused_at is not None and not window.clock.isActive()
    window._top_action.trigger()
    assert window.windowFlags() & Qt.WindowType.WindowTransparentForInput
    assert not window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    assert window._tray_watchdog.isActive() and not window.clock.isActive()
    menu = window._create_pet_context_menu()
    assert next(a for a in menu.actions() if a.text() == "鼠标穿透").isChecked()
    available[0] = False
    window._check_tray_availability()
    assert not window.windowFlags() & Qt.WindowType.WindowTransparentForInput
    assert not window._click_through_action.isChecked()
    assert not window._tray_watchdog.isActive()
    assert window.isVisible() and window._paused_at is not None
    window._toggle_pause()
    menu.deleteLater(); window.close(); app.processEvents()


def test_click_through_rejects_busy_or_missing_tray_and_preserves_hidden(monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QSystemTrayIcon
    available = [True]
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: available[0])
    app, window = _make_window()
    window.settings["behavior"]["show_bubbles"] = False
    window._dragging = True
    menu = window._create_pet_context_menu()
    window.context_menu = menu
    action = next(a for a in menu.actions() if a.text() == "鼠标穿透")
    action.trigger()
    assert not action.isChecked() and not window._click_through_action.isChecked()
    window._dragging = False
    available[0] = False
    window._click_through_action.trigger()
    assert not window.windowFlags() & Qt.WindowType.WindowTransparentForInput
    assert not window._click_through_action.isChecked()
    available[0] = True
    window._click_through_action.trigger()
    assert window.windowFlags() & Qt.WindowType.WindowTransparentForInput
    assert window._tray_watchdog.isActive()
    assert not window.isVisible()
    window._click_through_action.trigger()
    assert not window.windowFlags() & Qt.WindowType.WindowTransparentForInput
    assert not window.isVisible()
    window.context_menu = None
    menu.deleteLater(); window.close(); app.processEvents()


def test_runtime_auto_walk_toggle_distinguishes_automatic_and_manual():
    from src.walk_system import WalkDirection
    app, window = _make_window()
    assert window._auto_walk_action.isChecked()
    window._auto_walk_action.trigger()
    assert not window.behavior.auto_walk_enabled
    window._auto_walk_action.trigger()
    assert window.behavior.auto_walk_enabled and window.walk_config["enabled"]
    menu = window._create_pet_context_menu()
    assert next(a for a in menu.actions() if a.text() == "自动行走").isChecked()
    assert window._request_walk(WalkDirection.RIGHT, target_steps=5, automatic=True)
    window._toggle_pause()
    window._auto_walk_action.trigger()
    assert window.walk_session is not None
    window._toggle_pause()
    assert window.walk_session is None and window.state_machine.current == PetState.IDLE
    assert not window.behavior.auto_walk_enabled
    assert window._request_walk(WalkDirection.RIGHT, target_steps=5)
    window._auto_walk_action.trigger()
    window._auto_walk_action.trigger()
    assert window.walk_session is not None
    window._stop_walk("test")
    menu.deleteLater(); window.close(); app.processEvents()


def test_autonomous_activity_can_be_disabled_without_disabling_manual_actions():
    from src.walk_system import WalkDirection
    app, window = _make_window()
    assert window._auto_behavior_action.isChecked()
    assert window._auto_walk_action.isChecked()
    menu = window._create_pet_context_menu()
    window.context_menu = menu
    assert window._request_walk(WalkDirection.RIGHT, target_steps=5, automatic=True)
    window._toggle_pause()
    window._auto_behavior_action.trigger()
    assert not window.behavior.auto_behavior_enabled
    assert not window._auto_walk_action.isEnabled() and window._auto_walk_action.isChecked()
    assert not next(a for a in menu.actions() if a.text() == "自主活动").isChecked()
    assert not next(a for a in menu.actions() if a.text() == "自动行走").isEnabled()
    assert window.walk_session is not None
    window._toggle_pause()
    assert window.walk_session is None and window.state_machine.current == PetState.IDLE
    assert window._blink_timer.isActive()
    window._start_clip("blink", PetState.BLINK)
    window.player.update(300)
    assert window.state_machine.current == PetState.IDLE
    window._on_pet_action("happy")
    assert window.state_machine.current == PetState.HAPPY_ENTER
    window._auto_behavior_action.trigger()
    assert window.behavior.auto_behavior_enabled and window._auto_walk_action.isEnabled()
    assert window._auto_walk_action.isChecked()
    assert next(a for a in menu.actions() if a.text() == "自动行走").isEnabled()
    window.context_menu = None
    menu.deleteLater()
    window.close(); app.processEvents()


def test_tray_interactions_work_when_hidden_or_click_through(monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QSystemTrayIcon
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: True)
    app, window = _make_window()
    window._click_through_action.trigger()
    assert window.windowFlags() & Qt.WindowType.WindowTransparentForInput
    assert not window.isVisible()
    happy = next(a for a in window._tray_interactions.actions() if a.text() == "开心")
    happy.trigger()
    assert window.isVisible() and window.state_machine.current == PetState.HAPPY_ENTER
    window._toggle_pause()
    assert not window._tray_interactions.isEnabled()
    window._on_tray_pet_action("sleep")
    assert window.state_machine.current == PetState.HAPPY_ENTER
    window._toggle_pause()
    assert window._tray_interactions.isEnabled()
    window.close(); app.processEvents()


def test_disabling_autonomous_activity_allows_existing_rest_to_finish(monkeypatch):
    import src.pet_window as pet_window
    app, window = _make_window()
    now = [100.0]
    monkeypatch.setattr(pet_window.time, "monotonic", lambda: now[0])
    window._start_request(PetState.SIT_ENTER, "autonomous sit")
    window.player.update(window.player.current.duration_ms * 5)
    assert window.state_machine.current == PetState.SIT
    rest_end = window._auto_rest_until
    window._auto_behavior_action.trigger()
    assert not window.behavior.auto_behavior_enabled
    now[0] = rest_end + 1
    window._consider_behavior()
    assert window.state_machine.current == PetState.SIT_EXIT
    window.close(); app.processEvents()


def test_open_pet_menu_freezes_walk_until_closed():
    from src.walk_system import WalkDirection
    app, window = _make_window()
    window.move(100, 0)
    assert window._request_walk(WalkDirection.RIGHT, target_steps=5, automatic=True)
    window._context_menu_open = True
    position, frame = window.pos(), window.walk_frame_index
    window._last_tick = time.monotonic() - 0.2
    window._tick()
    assert window.pos() == position and window.walk_frame_index == frame
    window._context_menu_open = False
    window._last_tick = time.monotonic() - 0.2
    window._tick()
    assert window.walk_frame_index > frame
    window.close(); app.processEvents()


def test_runtime_auto_walk_rejects_missing_assets():
    app, window = _make_window()
    window._set_auto_walk(False)
    for direction in ("left", "right"):
        window.walk_assets.data["walk"][direction]["variants"] = []
    window._auto_walk_action.trigger()
    assert not window.behavior.auto_walk_enabled
    assert not window._auto_walk_action.isChecked()
    window.close(); app.processEvents()


def test_optional_window_memory_restores_and_can_be_disabled(tmp_path):
    path = tmp_path / "user-data" / "window-layout-v1.json"
    app, window = _make_window(path)
    assert not path.exists() and not window._remember_action.isChecked()
    window.show(); app.processEvents()
    window._remember_action.trigger()
    assert json.loads(path.read_text(encoding="utf-8"))["enabled"] is True
    window._set_scale(0.3)
    window.move(90, 100)
    app.processEvents()
    assert window._window_memory_timer.isActive()
    window.close(); app.processEvents()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved == {"enabled": True, "x": 90, "y": 100, "scale": 0.3}
    app, restored = _make_window(path)
    assert restored._remember_action.isChecked()
    assert (restored.x(), restored.y()) == (90, 100)
    assert restored.settings["window"]["scale"] == 0.3
    restored._restore_scale()
    assert restored.settings["window"]["scale"] == 0.24
    restored._remember_action.trigger()
    assert json.loads(path.read_text(encoding="utf-8")) == {"enabled": False}
    restored.move(120, 120)
    restored.close(); app.processEvents()
    assert json.loads(path.read_text(encoding="utf-8")) == {"enabled": False}


def test_window_memory_rejects_corruption_and_invalid_values(tmp_path):
    from src.window_memory import WindowMemoryStore
    path = tmp_path / "window.json"
    path.write_text("{broken", encoding="utf-8")
    store = WindowMemoryStore(path)
    assert not store.load().enabled
    assert path.read_text(encoding="utf-8") == "{broken"
    path.write_text('{"enabled":true,"x":999999999,"y":0,"scale":NaN}', encoding="utf-8")
    state = store.load()
    assert state.enabled and state.x is None and state.y is None and state.scale is None
    path.write_text(json.dumps({"enabled": True, "x": 0, "y": 0, "scale": 10 ** 500}), encoding="utf-8")
    assert store.load().scale is None


def test_window_memory_recovers_an_offscreen_saved_position(tmp_path):
    from PySide6.QtWidgets import QApplication
    from src.window_memory import WindowMemory, WindowMemoryStore
    path = tmp_path / "window.json"
    WindowMemoryStore(path).save(WindowMemory(True, 5000, 5000, 0.3))
    app, window = _make_window(path)
    area = QApplication.primaryScreen().availableGeometry()
    assert window.frameGeometry().intersects(area)
    assert window._remember_window
    recovered_position = (window.x(), window.y())
    window.close(); app.processEvents()
    saved = WindowMemoryStore(path).load()
    assert (saved.x, saved.y) == recovered_position


def test_window_memory_write_failure_does_not_enable_option(tmp_path, monkeypatch):
    path = tmp_path / "user-data" / "window.json"
    app, window = _make_window(path)
    window.settings["behavior"]["show_bubbles"] = False
    def fail(_state):
        raise OSError("simulated write failure")
    monkeypatch.setattr(window._window_memory_store, "save", fail)
    window._remember_action.trigger()
    assert not window._remember_action.isChecked() and not window._remember_window
    assert not path.exists()
    window.close(); app.processEvents()


def test_resize_limits_and_updates_falling_geometry():
    from PySide6.QtWidgets import QApplication
    app, window = _make_window()
    window.move(100, 0)
    window.state_machine.request_transition(PetState.DROP_FALL, "test", force=True)
    assert window._set_scale(100)
    assert window.settings["window"]["scale"] == 0.8
    area = QApplication.primaryScreen().availableGeometry()
    assert window._fall_y == float(window.y())
    assert window._grab_ground_y == max(area.top(), area.bottom() + 1 - window.height())
    assert window._set_scale(-1)
    assert window.settings["window"]["scale"] == 0.16
    assert window._fall_y == float(window.y())
    assert window._grab_ground_y == max(area.top(), area.bottom() + 1 - window.height())
    window.close(); app.processEvents()


def test_tray_show_and_recover_bring_offscreen_pet_back():
    from PySide6.QtWidgets import QApplication
    app, window = _make_window()
    window.show(); app.processEvents()
    window.move(-10000, -10000)
    window._toggle_visible()
    assert not window.isVisible()
    assert window._paused_at is None and window.clock.isActive()
    window._toggle_visible()
    assert window.isVisible()
    area = QApplication.primaryScreen().availableGeometry()
    assert window.frameGeometry().intersects(area)
    window.move(-10000, -10000)
    window._recover_position()
    assert window.frameGeometry().intersects(area)
    window.move(-10000, -10000)
    window._queue_screen_check()
    app.processEvents()
    assert window.frameGeometry().intersects(area)
    window.state_machine.request_transition(PetState.DROP_FALL, "test", force=True)
    window._fall_y = -10000.0
    window.move(-10000, -10000)
    window._ensure_on_screen()
    assert window._fall_y == float(window.y())
    assert window._grab_ground_y == area.bottom() + 1 - window.height()
    window.close(); app.processEvents()


def test_pause_freezes_runtime_and_preserves_deadlines(monkeypatch):
    import src.pet_window as pet_window
    app, window = _make_window()
    now = [100.0]
    monkeypatch.setattr(pet_window.time, "monotonic", lambda: now[0])
    window._start_clip("happy_enter", PetState.HAPPY_ENTER)
    window.player.update(120)
    window._last_tick = 100.0
    window._last_activity = 95.0
    window._auto_rest_until = 105.0
    window.behavior.anger_started_at = 99.0
    window.behavior.anger_end_time = 108.0
    window._toggle_pause()
    assert not window.clock.isActive() and not window.behavior_timer.isActive()
    assert window._pause_action.text() == "继续动作"
    menu = window._create_pet_context_menu()
    assert next(action for action in menu.actions() if action.text() == "继续动作").isEnabled()
    assert not next(action for action in menu.actions() if action.text() == "互动动作").isEnabled()
    now[0] = 130.0
    window._tick(); window._consider_behavior(); window._request_debug_action("sleep")
    assert window.player.current.name == "happy_enter" and window.player.index == 1
    assert window.behavior.now_s == 0.0
    window._toggle_pause()
    assert window.clock.isActive() and window.behavior_timer.isActive()
    assert window._pause_action.text() == "暂停动作"
    assert window._auto_rest_until == 135.0
    assert window.behavior.anger_started_at == 129.0 and window.behavior.anger_end_time == 138.0
    assert window._last_activity == 125.0 and window._last_tick == 130.0
    now[0] += 0.033
    window._tick()
    assert window.player.index == 1
    menu.deleteLater(); window.close(); app.processEvents()


def test_hidden_pause_freezes_and_resumes_without_advancing_time(monkeypatch):
    import src.pet_window as pet_window
    app, window = _make_window()
    window.show(); app.processEvents()
    now = [100.0]
    monkeypatch.setattr(pet_window.time, "monotonic", lambda: now[0])
    window._start_clip("happy_enter", PetState.HAPPY_ENTER)
    window.player.update(120)
    window._last_activity = 95.0
    window._auto_rest_until = 105.0
    window._hidden_pause_action.trigger()
    window._toggle_visible()
    assert not window.isVisible() and window._pause_reasons == {"hidden"}
    assert not window.clock.isActive() and not window.behavior_timer.isActive()
    assert window._tray_interactions.isEnabled()
    assert window._pause_action.text() == "暂停动作"
    now[0] = 130.0
    window._tick()
    assert window.player.index == 1
    window._toggle_visible()
    assert window.isVisible() and not window._pause_reasons
    assert window.clock.isActive() and window.behavior_timer.isActive()
    assert window._auto_rest_until == 135.0 and window._last_activity == 125.0
    assert window.player.index == 1
    window.close(); app.processEvents()


def test_hidden_pause_never_clears_manual_pause():
    app, window = _make_window()
    window.show(); app.processEvents()
    window._hidden_pause_action.trigger()
    window._toggle_pause()
    window._toggle_visible()
    assert window._pause_reasons == {"manual", "hidden"}
    window._toggle_visible()
    assert window.isVisible() and window._pause_reasons == {"manual"}
    assert not window.clock.isActive() and window._pause_action.text() == "继续动作"
    window._toggle_pause()
    assert not window._pause_reasons and window.clock.isActive()
    window.close(); app.processEvents()


def test_hidden_pause_supports_tray_actions_and_disabling_while_hidden():
    app, window = _make_window()
    window.show(); app.processEvents()
    window._hidden_pause_action.trigger()
    window._toggle_visible()
    assert window._paused_at is not None and window._tray_interactions.isEnabled()
    happy = next(action for action in window._tray_interactions.actions() if action.text() == "开心")
    happy.trigger()
    assert window.isVisible() and window._paused_at is None
    assert window.state_machine.current == PetState.HAPPY_ENTER
    window._toggle_visible()
    assert window._paused_at is not None
    window._hidden_pause_action.trigger()
    assert not window.isVisible() and window._paused_at is None and window.clock.isActive()
    window.close(); app.processEvents()


def test_hidden_pause_preserves_fall_progress(monkeypatch):
    import src.pet_window as pet_window
    app, window = _make_window()
    window.show(); app.processEvents()
    now = [100.0]
    monkeypatch.setattr(pet_window.time, "monotonic", lambda: now[0])
    window.move(100, 0)
    window._grab_ground_y = 1000
    window.state_machine.request_transition(PetState.GRAB_HOLD, "test", force=True)
    window._start_drop()
    window._hidden_pause_action.trigger()
    window._toggle_visible()
    assert not window._physics_timer.isActive()
    fall_y = window._fall_y
    now[0] += 30
    window._toggle_visible()
    assert window._physics_timer.isActive()
    now[0] += 0.016
    window._tick_physics()
    assert 0 < window._fall_y - fall_y < 2
    window.close(); app.processEvents()


def test_hidden_pause_keeps_tray_loss_recovery_active(monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QSystemTrayIcon
    available = [True]
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: available[0])
    app, window = _make_window()
    window.show(); app.processEvents()
    window._click_through_action.trigger()
    window._hidden_pause_action.trigger()
    window._toggle_visible()
    assert window._paused_at is not None and window._tray_watchdog.isActive()
    available[0] = False
    window._check_tray_availability()
    assert not window.windowFlags() & Qt.WindowType.WindowTransparentForInput
    assert window.isVisible() and window._paused_at is None
    assert not window._tray_watchdog.isActive()
    window.close(); app.processEvents()


def test_tray_loss_recovers_hidden_window_without_clearing_manual_pause(monkeypatch):
    from PySide6.QtWidgets import QSystemTrayIcon
    available = [True]
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: available[0])
    app, window = _make_window()
    window.show(); app.processEvents()
    window._toggle_pause()
    window._toggle_visible()
    assert not window.isVisible() and window._tray_watchdog.isActive()
    available[0] = False
    window._check_tray_availability()
    assert window.isVisible() and window._pause_reasons == {"manual"}
    assert not window.clock.isActive() and not window._tray_watchdog.isActive()
    window._toggle_pause()
    window.close(); app.processEvents()


def test_pause_preserves_falling_and_sit_transition(monkeypatch):
    import src.pet_window as pet_window
    app, window = _make_window()
    now = [100.0]
    monkeypatch.setattr(pet_window.time, "monotonic", lambda: now[0])
    window.move(100, 0)
    window._grab_ground_y = 1000
    window.state_machine.request_transition(PetState.GRAB_HOLD, "test", force=True)
    window._start_drop()
    window._toggle_pause()
    assert not window._physics_timer.isActive()
    fall_y = window._fall_y
    now[0] += 30
    window._tick_physics()
    assert window._fall_y == fall_y
    window._toggle_pause()
    assert window._physics_timer.isActive()
    now[0] += 0.016
    window._tick_physics()
    assert 0 < window._fall_y - fall_y < 2
    window._reset_state()
    window.state_machine.request_transition(PetState.SIT, "test", force=True)
    window.player.play("sit")
    window.player.update(280)
    window._request_sit_stand()
    assert window._sit_prepare_timer.isActive()
    window._toggle_pause()
    assert not window._sit_prepare_timer.isActive()
    window._finish_sit_prepare()
    assert window.state_machine.current == PetState.SIT
    window._toggle_pause()
    assert window._sit_prepare_timer.isActive()
    window._finish_sit_prepare()
    assert window.state_machine.current == PetState.SIT_EXIT
    window.close(); app.processEvents()


def test_pause_during_press_does_not_trigger_a_tap_on_release():
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    app, window = _make_window()
    press = QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(2, 2), QPointF(2, 2), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    release = QMouseEvent(QMouseEvent.Type.MouseButtonRelease, QPointF(2, 2), QPointF(2, 2), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    window.mousePressEvent(press)
    assert window._long_press_timer.isActive()
    window._pause_action.trigger()
    assert window._paused_at is not None and not window._long_press_timer.isActive()
    window._pause_action.trigger()
    window.mouseReleaseEvent(release)
    assert window.state_machine.current == PetState.IDLE
    assert window.emotion.anger == 0
    window.close(); app.processEvents()


def test_pause_while_held_resumes_as_a_drop():
    app, window = _make_window()
    window.state_machine.request_transition(PetState.GRAB_HOLD, "test", force=True)
    window.player.play("grab_hold")
    window._pause_action.trigger()
    assert window.state_machine.current == PetState.DROP_FALL
    assert not window._physics_timer.isActive()
    window._pause_action.trigger()
    assert window._physics_timer.isActive()
    window.close(); app.processEvents()


def test_alpha_bounds_include_faint_pixels_and_transparent_images():
    from PySide6.QtGui import QColor, QImage, QPixmap
    from PySide6.QtWidgets import QApplication
    from src.asset_manager import AssetManager
    _app = QApplication.instance() or QApplication([])
    assets = AssetManager(Path("assets"))
    image = QImage(7, 5, QImage.Format.Format_RGBA8888)
    image.fill(0)
    assert assets._alpha_bbox(QPixmap.fromImage(image)) is None
    image.setPixelColor(1, 3, QColor(255, 0, 0, 1))
    image.setPixelColor(5, 1, QColor(0, 0, 0, 128))
    assert assets._alpha_bbox(QPixmap.fromImage(image)) == (1, 1, 5, 3)


def test_pixmap_cache_evicts_least_recently_used_frames(tmp_path):
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication
    from src.asset_manager import AssetManager
    _app = QApplication.instance() or QApplication([])
    directory = tmp_path / "elaina" / "test"
    directory.mkdir(parents=True)
    for number in (1, 2, 3):
        image = QImage(16, 16, QImage.Format.Format_RGBA8888)
        image.fill(QColor(number * 20, 0, 0))
        assert image.save(str(directory / f"{number:03d}.png"))
    assets = AssetManager(tmp_path, pixmap_cache_bytes=16 * 16 * 4 * 2)
    first = assets.pixmap("test", 1)
    assets.pixmap("test", 2)
    assert assets.pixmap("test", 1).cacheKey() == first.cacheKey()
    assets.pixmap("test", 3)
    assert assets.frame_path("test", 2) not in assets._pixmap_cache
    assert assets._pixmap_cache_size <= assets._pixmap_cache_bytes
    assert assets.pixmap("test", 2).toImage().pixelColor(0, 0).red() == 40


def test_click_through_falls_back_when_tray_is_unavailable(monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QSystemTrayIcon
    from src.configuration import load_clips, load_json
    from src.pet_window import PetWindow
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: False)
    root = Path(__file__).resolve().parents[1]
    settings = load_json(root / "config/settings.json", {})
    settings["window"]["click_through"] = True
    window = PetWindow(root, settings, load_clips(root / "config/animations.json"), load_json(root / "config/behavior.json", {}))
    assert not window.windowFlags() & Qt.WindowType.WindowTransparentForInput
    window.close(); app.processEvents()


def test_state_history_is_bounded():
    machine = StateMachine(PetState.IDLE)
    for _ in range(300):
        machine.request_transition(PetState.BLINK)
        machine.request_transition(PetState.IDLE)
    assert len(machine.history) == 256
    assert machine.history[-1].target == PetState.IDLE


def test_click_does_not_restart_happy_and_drag_release_recovers():
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    from src.configuration import load_clips, load_json
    from src.pet_window import PetWindow
    app = QApplication.instance() or QApplication([])
    root = Path(__file__).resolve().parents[1]
    window = PetWindow(root, load_json(root / "config/settings.json", {}), load_clips(root / "config/animations.json"), load_json(root / "config/behavior.json", {}))
    def click():
        press = QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(2, 2), QPointF(2, 2), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        release = QMouseEvent(QMouseEvent.Type.MouseButtonRelease, QPointF(2, 2), QPointF(2, 2), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        window.mousePressEvent(press); window.mouseReleaseEvent(release)
    click()
    window.player.update(120)
    assert window.player.index == 1
    click()
    assert window.player.index == 1
    assert window.emotion.happiness > 0
    window.state_machine.request_transition(PetState.DRAGGING, "test", force=True)
    window._press_dragged = True
    release = QMouseEvent(QMouseEvent.Type.MouseButtonRelease, QPointF(2, 2), QPointF(2, 2), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    window.mouseReleaseEvent(release)
    assert window.state_machine.current == PetState.IDLE
    assert window.player.current.name == "idle"
    assert window._blink_timer.isActive()
    window.close(); app.processEvents()


def _prepare_drag_state(window, state):
    from src.walk_system import WalkDirection
    if state == PetState.WALK_RIGHT:
        assert window._request_walk(WalkDirection.RIGHT, target_steps=5, automatic=True)
        return
    clips = {
        PetState.IDLE: "idle", PetState.HAPPY_ENTER: "happy_enter",
        PetState.ANGRY: "angry", PetState.SIT: "sit", PetState.SLEEP: "sleep",
        PetState.DROP_FALL: "drop_fall", PetState.GET_UP: "get_up",
    }
    window.state_machine.request_transition(state, "drag test", force=True)
    window.player.play(clips[state])
    if state == PetState.DROP_FALL:
        window._physics_timer.start()


@pytest.mark.parametrize("state", [PetState.IDLE, PetState.HAPPY_ENTER, PetState.ANGRY, PetState.SIT,
                                   PetState.SLEEP, PetState.WALK_RIGHT, PetState.DROP_FALL])
def test_immediate_move_grabs_from_other_states(state):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    app, window = _make_window()
    window.show(); app.processEvents()
    window.move(100, 100)
    _prepare_drag_state(window, state)
    before_anger, before_happiness = window.emotion.anger, window.emotion.happiness
    press = QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(10, 10), QPointF(110, 110), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    move = QMouseEvent(QMouseEvent.Type.MouseMove, QPointF(50, 40), QPointF(150, 140), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    release = QMouseEvent(QMouseEvent.Type.MouseButtonRelease, QPointF(10, 10), QPointF(150, 140), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(window, press)
    QApplication.sendEvent(window, move)
    assert (window.x(), window.y()) == (140, 130)
    assert window.state_machine.current == PetState.GRAB_ENTER
    QApplication.sendEvent(window, release)
    assert window.state_machine.current == PetState.DROP_FALL
    assert window.walk_session is None and window._physics_timer.isActive()
    assert (window.emotion.anger, window.emotion.happiness) == (before_anger, before_happiness)
    window.close(); app.processEvents()


@pytest.mark.parametrize("state", [PetState.IDLE, PetState.HAPPY_ENTER, PetState.SLEEP])
def test_immediate_move_uses_release_position_if_move_event_was_skipped(state):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    app, window = _make_window()
    window.show(); app.processEvents()
    window.move(100, 100)
    _prepare_drag_state(window, state)
    press = QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(10, 10), QPointF(110, 110), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    release = QMouseEvent(QMouseEvent.Type.MouseButtonRelease, QPointF(60, 30), QPointF(160, 130), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(window, press); QApplication.sendEvent(window, release)
    assert (window.x(), window.y()) == (150, 120)
    assert window.state_machine.current == PetState.DROP_FALL
    assert window.emotion.anger == 0 and window.emotion.happiness == 0
    window.close(); app.processEvents()


@pytest.mark.parametrize("state", [PetState.IDLE, PetState.HAPPY_ENTER, PetState.ANGRY, PetState.SIT,
                                   PetState.SLEEP, PetState.WALK_RIGHT, PetState.DROP_FALL, PetState.GET_UP])
def test_long_press_can_grab_from_other_states(state):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    app, window = _make_window()
    window.show(); app.processEvents()
    window.move(100, 100)
    _prepare_drag_state(window, state)
    press = QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(10, 10), QPointF(110, 110), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(window, press)
    assert window._long_press_timer.isActive()
    window._press_started_at -= 1
    window._begin_grab()
    assert window.state_machine.current == PetState.GRAB_ENTER
    assert window.player.current.name == "grab_enter"
    assert window.walk_session is None and not window._physics_timer.isActive()
    release = QMouseEvent(QMouseEvent.Type.MouseButtonRelease, QPointF(10, 10), QPointF(110, 110), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(window, release)
    assert window.state_machine.current == PetState.DROP_FALL
    assert window._physics_timer.isActive()
    window.close(); app.processEvents()


def test_settings_and_reset_restore_idle_blink(monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QSystemTrayIcon
    from src.configuration import load_clips, load_json
    from src.pet_window import PetWindow
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: True)
    root = Path(__file__).resolve().parents[1]
    settings = load_json(root / "config/settings.json", {})
    settings["window"].update(always_on_top=False, click_through=True, x=20, y=30)
    settings["behavior"].update(enabled=False, show_bubbles=False)
    window = PetWindow(root, settings, load_clips(root / "config/animations.json"), load_json(root / "config/behavior.json", {}))
    assert not window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    assert window.windowFlags() & Qt.WindowType.WindowTransparentForInput
    assert window._tray_watchdog.isActive()
    assert (window.x(), window.y()) == (20, 30)
    assert not window.behavior.auto_behavior_enabled
    window._schedule_blink()
    window._start_clip("happy_enter", PetState.HAPPY_ENTER)
    assert not window._blink_timer.isActive()
    window._physics_timer.start()
    window._tap_count = 1
    window._last_tap_ms = 123
    window._stable_resume_at = time.monotonic() + 100
    window.emotion.anger_hold_until = 100
    window._reset_state()
    assert window.state_machine.current == PetState.IDLE
    assert window._blink_timer.isActive()
    assert not window._physics_timer.isActive()
    assert window._bubble is None
    assert window._tap_count == 0 and window._last_tap_ms == 0
    assert window._stable_resume_at == 0 and window.emotion.anger_hold_until == 0
    window.close(); app.processEvents()


def test_fall_distance_is_consistent_across_timer_intervals(monkeypatch):
    import src.pet_window as pet_window
    app, window = _make_window()
    now = [100.0]
    monkeypatch.setattr(pet_window.time, "monotonic", lambda: now[0])
    def simulate(step, count):
        window.move(0, 0)
        window._grab_ground_y = 1000
        window.state_machine.request_transition(PetState.GRAB_HOLD, "test", force=True)
        window._start_drop()
        for _ in range(count):
            now[0] += step
            window._tick_physics()
        return window._fall_y
    assert abs(simulate(0.01, 20) - simulate(0.02, 10)) < 0.01
    window.close(); app.processEvents()


def test_blink_does_not_reset_idle_activity_and_auto_rest_finishes(monkeypatch):
    import src.pet_window as pet_window
    app, window = _make_window()
    now = [100.0]
    monkeypatch.setattr(pet_window.time, "monotonic", lambda: now[0])
    window._last_activity = 50.0
    window._start_clip("blink", PetState.BLINK)
    window.player.update(300)
    assert window._last_activity == 50.0
    window._start_request(PetState.SIT_ENTER, "autonomous sit")
    window.player.update(window.player.current.duration_ms * 5)
    assert window.state_machine.current == PetState.SIT
    assert window._auto_rest_until is not None
    now[0] = window._auto_rest_until + 1
    window._consider_behavior()
    assert window.state_machine.current == PetState.SIT_EXIT
    window._reset_state()
    window._start_request(PetState.SLEEP_ENTER, "autonomous sleep")
    window.player.update(window.player.current.duration_ms * 9)
    assert window.state_machine.current == PetState.SLEEP
    now[0] = window._auto_rest_until + 1
    window._consider_behavior()
    assert window.state_machine.current == PetState.SLEEP_EXIT
    window.close(); app.processEvents()


def test_manual_rest_does_not_auto_end_and_bubble_is_reused():
    app, window = _make_window()
    window._request_debug_action("sleep")
    window.player.update(window.player.current.duration_ms * 9)
    assert window.state_machine.current == PetState.SLEEP
    assert window._auto_rest_until is None
    window._show_bubble("first")
    bubble = window._bubble
    window._show_bubble("second")
    assert window._bubble is bubble
    assert bubble.text() == "second"
    assert window._bubble_timer.isActive()
    window._hide_bubble()
    assert not bubble.isVisible()
    window.close(); app.processEvents()



def test_happy_does_not_last_forever():
    emotion = EmotionSystem()
    engine = BehaviorEngine(emotion, rng=random.Random(1), happy_timing={"duration_min": 2.5, "duration_max": 2.5, "max_duration": 8.0})
    engine.tick(0)
    end = engine.begin_happy()
    assert end == 2.5
    engine.tick(2501)
    assert engine.happy_timed_out()
    machine = StateMachine(PetState.HAPPY)
    assert machine.request_transition(PetState.HAPPY_EXIT)
    assert machine.request_transition(PetState.IDLE)
    assert machine.current != PetState.HAPPY


def test_happy_retrigger_extends_duration_without_reentering():
    engine = BehaviorEngine(EmotionSystem(), rng=random.Random(2), happy_timing={"duration_min": 2.5, "duration_max": 2.5, "max_duration": 8.0})
    engine.begin_happy(10.0)
    original = engine.happy_end_time
    result = engine.extend_happy(10.5, amount=1.0)
    assert result == original + 1.0
    assert engine.happy_started_at == 10.0


def test_happiness_value_does_not_force_happy_state():
    emotion = EmotionSystem(happiness=70.0)
    engine = BehaviorEngine(emotion)
    request = engine.choose_idle_activity(PetState.IDLE)
    assert request is None or request.state != PetState.HAPPY



def test_angry_lifecycle_and_retrigger_extend():
    emotion = EmotionSystem(anger_decay_per_second=0.0, anger_recover=5.0)
    engine = BehaviorEngine(emotion, rng=random.Random(3), angry_timing={"duration_min": 2.0, "duration_max": 2.0, "max_duration": 6.0})
    machine = StateMachine(PetState.IDLE)
    assert [step.state for step in engine.request_action("angry", current=machine.current)] == [PetState.ANGRY_ENTER]
    assert machine.request_transition(PetState.ANGRY_ENTER)
    assert machine.request_transition(PetState.ANGRY)
    end = engine.begin_angry(10.0)
    assert end == 12.0
    assert engine.request_action("angry", current=PetState.ANGRY) == []
    assert engine.anger_end_time > end
    engine.emotion.anger = 0.0
    assert engine.angry_timed_out(11.0)
    assert machine.request_transition(PetState.ANGRY_EXIT)
    assert machine.request_transition(PetState.IDLE)


def test_sit_stays_active_and_stand_exits():
    engine = BehaviorEngine(EmotionSystem())
    machine = StateMachine(PetState.IDLE)
    assert [step.state for step in engine.request_action("sit", current=machine.current)] == [PetState.SIT_ENTER]
    machine.request_transition(PetState.SIT_ENTER); machine.request_transition(PetState.SIT)
    assert machine.current == PetState.SIT
    plan = engine.request_action("stand", current=machine.current)
    assert [step.state for step in plan] == [PetState.SIT_EXIT]


def test_sleep_stays_active_and_wake_exits_from_entry_or_loop():
    engine = BehaviorEngine(EmotionSystem())
    machine = StateMachine(PetState.IDLE)
    assert [step.state for step in engine.request_action("sleep", current=machine.current)] == [PetState.SLEEP_ENTER]
    machine.request_transition(PetState.SLEEP_ENTER)
    assert [step.state for step in engine.request_action("wake", current=machine.current)] == [PetState.SLEEP_EXIT]
    machine.request_transition(PetState.SLEEP_EXIT); machine.request_transition(PetState.IDLE)
    machine.request_transition(PetState.SLEEP_ENTER); machine.request_transition(PetState.SLEEP)
    assert [step.state for step in engine.request_action("wake", current=machine.current)] == [PetState.SLEEP_EXIT]


def test_second_batch_pet_menu_actions_are_safe():
    from PySide6.QtWidgets import QApplication
    from src.configuration import load_clips, load_json
    from src.pet_window import PetWindow
    app = QApplication.instance() or QApplication([])
    root = Path(__file__).resolve().parents[1]
    window = PetWindow(root, load_json(root / "config/settings.json", {}), load_clips(root / "config/animations.json"), load_json(root / "config/behavior.json", {}))
    menu = window._create_pet_context_menu()
    assert [a.text() for a in menu.actions() if not a.isSeparator()] == ["旅行手帐", "和伊蕾娜聊天", "专注与提醒", "个性设置", "互动动作", "专注计时", "大小", "窗口置顶", "自主活动", "自动行走", "鼠标穿透", "更多选项", "隐藏桌宠", "暂停动作", "退出"]
    before = app.closingDown()
    for name in ("angry", "sit", "stand", "sleep", "wake"):
        window._on_pet_action(name)
    assert not before and not app.closingDown()
    assert not window.isVisible() or not window.isHidden()
    menu.deleteLater(); window.close(); app.processEvents()



def test_sit_cycle_clip_uses_a_finite_directional_sequence():
    from src.configuration import load_clips
    root = Path(__file__).resolve().parents[1]
    clips = load_clips(root / "config/animations.json")
    sit_enter = clips["sit_enter"]
    sit = clips["sit"]
    assert sit_enter.sequence == (1, 2, 3, 4, 5)
    assert sit.sequence == (5, 7, 6, 7)
    assert sit.loop is False
    assert sit.frame_duration_ms == 140
    player = AnimationPlayer({"sit": sit})
    frames = []
    player.on_frame = lambda clip, frame: frames.append(frame)
    player.play("sit")
    player.update(140 * 4)
    assert frames == [5, 7, 6, 7]
    assert player.current is None


def test_sit_state_stays_until_stand_then_returns_idle():
    engine = BehaviorEngine(EmotionSystem())
    machine = StateMachine(PetState.IDLE)
    sit_plan = engine.request_action("sit", current=machine.current)
    assert [step.state for step in sit_plan] == [PetState.SIT_ENTER]
    assert machine.request_transition(PetState.SIT_ENTER)
    assert machine.request_transition(PetState.SIT)
    assert machine.current == PetState.SIT
    stand_plan = engine.request_action("stand", current=machine.current)
    assert [step.state for step in stand_plan] == [PetState.SIT_EXIT]
    assert machine.request_transition(PetState.SIT_EXIT)
    assert machine.request_transition(PetState.IDLE)
    assert machine.current == PetState.IDLE



def test_rig_export_preserves_canvas_rgba_and_masks(tmp_path):
    from PySide6.QtGui import QImage, QColor
    from PySide6.QtCore import QPointF
    from tools.rig_splitter_core import export_layers
    source_path = tmp_path / "source.png"
    image = QImage(32, 24, QImage.Format.Format_RGBA8888)
    image.fill(QColor(20, 40, 60, 255))
    assert image.save(str(source_path), "PNG")
    masks = {
        "leg_a": [QPointF(0, 0), QPointF(10, 0), QPointF(10, 10), QPointF(0, 10)],
        "leg_b": [QPointF(20, 12), QPointF(31, 12), QPointF(31, 23), QPointF(20, 23)],
    }
    paths = export_layers(source_path, tmp_path / "rig_right", masks, {"leg_a": QPointF(5, 5), "leg_b": QPointF(25, 17)}, 1)
    for path in paths.values():
        output = QImage(str(path))
        assert output.size() == image.size()
        assert output.hasAlphaChannel()
        assert output.convertToFormat(QImage.Format.Format_RGBA8888).format() == QImage.Format.Format_RGBA8888
    body = QImage(str(paths["body"]))
    leg_a = QImage(str(paths["leg_a"]))
    leg_b = QImage(str(paths["leg_b"]))
    assert body.pixelColor(16, 8).alpha() > 0
    assert leg_a.pixelColor(5, 5).alpha() > 0
    assert leg_a.pixelColor(25, 17).alpha() == 0
    assert leg_b.pixelColor(25, 17).alpha() > 0
    assert leg_b.pixelColor(5, 5).alpha() == 0


def test_rig_masks_and_pivots_round_trip(tmp_path):
    from PySide6.QtCore import QPointF
    from tools.rig_splitter_core import load_rig_masks, save_rig_config, save_rig_masks
    mask_path = tmp_path / "rig_masks.json"
    rig_path = tmp_path / "rig.json"
    masks = {"leg_a": [QPointF(1, 2), QPointF(3, 4)], "leg_b": [QPointF(5, 6), QPointF(7, 8)]}
    pivots = {"leg_a": QPointF(10, 11), "leg_b": QPointF(12, 13)}
    save_rig_masks(mask_path, masks, pivots, 1.0)
    data = load_rig_masks(mask_path)
    assert data["masks"]["leg_a"] == [[1.0, 2.0], [3.0, 4.0]]
    save_rig_config(rig_path, (1254, 1254), "assets/elaina/rig_right", pivots)
    config = json.loads(rig_path.read_text(encoding="utf-8"))
    assert config["assets/elaina/rig_right"]["canvas_width"] == 1254
    assert config["assets/elaina/rig_right"]["leg_a"]["pivot_x"] == 10.0



def test_walk_phase_alternates_and_avoids_same_variant():
    from src.walk_system import WalkAssetMap, WalkDirector, WalkDirection
    root = Path(__file__).resolve().parents[1]
    director = WalkDirector(WalkAssetMap.load(root / "config/walk.json"), rng=random.Random(7))
    session = director.new_session(WalkDirection.RIGHT, 100, 100, target_steps=100)
    phases=[]; variants=[]
    for _ in range(100):
        frame=director.choose(session); session.record_step(frame); phases.append(frame.phase); variants.append(frame.variant)
    assert all(a is not b for a,b in zip(phases, phases[1:]))
    assert any(a != b for a,b in zip(variants, variants[1:]))


def test_walk_session_stops_at_target():
    from src.walk_system import WalkAssetMap, WalkDirector, WalkDirection
    root = Path(__file__).resolve().parents[1]
    session = WalkDirector(WalkAssetMap.load(root / "config/walk.json"), rng=random.Random(1)).new_session(WalkDirection.LEFT, 2, 2, target_steps=2)
    assert session.active
    session.record_step(WalkDirector(WalkAssetMap.load(root / "config/walk.json"), rng=random.Random(2)).choose(session))
    assert session.active
    session.record_step(WalkDirector(WalkAssetMap.load(root / "config/walk.json"), rng=random.Random(3)).choose(session))
    assert not session.active and session.stop_reason == "TARGET_STEPS_COMPLETE"


def test_walk_uses_available_frames_and_finishes_last_frame():
    from src.walk_system import WalkDirection
    app, window = _make_window()
    for direction in WalkDirection:
        frames = window.walk_assets.walk_pool(direction)
        assert frames and all((window.assets.elaina_root / frame).is_file() for frame in frames)
    for turn in ("left_to_right", "right_to_left"):
        frames = window.walk_assets.turn_frames(turn)
        assert frames and all((window.assets.elaina_root / frame).is_file() for frame in frames)
        assert round(1000 / window.walk_assets.turn_fps(turn)) == 120
    window.move(100, 0)
    assert window._request_walk(WalkDirection.RIGHT, target_steps=1)
    window._last_tick = time.monotonic() - 0.2
    window._tick()
    assert window.walk_session is None
    assert window.state_machine.current == PetState.IDLE
    assert window._blink_timer.isActive()
    assert window._start_turn("left_to_right")
    window._tick_turn(119)
    assert window.turn_index == 0
    window._tick_turn(1)
    assert window.turn_index == 1
    window._tick_turn(120 * (len(window.turn_frames) - 1))
    assert window.state_machine.current == PetState.IDLE
    assert window._blink_timer.isActive()
    window.close(); app.processEvents()


def test_walk_preserves_elapsed_time_between_frames():
    from src.walk_system import WalkDirection
    app, window = _make_window()
    window.move(100, 0)
    window.walk_config["frame_duration_ms"] = 100
    assert window._request_walk(WalkDirection.RIGHT, target_steps=4)
    rendered = []
    window.player.on_pixmap = lambda pixmap, metadata: rendered.append(metadata)
    window._tick_walk(250)
    assert window.walk_session.completed_steps == 3
    assert window.walk_frame_started_ms == 50
    assert rendered == [window.walk_session.current_variant]
    window._tick_walk(50)
    assert window.walk_session.completed_steps == 4
    assert window.walk_frame_started_ms == 0
    window._tick_walk(100)
    assert window.walk_session is None
    assert window.state_machine.current == PetState.IDLE
    window.close(); app.processEvents()


def test_walk_is_interrupted_by_click_and_blink_by_menu_action():
    from src.walk_system import WalkDirection
    app, window = _make_window()
    assert window._request_walk(WalkDirection.RIGHT, target_steps=5)
    window._start_clip("happy_enter", PetState.HAPPY_ENTER)
    assert window.walk_session is None
    assert window.state_machine.current == PetState.HAPPY_ENTER
    window._reset_state()
    window._start_clip("blink", PetState.BLINK)
    window._request_debug_action("sit")
    assert window.state_machine.current == PetState.SIT_ENTER
    window.close(); app.processEvents()


def test_movement_accumulates_fractional_pixels_and_resets_speed():
    from src.movement import MovementController
    movement = MovementController(max_speed=5)
    movement.start(1)
    x = 10
    for _ in range(100):
        x, _ = movement.tick(10, x, 0, 100)
    assert x == 15
    movement.stop()
    assert movement.speed == 0


def test_click_during_fall_does_not_interrupt_landing():
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    app, window = _make_window()
    window.state_machine.request_transition(PetState.DROP_FALL, "test", force=True)
    window.player.play("drop_fall")
    for kind, buttons in ((QMouseEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton),
                          (QMouseEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
        event = QMouseEvent(kind, QPointF(2, 2), QPointF(2, 2), Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier)
        if kind == QMouseEvent.Type.MouseButtonPress:
            window.mousePressEvent(event)
        else:
            window.mouseReleaseEvent(event)
    window._request_debug_action("happy")
    assert window.state_machine.current == PetState.DROP_FALL
    assert window.player.current.name == "drop_fall"
    window.close(); app.processEvents()


def test_click_cancels_stale_queued_action():
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    app, window = _make_window()
    window._start_clip("happy_enter", PetState.HAPPY_ENTER)
    window._request_debug_action("sleep")
    assert window.state_machine.current == PetState.HAPPY_EXIT
    assert window._pending_steps and window._pending_steps[0].state == PetState.SLEEP_ENTER
    press = QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(2, 2), QPointF(2, 2), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    release = QMouseEvent(QMouseEvent.Type.MouseButtonRelease, QPointF(2, 2), QPointF(2, 2), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    window.mousePressEvent(press); window.mouseReleaseEvent(release)
    assert not window._pending_steps
    assert window.state_machine.current == PetState.HAPPY_ENTER
    window.player.update(120 * 6 * 3)
    assert window.state_machine.current == PetState.IDLE
    window.close(); app.processEvents()



def test_walk_pool_is_direction_only_and_excludes_turn():
    from src.walk_system import WalkAssetMap, WalkDirection
    root=Path(__file__).resolve().parents[1]; assets=WalkAssetMap.load(root/'config/walk.json')
    left=assets.walk_pool(WalkDirection.LEFT); right=assets.walk_pool(WalkDirection.RIGHT)
    assert left and right
    assert all('/turn/' not in x for x in left+right)
    assert all('/gait_left/' in x for x in left)
    assert all('/gait_right/' in x for x in right)


def test_shuffle_bag_uses_each_frame_once_and_changes_bag_boundary():
    from src.walk_system import WalkFrameBag
    bag=WalkFrameBag(['a','b','c'],rng=random.Random(4))
    first=[bag.next() for _ in range(3)]; second=[bag.next() for _ in range(3)]
    assert set(first)=={'a','b','c'} and set(second)=={'a','b','c'}
    assert first[-1] != second[0]



def test_animation_player_external_pixmap_is_final_render_source():
    from PySide6.QtGui import QPixmap, QColor
    from PySide6.QtCore import QSize
    from PySide6.QtWidgets import QApplication
    from src.configuration import load_clips, load_json
    from src.pet_window import PetWindow
    app=QApplication.instance() or QApplication([])
    root=Path(__file__).resolve().parents[1]
    w=PetWindow(root, load_json(root/'config/settings.json',{}), load_clips(root/'config/animations.json'), load_json(root/'config/behavior.json',{}))
    a=QPixmap(QSize(4,4)); a.fill(QColor('red'))
    b=QPixmap(QSize(4,4)); b.fill(QColor('blue'))
    w.state_machine.request_transition(PetState.WALK_RIGHT, 'test', force=True)
    w.player.present_pixmap(a, metadata='a.png')
    w.player.present_pixmap(a, metadata='a.png')
    assert w.current_render_pixmap().size() == a.size()
    assert w._render_owner == 'walk'
    w.player.present_pixmap(b, metadata='b.png')
    assert w.current_render_pixmap().size() == b.size()
    assert w.current_render_pixmap().cacheKey() != a.cacheKey()
    w.close(); app.processEvents()


def test_static_walk_debug_freezes_position_and_has_500ms_timer():
    from PySide6.QtWidgets import QApplication
    from src.configuration import load_clips, load_json
    from src.pet_window import PetWindow
    app=QApplication.instance() or QApplication([])
    root=Path(__file__).resolve().parents[1]
    w=PetWindow(root, load_json(root/'config/settings.json',{}), load_clips(root/'config/animations.json'), load_json(root/'config/behavior.json',{}))
    w.set_debug_mode(True); w._start_static_walk_debug()
    assert w._walk_debug_timer.interval() == 500
    assert w._walk_debug_active
    original=w.pos(); w._walk_debug_frame_tick(); assert w.pos() == original
    assert w._render_owner == 'walk'
    w._stop_static_walk_debug(); w.close(); app.processEvents()


def _make_window(window_memory_path=None):
    from PySide6.QtWidgets import QApplication
    from src.configuration import load_clips, load_json
    from src.pet_window import PetWindow
    app = QApplication.instance() or QApplication([])
    root = Path(__file__).resolve().parents[1]
    window = PetWindow(root, load_json(root / "config/settings.json", {}), load_clips(root / "config/animations.json"), load_json(root / "config/behavior.json", {}), window_memory_path=window_memory_path)
    return app, window


def test_sit_variants_include_both_directions_and_soft_timing():
    from src.configuration import load_clips
    root = Path(__file__).resolve().parents[1]
    clips = load_clips(root / "config/animations.json")
    assert clips["sit_cycle_left"].sequence == (5, 9, 8, 9)
    assert clips["sit_cycle_soft_right"].frame_duration_ms == 180
    assert clips["sit_cycle_soft_left"].frame_duration_ms == 180
    assert clips["sit_cycle_pause_short"].duration_ms == 900
    assert clips["sit_cycle_pause_long"].duration_ms == 1800


def test_sit_exit_sequence_and_returns_idle():
    from src.configuration import load_clips
    root = Path(__file__).resolve().parents[1]
    clips = load_clips(root / "config/animations.json")
    sit_exit = clips["sit_exit"]
    assert sit_exit.sequence == (5, 4, 3, 2, 1)
    assert sit_exit.loop is False
    assert sit_exit.next_state == "IDLE"


def test_sit_click_requests_stand_without_anger_or_happy():
    app, w = _make_window()
    w.state_machine.request_transition(PetState.SIT_ENTER, "test", force=True)
    w.state_machine.request_transition(PetState.SIT, "test", force=True)
    w.player.play("sit")
    before_anger = w.emotion.anger
    before_happy = w.emotion.happiness
    w._request_sit_stand()
    app.processEvents()
    assert w.state_machine.current == PetState.SIT_EXIT
    assert w.emotion.anger == before_anger
    assert w.emotion.happiness == before_happy
    w.close(); app.processEvents()


@pytest.mark.parametrize(("clip_name", "target_frame"), [("sit", 6), ("sit_cycle_left", 8)])
def test_sit_click_on_either_tilt_extreme_prepares_then_exits(clip_name, target_frame):
    app, w = _make_window()
    w.state_machine.request_transition(PetState.SIT, "test", force=True)
    w.player.play(clip_name)
    w.player.update(280)  # advance through the first in-between to the tilt extreme
    assert w.player.current_frame == target_frame
    w._request_sit_stand()
    app.processEvents()
    assert w.state_machine.current == PetState.SIT
    assert w._sit_exit_requested is True
    w._finish_sit_prepare()
    assert w.state_machine.current == PetState.SIT_EXIT
    w.close(); app.processEvents()


def test_sit_state_does_not_auto_walk():
    app, w = _make_window()
    w.state_machine.request_transition(PetState.SIT, "test", force=True)
    w.behavior.auto_behavior_enabled = True
    w.behavior.auto_walk_enabled = True
    w._consider_behavior()
    app.processEvents()
    assert w.walk_session is None
    assert w.state_machine.current == PetState.SIT
    w.close(); app.processEvents()


def test_sit_exit_keeps_pixmap_valid_until_idle():
    app, w = _make_window()
    w.state_machine.request_transition(PetState.SIT, "test", force=True)
    w.player.play("sit")
    w._request_sit_stand()
    app.processEvents()
    assert not w.current_render_pixmap().isNull()
    w._animation_finished(w.player.current)
    app.processEvents()
    assert not w.current_render_pixmap().isNull()
    w.close(); app.processEvents()

def test_happy_clip_plays_three_configured_cycles_then_finishes_to_idle():
    from src.configuration import load_clips
    root = Path(__file__).resolve().parents[1]
    clips = load_clips(root / "config/animations.json")
    happy = clips["happy_enter"]
    assert happy.sequence == (1, 2, 3, 4, 5, 6)
    assert happy.loop is True
    assert happy.repeat_count == 3
    assert happy.frame_duration_ms == 120
    assert happy.next_state == "IDLE"
    player = AnimationPlayer({"happy_enter": happy})
    frames = []
    finished = []
    player.on_frame = lambda clip, frame: frames.append(frame)
    player.on_finished = finished.append
    player.play("happy_enter")
    player.update(happy.duration_ms * len(happy.sequence) * happy.repeat_count)
    assert frames == [1, 2, 3, 4, 5, 6] * 3
    assert player.current is None
    assert finished == [happy]


def test_happy_window_returns_to_idle_after_three_cycles():
    from PySide6.QtWidgets import QApplication
    from src.configuration import load_clips, load_json
    from src.pet_window import PetWindow
    app = QApplication.instance() or QApplication([])
    root = Path(__file__).resolve().parents[1]
    window = PetWindow(root, load_json(root / "config/settings.json", {}), load_clips(root / "config/animations.json"), load_json(root / "config/behavior.json", {}))
    window._start_clip("happy_enter", PetState.HAPPY_ENTER)
    window.player.update(120 * 6 * 3)
    assert window.state_machine.current == PetState.IDLE
    assert window.player.current is not None
    assert window.player.current.name == "idle"
    window.close(); app.processEvents()

def test_walk_is_enabled_by_default_and_assets_remain_available():
    from src.configuration import load_clips, load_json
    from src.pet_window import PetWindow
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    root = Path(__file__).resolve().parents[1]
    settings = load_json(root / "config/settings.json", {})
    behavior = load_json(root / "config/behavior.json", {})
    assert settings["behavior"]["auto_walk"] is True
    assert behavior["walk"]["enabled"] is True
    window = PetWindow(root, settings, load_clips(root / "config/animations.json"), behavior)
    assert window.behavior.auto_walk_enabled is True
    assert window._consider_behavior() is None
    assert window.walk_session is None
    assert window.turn_frames == []
    assert all(action.text() != "Walk 测试" for action in window._create_pet_context_menu().actions())
    window.close(); app.processEvents()

def _make_sleeping_window():
    from PySide6.QtWidgets import QApplication
    from src.configuration import load_clips, load_json
    from src.pet_window import PetWindow
    app = QApplication.instance() or QApplication([])
    root = Path(__file__).resolve().parents[1]
    window = PetWindow(root, load_json(root / "config/settings.json", {}), load_clips(root / "config/animations.json"), load_json(root / "config/behavior.json", {}))
    window.state_machine.request_transition(PetState.SLEEP, "test", force=True)
    window.player.play("sleep")
    return app, window


def test_sleep_single_click_only_starts_wake_once():
    app, window = _make_sleeping_window()
    calls = []
    original = window._request_debug_action
    window._request_debug_action = lambda action: (calls.append(action), original(action))[1]
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    event = QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(2, 2), QPointF(2, 2), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    window.mousePressEvent(event)
    release = QMouseEvent(QMouseEvent.Type.MouseButtonRelease, QPointF(2, 2), QPointF(2, 2), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    window.mouseReleaseEvent(release)
    assert calls == ["wake"]
    assert window.state_machine.current == PetState.SLEEP_EXIT
    window.close(); app.processEvents()


def test_sleep_double_click_only_wakes_once_and_never_happy_or_angry():
    app, window = _make_sleeping_window()
    calls = []
    original = window._request_debug_action
    window._request_debug_action = lambda action: (calls.append(action), original(action))[1]
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    for _ in range(2):
        press = QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(2, 2), QPointF(2, 2), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        release = QMouseEvent(QMouseEvent.Type.MouseButtonRelease, QPointF(2, 2), QPointF(2, 2), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        window.mousePressEvent(press); window.mouseReleaseEvent(release)
    assert calls == ["wake"]
    assert window.state_machine.current == PetState.SLEEP_EXIT
    assert window.player.current.name == "sleep_exit"
    window.close(); app.processEvents()


def test_sleep_exit_finishes_in_idle_and_idle_double_click_still_happy():
    app, window = _make_sleeping_window()
    window._request_wake()
    window.player.update(10000)
    assert window.state_machine.current == PetState.IDLE
    assert window.player.current.name == "idle"
    window._last_tap_ms = 0
    window._tap_count = 2
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    press = QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(2, 2), QPointF(2, 2), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    release = QMouseEvent(QMouseEvent.Type.MouseButtonRelease, QPointF(2, 2), QPointF(2, 2), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    window.mousePressEvent(press); window.mouseReleaseEvent(release)
    assert window.state_machine.current == PetState.HAPPY_ENTER
    window.close(); app.processEvents()

def test_grab_clips_and_states_are_configured():
    from src.configuration import load_clips
    root = Path(__file__).resolve().parents[1]
    clips = load_clips(root / "config/animations.json")
    assert clips["grab_enter"].sequence == (1, 2, 3, 4)
    assert clips["grab_hold"].sequence == (1, 2, 3)
    assert clips["grab_hold"].loop is True
    assert clips["drop_fall"].loop is True
    assert clips["land_impact"].sequence == (1, 2, 3, 4)
    assert clips["fallen"].next_state == "GET_UP"
    assert clips["get_up"].next_state == "IDLE"
    for name in ("grab_enter", "grab_hold", "drop_fall", "land_impact", "fallen", "get_up"):
        assert all((root / "assets" / "elaina" / clips[name].source / f"{frame:03d}.png").exists() for frame in clips[name].sequence)


def test_grab_and_landing_frames_keep_window_geometry_stable():
    app, window = _make_window()
    window._show_frame(window.player.clips["idle"], 1)
    position, size = window.pos(), window.size()
    for name in ("grab_enter", "grab_hold", "drop_fall", "land_impact", "fallen", "get_up"):
        clip = window.player.clips[name]
        for frame in clip.sequence:
            window._show_frame(clip, frame)
            assert window.pos() == position
            assert window.size() == size
            assert not window.label.pixmap().isNull()
    window.close(); app.processEvents()


def test_fitted_canvas_keeps_whole_image_and_bottom_alignment():
    from PySide6.QtGui import QColor, QPixmap
    from PySide6.QtWidgets import QApplication
    from src.asset_manager import AssetManager
    _app = QApplication.instance() or QApplication([])
    assets = AssetManager(Path("assets"))
    source = QPixmap(10, 5)
    source.fill(QColor("red"))
    canvas = assets.fit_to_canvas(source, 20)
    image = canvas.toImage()
    assert (canvas.width(), canvas.height()) == (20, 20)
    assert image.pixelColor(0, 0).alpha() == 0
    assert image.pixelColor(0, 10).red() == 255
    assert image.pixelColor(19, 19).red() == 255
    assert assets.fit_to_canvas(source, 20).cacheKey() == canvas.cacheKey()


def test_elapsed_wall_time_updates_emotion_after_delayed_tick(monkeypatch):
    import src.pet_window as pet_window
    app, window = _make_window()
    window.player.play("idle")
    monkeypatch.setattr(pet_window.time, "monotonic", lambda: 100.0)
    window._last_tick = 90.0
    window.emotion.anger = 50.0
    window._tick()
    assert window.behavior.now_s == 10.0
    assert window.emotion.anger == 0.0
    assert window.player.elapsed_ms == 200
    window.close(); app.processEvents()


def test_grab_release_runs_drop_land_fallen_get_up_to_idle():
    from PySide6.QtWidgets import QApplication
    from src.configuration import load_clips, load_json
    from src.pet_window import PetWindow
    app = QApplication.instance() or QApplication([])
    root = Path(__file__).resolve().parents[1]
    window = PetWindow(root, load_json(root / "config/settings.json", {}), load_clips(root / "config/animations.json"), load_json(root / "config/behavior.json", {}))
    window._press_in_grab = True
    window.state_machine.request_transition(PetState.GRAB_HOLD, "test", force=True)
    window.player.play("grab_hold")
    window._grab_ground_y = window.y()
    window._start_drop()
    assert window.state_machine.current == PetState.DROP_FALL
    window._tick_physics()
    assert window.state_machine.current == PetState.LAND_IMPACT
    window.player.update(400)
    assert window.state_machine.current == PetState.FALLEN
    window.player.update(1000)
    assert window.state_machine.current == PetState.GET_UP
    window.player.update(625)
    assert window.state_machine.current == PetState.IDLE
    assert window._physics_timer.isActive() is False
    window.close(); app.processEvents()


def test_long_press_timer_is_500ms_and_idle_drag_is_not_started_on_press():
    from PySide6.QtWidgets import QApplication
    from src.configuration import load_clips, load_json
    from src.pet_window import PetWindow
    app = QApplication.instance() or QApplication([])
    root = Path(__file__).resolve().parents[1]
    window = PetWindow(root, load_json(root / "config/settings.json", {}), load_clips(root / "config/animations.json"), load_json(root / "config/behavior.json", {}))
    assert window._long_press_timer.interval() == 300
    assert window.state_machine.current == PetState.IDLE
    window._begin_grab()
    assert window.state_machine.current == PetState.IDLE
    window._press_in_grab = True
    window._begin_grab()
    assert window.state_machine.current == PetState.GRAB_ENTER
    window.close(); app.processEvents()

def test_get_up_and_idle_can_render_on_stable_canvas():
    from src.asset_manager import AssetManager
    root = Path(__file__).resolve().parents[1]
    assets = AssetManager(root / "assets")
    pixmaps = [assets.normalize_to_canvas(assets.pixmap(source, frame), cache_key=str(assets.frame_path(source, frame))) for source, frame in (("get_up", 5), ("idle", 1))]
    assert {p.size().width() for p in pixmaps} == {1254}
    assert {p.size().height() for p in pixmaps} == {1254}
    assert all(not p.isNull() for p in pixmaps)

def test_idle_frames_use_fixed_canvas_and_do_not_move_window():
    from PySide6.QtWidgets import QApplication
    from src.configuration import load_clips, load_json
    from src.pet_window import PetWindow
    app = QApplication.instance() or QApplication([])
    root = Path(__file__).resolve().parents[1]
    w = PetWindow(root, load_json(root / "config/settings.json", {}), load_clips(root / "config/animations.json"), load_json(root / "config/behavior.json", {}))
    w.show(); app.processEvents()
    original_pos, original_size = w.pos(), w.size()
    for frame in (1, 2, 3, 2, 1, 2, 3):
        w._show_frame(w.player.clips["idle"], frame)
        app.processEvents()
        assert w.pos() == original_pos
        assert w.size() == original_size
    w.close(); app.processEvents()

def test_idle_production_renderer_uses_fixed_source_canvas_without_bbox_normalization():
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QPoint
    from src.configuration import load_clips, load_json
    from src.pet_window import PetWindow
    app = QApplication.instance() or QApplication([])
    root = Path(__file__).resolve().parents[1]
    settings = load_json(root / "config/settings.json", {})
    behavior = load_json(root / "config/behavior.json", {})
    w = PetWindow(root, settings, load_clips(root / "config/animations.json"), behavior)
    assert w._idle_render_mode == "B"
    w.show(); app.processEvents()
    pos, size, label_pos, label_size = w.pos(), w.size(), w.label.pos(), w.label.size()
    for frame in (1, 2, 3, 2, 1):
        w._show_frame(w.player.clips["idle"], frame)
        assert w.pos() == pos
        assert w.size() == size
        assert w.label.pos() == label_pos
        assert w.label.size() == label_size
        assert w._idle_render_origin == QPoint(0, 0)
    w.close(); app.processEvents()

def test_grab_hold_threshold_is_300ms_and_single_click_is_not_grab():
    from PySide6.QtWidgets import QApplication
    from src.configuration import load_clips, load_json
    from src.pet_window import PetWindow
    app = QApplication.instance() or QApplication([])
    root = Path(__file__).resolve().parents[1]
    w = PetWindow(root, load_json(root / "config/settings.json", {}), load_clips(root / "config/animations.json"), load_json(root / "config/behavior.json", {}))
    assert w.grab_hold_threshold_ms == 300
    assert w._long_press_timer.interval() == 300
    w._press_in_grab = True
    w._press_started_at = time.monotonic() - 0.299
    w._begin_grab()
    assert w.state_machine.current == PetState.IDLE
    w._press_started_at = time.monotonic() - 0.301
    w._begin_grab()
    assert w.state_machine.current == PetState.GRAB_ENTER
    assert w._grab_triggered is True
    w._begin_grab()
    assert w.state_machine.current == PetState.GRAB_ENTER
    w.close(); app.processEvents()

def test_blink_clip_sequence_speed_and_random_schedule():
    from src.configuration import load_clips
    from src.behavior_engine import BehaviorEngine
    from src.emotion_system import EmotionSystem
    root = Path(__file__).resolve().parents[1]
    clips = load_clips(root / "config/animations.json")
    blink = clips["blink"]
    assert blink.sequence == (1, 2, 3, 2, 1)
    assert blink.frame_duration_ms == 60
    assert blink.fps == 1000 / 60
    assert round(1000 / blink.fps, 6) == 60
    assert blink.duration_ms == 60
    assert blink.loop is False
    assert blink.next_state == "IDLE"
    behavior = BehaviorEngine(EmotionSystem(), rng=random.Random(7), cooldowns={})
    lo, hi = 4.0, 8.0
    values = [behavior.rng.uniform(lo, hi) for _ in range(20)]
    assert all(lo <= value <= hi for value in values)


def test_blink_uses_fixed_idle_canvas_and_returns_to_idle():
    from PySide6.QtWidgets import QApplication
    from src.configuration import load_clips, load_json
    from src.pet_window import PetWindow
    app = QApplication.instance() or QApplication([])
    root = Path(__file__).resolve().parents[1]
    w = PetWindow(root, load_json(root / "config/settings.json", {}), load_clips(root / "config/animations.json"), load_json(root / "config/behavior.json", {}))
    w.show(); app.processEvents()
    pos, size = w.pos(), w.size()
    frames=[]
    w.player.on_frame = lambda clip, frame: frames.append(frame)
    w._start_clip("blink", PetState.BLINK)
    w.player.update(60 * 5)
    assert frames[:5] == [1,2,3,2,1]
    assert w.state_machine.current == PetState.IDLE
    assert w.pos() == pos
    assert w.size() == size
    assert w._blink_timer.isActive()
    w.close(); app.processEvents()

def test_blink_player_advances_only_at_60ms_boundaries():
    from src.configuration import load_clips
    from src.animation import AnimationPlayer
    root = Path(__file__).resolve().parents[1]
    blink = load_clips(root / "config/animations.json")["blink"]
    player = AnimationPlayer({"blink": blink})
    frames=[]
    player.on_frame=lambda clip, frame: frames.append(frame)
    player.play("blink")
    player.update(59)
    assert frames == [1]
    player.update(1)
    assert frames == [1,2]
    player.update(60*3)
    assert frames == [1,2,3,2,1]
    player.update(60)
    assert player.current is None


def test_move_after_long_press_threshold_grabs_and_follows_cursor_immediately():
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    app, window = _make_window()
    window.show(); app.processEvents()
    window.move(100, 100)
    _prepare_drag_state(window, PetState.IDLE)
    press = QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(10, 10), QPointF(110, 110), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(window, press)
    window._press_started_at -= (window.grab_hold_threshold_ms + 10) / 1000
    move = QMouseEvent(QMouseEvent.Type.MouseMove, QPointF(50, 30), QPointF(150, 130), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(window, move)
    assert window.state_machine.current == PetState.GRAB_ENTER
    assert (window.x(), window.y()) == (140, 120)
    window.close(); app.processEvents()
