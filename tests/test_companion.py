from __future__ import annotations

import json
import time

import pytest
from PySide6.QtCore import QDateTime, QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from main import Instance, create_window
from src.chat_dialog import payload, response_text
from src.journal import Journal, encode, read_save, today
from src.state_machine import PetState
from src.walk_system import WalkDirection


def test_profile_lock_routes_duplicate_to_existing_instance(app, tmp_path):
    first, second = Instance(tmp_path), Instance(tmp_path)
    assert first.acquire()
    try:
        assert not second.acquire()
        assert first.server.waitForNewConnection(500) or first.server.hasPendingConnections()
    finally:
        first.close()
    assert second.acquire()
    second.close()


def test_duplicate_menu_widgets_are_freed(pet, monkeypatch, app):
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QContextMenuEvent

    before = len(pet.findChildren(QMenu))
    for _ in range(20):
        event = QContextMenuEvent(QContextMenuEvent.Mouse, QPoint(2, 2), QPoint(4, 4))
        QTimer.singleShot(0, lambda: pet.context_menu.close())
        pet.contextMenuEvent(event)
    app.sendPostedEvents(None, QEvent.DeferredDelete)
    assert len(pet.findChildren(QMenu)) == before


def test_bubble_tracks_screen_and_uses_plain_text(pet):
    area = pet.screen().availableGeometry()
    for point in (area.topLeft(), area.bottomRight() - QPoint(pet.width(), pet.height()), area.center()):
        pet.move(point)
        pet._show_bubble("<b>旅行者</b>。" * 4)
        assert area.contains(pet._bubble.geometry())
        assert pet._bubble.textFormat() == Qt.PlainText
    pet.hide()
    assert not pet._bubble.isVisible()


def test_menu_groups_and_actions_when_paused(pet):
    pet._toggle_pause()
    menu = pet._create_pet_context_menu()
    by_text = {a.text(): a for a in menu.actions()}
    assert by_text["专注计时"].isEnabled()
    assert by_text["旅行手帐"].isEnabled()
    assert not by_text["互动动作"].isEnabled()
    assert {
        "摸摸头",
        "喂面包",
        "星光魔法",
        "飞行",
        "走路",
        "坐下",
        "睡觉",
        "唤醒",
        "重置状态",
        "开心",
        "生气",
        "起身",
    } == {a.text() for a in by_text["互动动作"].menu().actions()}
    assert {"记住位置和大小", "记住运行设置", "开机启动", "隐藏时暂停"} == {
        a.text() for a in by_text["更多选项"].menu().actions()
    }


def test_quiet_suppresses_private_content_and_catches_up(pet, monkeypatch):
    c = pet.companion
    messages = []
    monkeypatch.setattr(pet.tray, "showMessage", lambda title, text, *args: messages.append(text))
    pet._start_focus_timer(120, "专注")
    assert c.quiet and not pet._bubble.isVisible()
    c.data.add("私人事项", int(time.time()) - 10)
    c.tick()
    assert c.data.inbox == ["私人事项"]
    assert not messages
    c.flush()
    assert read_save(c.store.path).inbox == ["私人事项"]
    pet._cancel_focus_timer()
    c.tick()
    assert len(messages) == 1 and "私人" not in messages[0]
    c.tick()
    assert len(messages) == 1


def test_daily_alarm_rearmed_even_when_completed(pet):
    c = pet.companion
    c.data.add("已完成", int(time.time()) - 1, 600)
    c.data.toggle(c.data.errands[0])
    c.mark()
    c.flush()
    c.tick()
    assert c._dirty and not c.data.errands[0]["done"]
    assert not c.data.inbox
    c.flush()
    assert read_save(c.store.path).errands[0]["due"] > time.time()


def test_fullscreen_suspend_restores_manual_pause(pet, monkeypatch):
    c = pet.companion
    c.option("fullscreen", True)
    pet._toggle_pause()
    monkeypatch.setattr("src.companion.fullscreen", lambda p: True)
    c.tick()
    assert pet.isHidden() and c.quiet and "fullscreen" in pet._pause_reasons
    monkeypatch.setattr("src.companion.fullscreen", lambda p: False)
    c.tick()
    assert pet.isVisible() and pet._pause_reasons == {"manual"}


def test_follow_respects_walk_and_activity_gates(pet, monkeypatch):
    c = pet.companion
    c.option("follow", True)
    area = pet.screen().availableGeometry()
    pet.move(area.left() + 14, area.top() + 5)
    monkeypatch.setattr("src.companion.QCursor.pos", lambda: area.bottomRight() - QPoint(8, 8))
    pet._set_auto_walk(False)
    c.tick()
    assert not pet.walk_session
    pet._set_auto_walk(True)
    pet._set_auto_behavior(False)
    c.tick()
    assert not pet.walk_session
    pet._set_auto_behavior(True)
    c.tick()
    assert pet.walk_session and pet._auto_walk_session
    c.option("follow", False)
    assert not pet.walk_session


def test_timer_pause_resume_reward_and_cancel(pet):
    c = pet.companion
    pet._start_focus_timer(300, "专注")
    assert c.pose == "read" and pet.state_machine.current == PetState.READ
    c.pause_timer()
    assert c.data.timer["paused"] and not pet.focus_timer.active and not c.pose
    c.pause_timer()
    assert pet.focus_timer.active and c.quiet
    pet.focus_timer.deadline = time.monotonic() - 1
    pet._update_focus_timer()
    assert not c.data.timer and not c.quiet and c.data.daily["focus"] == 5
    c.tick()
    assert c.data.daily["focus"] == 5
    pet._start_focus_timer(60, "休息")
    pet._cancel_focus_timer()
    assert not c.data.timer and not pet.focus_timer.active and c.data.coins == 45


@pytest.mark.parametrize("paused,left", [(0, -60), (0, 90), (45, 0)])
def test_resume_saved_timer_on_start(app, monkeypatch, tmp_path, paused, left):
    monkeypatch.setattr(QSystemTrayIcon, "showMessage", lambda *a: None)
    j = Journal()
    j.timer = dict(seconds=300, due=0 if paused else int(time.time()) + left, paused=paused, label="专注")
    (tmp_path / "journal-v1.json").write_bytes(encode(j))
    p = create_window(tmp_path)
    p.companion.start()
    if paused:
        assert not p.focus_timer.active and p.companion.data.timer["paused"] == 45
    elif left < 0:
        assert p.companion.data.coins == 45 and not p.companion.data.timer
    else:
        assert 85 <= p.focus_timer.remaining_seconds() <= 90
    p.close()
    app.processEvents()


def test_import_preserves_local_controls_and_saves_rollback(pet, tmp_path):
    c = pet.companion
    c.data.coins = 145
    c.option("opacity", 81)
    before = c.data.options.copy()
    src = tmp_path / "import.json"
    foreign = Journal(coins=89)
    foreign.options.update(voice=True, hotkeys=True, follow=True)
    src.write_bytes(encode(foreign))
    c.import_from(src)
    assert c.data.options == before and c.data.coins == 89
    assert read_save(tmp_path / "before-import.json").coins == 145
    src.write_bytes(b"{}")
    with pytest.raises(ValueError):
        c.import_from(src)
    assert c.data.coins == 89


def test_dual_corruption_explicit_recovery(pet, tmp_path):
    c = pet.companion
    c.store.path.write_bytes(b"damage")
    c.store.backup.write_bytes(b"older")
    c.data = c.store.load()
    assert c.store.blocked
    valid = tmp_path / "valid.json"
    valid.write_bytes(encode(Journal(coins=333)))
    c.import_from(valid)
    assert not c.store.blocked and c.data.coins == 333
    assert {p.read_bytes() for p in tmp_path.glob("*.preserved")} == {b"damage", b"older"}


def test_all_pages_and_game_reward_only_once(panel, app):
    for i in range(8):
        panel.navigate(i)
        app.processEvents()
        assert not panel.grab().isNull()
    panel.navigate(3)
    panel.deck = list(range(6)) * 2
    panel.flip(0)
    panel.flip(1)
    panel.flip(2)
    assert panel.pair == [0, 1]
    panel.restart()
    assert not panel.flip_timer.isActive()
    panel.deck = list(range(6)) * 2
    for i in range(6):
        panel.flip(i)
        panel.flip(i + 6)
        panel.flip_timer.stop()
        panel.resolve()
    assert panel.j.coins == 57 and panel.j.best == 6
    panel.resolve()
    panel.flip(1)
    assert panel.j.coins == 57


def test_panel_form_interactions(panel, app):
    panel.sign.click()
    assert panel.j.signed == today(time.time())
    panel.navigate(1)
    panel.buy("tea")
    assert panel.j.bag["tea"] == 3
    panel.items["tea"][1].click()
    assert panel.j.bag["tea"] == 2
    panel.navigate(4)
    panel.repeat.setCurrentIndex(1)
    panel.task_time.setDateTime(QDateTime.currentDateTime().addSecs(3600))
    panel.task.setText("one\ntwo")
    QTest.keyClick(panel.task, Qt.Key_Return)
    assert panel.j.errands[0]["text"] == "one two"
    assert panel.j.errands[0]["due"] > time.time()
    panel.delete_task(0)
    panel.undo.click()
    assert len(panel.j.errands) == 1
    panel.navigate(7)
    panel._checks["auto_behavior"].click()
    assert not panel.pet.behavior.auto_behavior_enabled
    assert not panel._checks["follow"].isEnabled()
    panel.sliders["scale"][0].setValue(30)
    assert panel.pet.settings["window"]["scale"] == 0.30
    panel.nickname.setText("名字")
    panel.rename()
    assert panel.j.options["nickname"] == "名字"


def test_offline_chat_even_when_both_providers_present(panel, monkeypatch):
    monkeypatch.setenv("ELAINA_SOURCE_DEEPSEEK_API_KEY", "dummy-offline")
    monkeypatch.setenv("ELAINA_SOURCE_OPENAI_API_KEY", "dummy-offline")
    panel.navigate(5)
    chat = panel.chat_pane
    assert chat.mode.currentIndex() == 0
    monkeypatch.setattr(chat.network, "post", lambda *a: pytest.fail("must stay offline"))
    chat.input.setText("<img src='example'>状态")
    chat.send_message()
    assert "饱腹" in chat.history.toPlainText() and "<img" in chat.history.toPlainText()
    assert b"dummy-offline" not in encode(panel.j) and b"example" not in encode(panel.j)
    chat.mode.setCurrentIndex(1)
    assert "饱腹" not in chat.history.toPlainText() and not chat.messages


def test_provider_data_shapes_and_no_server_history():
    data = json.dumps(
        {
            "output": [
                {"type": "reasoning"},
                {"type": "message", "content": [{"type": "output_text", "text": "你好"}]},
            ]
        }
    ).encode()
    assert response_text("OpenAI", data) == "你好"
    assert payload("OpenAI", [])["store"] is False
    assert response_text("DeepSeek", b'{"choices":[{"message":{"content":"hello"}}]}') == "hello"
    with pytest.raises(ValueError):
        response_text("OpenAI", b'{"output":[]}')


def test_manual_gravity_off_drag_snaps_and_returns_idle(pet):
    c = pet.companion
    c.option("gravity", False)
    c.option("snap", True)
    area = pet.screen().availableGeometry()
    pet.move(area.left() + 108, area.top() + 100)
    QTest.mousePress(pet, Qt.LeftButton, pos=QPoint(150, 130))
    QTest.mouseMove(pet, QPoint(50, 125), delay=5)
    QTest.mouseRelease(pet, Qt.LeftButton, pos=QPoint(150, 130))
    assert pet.state_machine.current == PetState.IDLE and not pet._physics_timer.isActive()
    assert pet.x() == area.left()


def test_flight_frozen_by_pause_then_resumes_and_recovers(pet):
    c = pet.companion
    p0 = pet.pos()
    c.fly()
    assert pet.state_machine.current == PetState.FLY and c.flight
    c.frame(0.5)
    assert pet.pos() != p0
    pet._toggle_pause()
    pos = pet.pos()
    pet._tick()
    assert pet.pos() == pos
    pet._toggle_pause()
    for _ in range(20):
        c.frame(0.1)
    assert not c.flight and pet.state_machine.current == PetState.IDLE
    assert pet.y() == p0.y() and pet._blink_timer.isActive()


@pytest.mark.parametrize("key", ["tea", "bread", "cake", "read", "left", "right"])
def test_special_art_has_transparent_padding_and_stable_canvas(pet, key):
    frame = pet.companion.special_frame(key)
    assert not frame.isNull() and frame.width() == frame.height() == pet.assets.canvas_size
    image = frame.toImage()
    assert (
        image.pixelColor(0, 0).alpha() == image.pixelColor(frame.width() - 1, frame.height() - 1).alpha() == 0
    )
    assert image.pixelColor(frame.width() // 2, frame.height() // 2).alpha() > 180


def test_walk_away_from_edge_and_turn_on_reaching_limit(pet):
    area = pet.screen().availableGeometry()
    left = area.left() + 12
    pet.move(left, area.top())
    assert pet._request_walk(WalkDirection.RIGHT, target_steps=5)
    pet._tick_walk(2)
    assert pet.walk_session
    pet._stop_walk("test")
    pet.move(left + 16, area.top())
    assert pet._request_walk(WalkDirection.LEFT)
    for _ in range(20):
        if not pet.walk_session:
            break
        pet._tick_walk(60)
    assert pet.state_machine.current == PetState.TURN and pet.x() == left


def test_offline_only_behavior_and_happy_interruption(pet):
    c = pet.companion
    old = pet.y()
    c.fly()
    c.frame(1.075)
    assert pet.y() < old
    assert pet._window_memory_snapshot().y == old
    pet._on_pet_action("happy")
    assert not c.flight and pet.y() == old and pet.state_machine.current == PetState.HAPPY_ENTER
    pet._reset_state()
    c.feed("bread")
    assert c.pose == "bread" and pet.state_machine.current == PetState.EAT
    c.frame(3)
    assert not c.pose and pet.state_machine.current == PetState.IDLE


def test_worn_pin_is_inside_hat_and_persists(panel, pet):
    panel.navigate(1)
    panel.pin_buttons["butterfly"].click()
    c = pet.companion
    assert not c.pin.isHidden()
    for name in ("tea", "left", "read", "cake"):
        pet._set_scaled_pixmap(c.special_frame(name))
        assert pet.rect().contains(c.pin.geometry())
        assert c.pin.geometry().center().y() < pet.height() * 0.25
    c.flush()
    assert read_save(c.store.path).pin == "butterfly" and c.data.coins == 5
    panel.pin_buttons["plain"].click()
    assert c.pin.isHidden()


def test_large_due_and_panel_checklist_edit(panel):
    panel.j.trip = {"index": 0, "due": 10**10}
    panel.navigate(2)
    assert panel.trip_bar.value() == 0
    panel.navigate(4)
    assert panel.task_time.maximumDate().year() == 2199
    panel.task.setText("first")
    panel.add_task()
    panel.check_task(0)
    panel.edit_task(0)
    panel.task.setText("new")
    panel.add_task()
    assert len(panel.j.errands) == 1
    assert panel.j.errands[0]["text"] == "new"
    assert panel.j.errands[0]["done"] and panel.j.errands[0]["rewarded"]
    panel.edit_task(0)
    panel.delete_task(0)
    assert panel._editing_task is None


def test_topmost_panel_follows_pet_and_survives_hide(panel, pet, app):
    assert panel.windowFlags() & Qt.WindowStaysOnTopHint
    pet._set_always_on_top(False)
    app.processEvents()
    assert not panel.windowFlags() & Qt.WindowStaysOnTopHint
    pet._set_always_on_top(True)
    assert panel.windowFlags() & Qt.WindowStaysOnTopHint
    panel.toggle_pet()
    app.processEvents()
    assert panel.isVisible() and not pet.isVisible()
    panel.toggle_pet()
    assert pet.isVisible() and panel.isVisible()


def test_cancel_close_on_write_failure_reopens_settings(pet, panel, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    c = pet.companion
    c.mark()
    with monkeypatch.context() as context:
        context.setattr(c, "flush", lambda: False)
        context.setattr(QMessageBox, "warning", lambda *args: QMessageBox.Cancel)
        assert not pet.close()
        assert panel.isVisible() and panel.current == 7 and not c.closing
    assert c.flush()


def test_chat_escapes_rich_text_and_cancels_pending_reply(panel, monkeypatch):
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtNetwork import QNetworkReply, QNetworkRequest

    panel.navigate(5)
    chat = panel.chat_pane

    class FakeReply(QObject):
        finished = Signal()
        downloadProgress = Signal(int, int)
        aborted = False

        def abort(self):
            self.aborted = True
            self.finished.emit()

        def error(self):
            return QNetworkReply.NoError

        def attribute(self, key):
            return 200

        def readAll(self):
            return b'{"output_text":"<b>reply</b>"}'

    sent = []

    def post(request, data):
        assert (
            request.attribute(QNetworkRequest.RedirectPolicyAttribute) == QNetworkRequest.ManualRedirectPolicy
        )
        assert request.url().host() == "api.openai.com"
        sent.append(json.loads(data))
        return FakeReply()

    monkeypatch.setenv("ELAINA_SOURCE_OPENAI_API_KEY", "offline-test")
    monkeypatch.setattr(chat.network, "post", post)
    chat.input.setText("本地内容")
    chat.send_message()
    chat.setup.cloud = "OpenAI"
    chat.mode.setCurrentIndex(1)
    assert chat.provider() == "OpenAI"
    chat.input.setText("first")
    chat.send_message()
    reply = chat.reply
    assert len(sent) == 1 and sent[0]["input"] == [{"role": "user", "content": "first"}]
    reply.finished.emit()
    assert "<b>reply</b>" in chat.history.toPlainText()
    chat.input.setText("second")
    chat.send_message()
    pending = chat.reply
    chat.mode.setCurrentIndex(0)
    assert chat.reply is None and pending.aborted and not chat.messages
    assert "reply" not in chat.history.toPlainText()
    assert not chat.timeout.isActive()


def test_idle_simulation_walks_rests_and_avoids_physics_deadlocks(pet, monkeypatch):
    # Exercise ten simulated minutes in sub-second steps, without sleeping.
    import src.pet_window as runtime

    clock = [time.monotonic()]
    monkeypatch.setattr(runtime.time, "monotonic", lambda: clock[0])
    pet.behavior.rng.seed(7)
    pet.move(200, 20)
    seen = set()
    for step in range(3000):
        clock[0] += 0.2
        pet._tick()
        if step % 4 == 0:
            pet._consider_behavior()
        seen.add(pet.state_machine.current)
        assert pet.screen().availableGeometry().intersects(pet.frameGeometry())
        assert not pet.current_render_pixmap().isNull()
    assert seen & {PetState.WALK_LEFT, PetState.WALK_RIGHT}
    assert {PetState.IDLE, PetState.SIT, PetState.SLEEP} <= seen


def test_low_energy_causes_rest_unless_autonomy_off(pet):
    pet.companion.data.energy = 5
    pet._set_auto_behavior(False)
    pet._last_activity -= 60
    pet._consider_behavior()
    assert pet.state_machine.current == PetState.IDLE
    pet._set_auto_behavior(True)
    pet._last_activity -= 60
    pet._consider_behavior()
    assert pet.state_machine.current == PetState.SLEEP_ENTER


def test_active_timer_can_be_paused_and_resumed_via_tray(pet):
    menu = next(a.menu() for a in pet.tray_menu.actions() if a.text() == "专注计时")
    pet._start_focus_timer(60, "专注")
    menu.aboutToShow.emit()
    next(a for a in menu.actions() if a.text() == "暂停计时").trigger()
    assert pet.companion.data.timer["paused"] > 0 and not pet.focus_timer.active
    menu.aboutToShow.emit()
    next(a for a in menu.actions() if a.text() == "继续计时").trigger()
    assert pet.focus_timer.active


def test_reassigned_card_can_be_revealed_after_rapid_restart(panel):
    panel.navigate(3)
    card = panel.tiles[0]
    old = panel.deck[0]
    panel.flip(0)
    card.transition.setCurrentTime(85)
    assert 0 < card.turn < 1
    panel.restart()
    panel.deck[0] = (old + 1) % 6
    panel.paint_game()
    assert card.turn == 0
    panel.flip(0)
    card.transition.setCurrentTime(card.transition.duration())
    assert card.turn == 1
    assert card.face is panel.faces[panel.deck[0]]
    panel.pair.clear()
    panel.paint_game()
    card.transition.setCurrentTime(90)
    panel.j.options["effects"] = False
    panel.paint_game()
    assert card.turn == 0
    panel.j.options["effects"] = True
    panel.flip(0)
    card.transition.setCurrentTime(card.transition.duration())
    assert card.turn == 1


def test_home_action_names_follow_state(panel, pet):
    for action, label, state in (("sit", "起身", PetState.SIT), ("sleep", "唤醒", PetState.SLEEP)):
        pet._reset_state()
        panel.act(action)
        pet.player.update(2000)
        assert pet.state_machine.current == state
        panel.live()
        assert panel.home_buttons[action].text() == label
        panel.act(action)
        pet.player.update(2500)
        panel.live()
        assert panel.home_buttons[action].text() != label


def test_context_and_tray_presets_never_replace_active_or_paused_timer(pet):
    c = pet.companion
    for parent in (pet.tray_menu, pet._create_pet_context_menu()):
        menu = next(a.menu() for a in parent.actions() if a.text() == "专注计时")
        presets = [a for a in menu.actions() if a.text().endswith("分钟")]
        assert len(presets) == 3
        pet._start_focus_timer(60, "专注")
        menu.aboutToShow.emit()
        assert all(not a.isEnabled() for a in presets)
        c.pause_timer()
        menu.aboutToShow.emit()
        assert all(not a.isEnabled() for a in presets)
        pet._cancel_focus_timer()
        menu.aboutToShow.emit()
        assert all(a.isEnabled() for a in presets)


def test_badge_draws_paused_and_running_timer_without_touching_input(panel, pet, app):
    c = pet.companion
    pet._start_focus_timer(180 * 60, "专注")
    panel.navigate(7)
    app.processEvents()
    assert c.badge.isVisible() and c.badge.status[0].startswith(("180:", "179:"))
    assert c.badge.testAttribute(Qt.WA_TransparentForMouseEvents)
    c.pause_timer()
    assert c.badge.status[1] and not c.badge.grab().isNull()
    c.option("counter", False)
    assert not c.badge.isVisible()
    c.option("counter", True)
    c.pause_timer()
    assert c.badge.isVisible() and not c.badge.status[1]
    pet._cancel_focus_timer()
    assert not c.badge.isVisible()


def test_head_stroke_needs_reversals_and_respects_cooldown():
    from src.interaction import HeadStroke

    detector = HeadStroke()

    def sweep(t, y=0.3):
        return [detector.move(x, y, t + i * 0.12) for i, x in enumerate((0.24, 0.69, 0.26, 0.71))]

    assert not any(detector.move(x, 0.35, x) for x in (0.2, 0.4, 0.57, 0.8))
    assert not any(sweep(2, 0.77))
    assert sweep(3) == [False, False, False, True]
    assert not any(sweep(4))
    assert any(sweep(9))


def test_gentle_pet_gesture_and_idle_lines(pet, monkeypatch):
    now = [time.monotonic()]
    monkeypatch.setattr("src.companion.time.monotonic", lambda: now[0])
    c = pet.companion
    c.option("petting", False)

    def sweep():
        for x in (0.22, 0.64, 0.23, 0.66):
            now[0] += 0.11
            c.stroke_hat(QPoint(int(x * pet.width()), int(0.26 * pet.height())))

    sweep()
    assert c.data.bond == 0
    c.option("petting", True)
    sweep()
    assert c.data.bond == 1 and pet.state_machine.current == PetState.HAPPY_ENTER
    pet._reset_state()
    pet._bubble_timer.stop()
    c._talk_at = now[0] - 10
    c.data.food = 25
    pet._last_activity = now[0] - 15
    c.option("silent", True)
    c.ambient_line()
    assert not pet._bubble_timer.isActive()
    c.option("silent", False)
    now[0] += 10
    c.ambient_line()
    assert pet._bubble.text() in pet.dialogue_config["bubbles"]["hungry"]
    assert c._talk_at >= now[0] + 25 * 60


def test_day_night_choice_controls_real_art_and_survives_reload(panel, pet):
    c = pet.companion
    for scene in ("twilight", "morning"):
        panel.navigate(7)
        panel.scene_choice.setCurrentIndex(panel.scene_choice.findData(scene))
        panel.navigate(0)
        assert panel.scene == scene
        assert not panel.hero.image.isNull()
        assert c.flush() and read_save(c.store.path).options["scene"] == scene
    assert panel.morning.cacheKey() != panel.backdrop.cacheKey()


def test_reading_and_tea_effects_can_be_disabled(pet):
    c = pet.companion
    assert c.show_pose("read")
    for _ in range(36):
        c.frame(0.1)
    assert c.overlay.isVisible() and 0 < c.overlay.turn < 1
    assert not c.overlay.grab().isNull()
    c.option("effects", False)
    c.frame(0.1)
    assert not c.overlay.isVisible()
    c.option("effects", True)
    c.feed("tea")
    c.frame(0.1)
    assert c.overlay.pose == "tea" and c.overlay.isVisible()
    assert not c.overlay.grab().isNull()


def test_notification_click_opens_home_instead_of_private_list(pet, monkeypatch):
    opened = []
    monkeypatch.setattr(pet.companion, "open", opened.append)
    pet.tray.messageClicked.emit()
    assert opened == [0]


def test_startup_matches_only_current_executable(tmp_path, monkeypatch):
    import sys

    from src.startup_manager import StartupManager

    item = StartupManager("ElainaDesktopPetSource", tmp_path / "main.py")
    assert item.matches(item._command())
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "New location" / "ElainaDesktopPetSource.exe"))
    assert not item.matches(str(tmp_path / "ElainaDesktopPetSource.exe"))
    assert item.matches(item._command().upper())
    assert not item.matches(item._command() + " --other")


def test_courier_navigation_keyboard_pause_and_reward(panel, app, monkeypatch):
    from src.airmail import DURATION

    panel.navigate(3)
    panel.switch_game(1)
    game = panel.courier
    app.processEvents()
    assert game.isVisible() and not panel.memory_board.isVisible()
    assert not game.grab().isNull()
    panel.mail_button.click()
    assert game.run.state == "running" and game.clock.isActive()
    assert panel.mail_button.text() == "暂停"
    QTest.keyPress(game, Qt.Key_Down)
    assert game.keys
    QTest.keyRelease(game, Qt.Key_Down)
    assert not game.keys
    QTest.keyClick(game, Qt.Key_Space)
    assert not game.clock.isActive() and game.run.state == "paused"
    panel.mail_button.click()
    panel.navigate(4)
    assert not game.clock.isActive() and game.run.state == "paused"
    panel.navigate(3)
    panel.mail_button.click()
    panel.switch_game(0)
    assert not game.clock.isActive() and game.run.state == "paused"
    panel.switch_game(1)
    panel.mail_button.click()
    panel.hide()
    assert not game.clock.isActive() and game.run.state == "paused"
    panel.show()
    panel.mail_button.click()
    game.run.elapsed = DURATION - 0.012
    game.run.score = 30
    game.last -= 0.05
    coins = panel.j.coins
    game.frame()
    assert not game.clock.isActive() and game.run.state == "finished"
    game.frame()
    assert panel.j.best_mail == 30 and panel.j.coins == coins + 10
    assert not game.grab().isNull()
    panel.mail_button.click()
    assert game.run.state == "running" and game.run.score == 0
    panel.quest("game")
    assert panel.memory_board.isVisible() and not game.clock.isActive()


def test_theme_switch_preserves_task_draft_chat_and_settings(panel, pet):
    c = pet.companion
    panel.navigate(4)
    panel.task.setText("未提交的草稿")
    panel.navigate(5)
    panel.chat_pane.input.setText("本地草稿")
    history = panel.chat_pane.history.toPlainText()
    panel.navigate(7)
    panel.theme_choice.setCurrentIndex(panel.theme_choice.findData("night"))
    assert panel.dark
    assert panel.task.text() == "未提交的草稿" and panel.chat_pane.input.text() == "本地草稿"
    assert history == panel.chat_pane.history.toPlainText()
    for i in range(8):
        panel.navigate(i)
        assert not panel.grab().isNull()
    assert c.flush() and read_save(c.store.path).options["theme"] == "night"
    c.option("theme", "light")
    assert not panel.dark and panel.theme_choice.currentData() == "light"


def test_audio_is_opt_in_and_quiet_disables_effects(pet, monkeypatch):
    c = pet.companion
    calls = []
    monkeypatch.setattr(c.sounds, "play", calls.append)
    c.magic()
    c.notify("测试")
    assert not calls
    c.option("game_sound", True)
    c.magic()
    c.notify("测试")
    assert calls == ["magic"]
    c.option("chime", True)
    c.notify("测试")
    assert calls == ["magic", "chime"]
    pet._start_focus_timer(300, "专注")
    c.magic()
    c.notify("测试")
    assert calls == ["magic", "chime"]
    c.option("silent", True)
    pet._cancel_focus_timer()
    c.notify("测试")
    c.magic()
    assert calls == ["magic", "chime"]


def test_manifest_has_only_runtime_assets(pet):
    from src.resources import runtime_paths

    manifest = runtime_paths(pet.root)
    assert all("backup" not in str(p).lower() and p.parts[0] in ("assets", "config") for p in manifest)
    assert len([p for p in manifest if p.suffix == ".wav"]) == 2
    for clip in pet.player.clips.values():
        assert all(
            pet.assets.frame_path(clip.source, i).relative_to(pet.root) in manifest for i in clip.sequence
        )


def test_isolated_window_disables_tray_and_startup(tmp_path, app):
    w = create_window(tmp_path, isolated=True)
    assert not w.startup_manager.available and not w.tray.isVisible()
    w.close()


@pytest.mark.parametrize("location", ["left", "center", "right"])
def test_dock_synthetic_negative_monitor_and_small_screens(location):
    from PySide6.QtCore import QRect, QSize

    from src.screen_layout import dock_position

    area = QRect(-1700, -300, 1700, 920)
    size = QSize(330, 330)
    origin = dock_position(area, size, location)
    assert area.contains(QRect(origin, size))
    assert origin.y() == area.bottom() + 1 - 330 - 18
    assert dock_position(area, QSize(2500, 1200), location) == area.topLeft()


def test_dock_from_settings_interrupts_motion_and_restores_visibility(panel, pet):
    area = pet.screen().availableGeometry()
    panel.navigate(7)
    assert panel.screen_choice.count() == len(QApplication.screens())
    pet.companion.fly()
    pet.companion.frame(0.32)
    assert pet.companion.flight
    panel.dock_choice.setCurrentIndex(2)
    panel.dock_pet()
    assert not pet.companion.flight and pet.x() == area.left() + 36
    pet.companion.toggle()
    panel.dock_choice.setCurrentIndex(1)
    panel.dock_pet()
    assert pet.isVisible() and abs(area.center().x() - pet.geometry().center().x()) <= 1


@pytest.mark.parametrize("from_file", ["backup", "rollback"])
def test_failed_import_from_internal_snapshots_leaves_all_files_intact(pet, monkeypatch, from_file):
    from src import journal

    c = pet.companion
    c.data.coins = 101
    c.mark()
    assert c.flush()
    store = c.store
    store.backup.write_bytes(encode(Journal(coins=23)))
    store.rollback.write_bytes(encode(Journal(coins=57)))
    previous = {p: p.read_bytes() for p in (store.path, store.backup, store.rollback)}
    replace = journal.os.replace

    def locked(src, dst):
        if dst == store.path:
            raise PermissionError("locked")
        replace(src, dst)

    monkeypatch.setattr(journal.os, "replace", locked)
    with pytest.raises(PermissionError):
        c.import_from(getattr(store, from_file))
    assert c.data.coins == 101
    assert all(path.read_bytes() == raw for path, raw in previous.items())
    monkeypatch.setattr(journal.os, "replace", replace)
    c.import_from(getattr(store, from_file))
    assert c.data.coins == (57 if from_file == "rollback" else 23)
    assert read_save(store.rollback).coins == 101


def test_committed_recovery_keeps_named_snapshot_if_last_rename_fails(pet, monkeypatch):
    from src import journal

    c = pet.companion
    c.data.coins = 24
    store = c.store
    store.rollback.write_bytes(encode(Journal(coins=66)))
    replace = journal.os.replace

    def locked(src, dst):
        if dst == store.rollback:
            raise PermissionError("locked")
        replace(src, dst)

    monkeypatch.setattr(journal.os, "replace", locked)
    c.import_from(store.rollback)
    assert read_save(store.path).coins == c.data.coins == 66
    (previous,) = store.path.parent.glob("before-import-*.json")
    assert read_save(previous).coins == 24
    assert previous.name in c.error


@pytest.mark.parametrize(
    "name",
    [
        "journal-v1.json",
        "journal-v1.backup.json",
        "before-import.json",
        "Session.lock",
        "window-layout-v1.json",
        "runtime-preferences-v1.json",
    ],
)
def test_export_cannot_replace_runtime_files(pet, name):
    with pytest.raises(ValueError):
        pet.companion.export_to(pet.companion.store.path.with_name(name))


def test_overdue_focus_is_counted_on_scheduled_day_not_login(pet, panel):
    c = pet.companion
    due = int(time.time()) - 86400 * 2
    c.data.timer = {"label": "专注", "seconds": 25 * 60, "due": due, "paused": 0}
    c.resume_timer()
    assert c.data.focus_days == {today(due): 25}
    assert c.data.daily.get("focus", 0) == 0
    panel.navigate(6)
    assert panel.week_box.isVisible()
    assert "25 分钟" in panel.week_total.text()
    assert not panel.grab().isNull()


def test_game_cache_reused_across_frames_and_refreshed_on_resize(panel, app):
    panel.navigate(3)
    panel.switch_game(1)
    app.processEvents()
    game = panel.courier
    game.grab()
    before = game._sky_cache.cacheKey()
    game.grab()
    assert before == game._sky_cache.cacheKey()
    panel.resize(panel.width() + 30, panel.height())
    app.processEvents()
    game.grab()
    assert before != game._sky_cache.cacheKey()


def test_full_checklist_reuses_rows_and_keeps_edit_target_after_deletion(panel, app):
    from PySide6.QtWidgets import QCheckBox, QLabel, QPushButton

    panel.navigate(4)
    for i in range(100):
        assert panel.j.add(f"任务 {i}", int(time.time()) + 600 if i == 1 else 0)
    panel.c.mark()
    app.processEvents()
    layout = panel.task_list
    assert layout.count() == 100
    first = layout.itemAt(0).widget()
    second = layout.itemAt(1).widget()
    last = layout.itemAt(99).widget()
    checkbox = second.findChild(QCheckBox)
    text = next(child for child in second.findChildren(QLabel) if child.text() == "任务 1")
    for _ in range(3):
        app.processEvents()
    panel._pages[4].verticalScrollBar().setValue(3500)
    assert panel._pages[4].verticalScrollBar().value() == 3500
    checkbox.click()
    app.processEvents()
    assert layout.itemAt(0).widget() is first
    assert layout.itemAt(1).widget() is second
    assert layout.itemAt(99).widget() is last
    assert panel._pages[4].verticalScrollBar().value() == 3500
    assert text.font().strikeOut() and checkbox.isChecked() and panel.j.errands[1]["done"]
    assert panel.j.totals["task"] == 1
    panel.delete_task(0)
    assert layout.count() == 99 and layout.itemAt(0).widget().findChild(QCheckBox).isChecked()
    first = layout.itemAt(0).widget()
    edit = next(b for b in first.findChildren(QPushButton) if b.toolTip() == "编辑待办")
    edit.click()
    assert panel.task.text() == "任务 1" and panel.repeat.currentIndex() == 1
    panel.finish_edit()
    panel.undo_delete()
    assert layout.count() == 100 and panel.j.errands[0]["text"] == "任务 0"
    assert layout.itemAt(1).widget().findChild(QCheckBox).isChecked()


def test_task_row_reminder_changes_and_dark_icons(panel, app):
    from PySide6.QtWidgets import QCheckBox, QLabel, QPushButton

    panel.navigate(4)
    panel.c.option("theme", "night")
    panel.task.setText("小事")
    panel.add_task()
    app.processEvents()
    card = panel.task_list.itemAt(0).widget()
    edit = next(b for b in card.findChildren(QPushButton) if b.toolTip() == "编辑待办")

    def color(button):
        image = button.icon().pixmap(36, 36).toImage()
        pixels = (image.pixelColor(x, y) for x in range(image.width()) for y in range(image.height()))
        return max(pixels, key=lambda col: col.alpha()).name()

    assert color(edit) == "#c9a7f4"
    panel.c.option("theme", "light")
    assert color(edit) == "#7353ae"
    panel.edit_task(0)
    panel.repeat.setCurrentIndex(2)
    panel.add_task()
    assert any(t.text().startswith("每天") and t.isVisible() for t in card.findChildren(QLabel))
    panel.edit_task(0)
    panel.repeat.setCurrentIndex(0)
    panel.task.setText("改名")
    panel.add_task()
    assert card.findChild(QCheckBox).accessibleName() == "完成 改名"
    assert not any(t.text().startswith("每天") and t.isVisible() for t in card.findChildren(QLabel))
    panel.delete_task(0)
    assert panel.task_list.count() == 0
    panel.undo_delete()
    assert panel.task_list.count() == 1 and panel.j.errands[0]["text"] == "改名"


def test_full_diary_updates_text_without_rebuilding_existing_labels(panel):
    for i in range(60):
        panel.j.record(f"第 {i} 项")
    panel.navigate(6)
    assert panel.events.count() == 60
    newest = panel.events.itemAt(0).widget()
    oldest = panel.events.itemAt(59).widget()
    panel.j.record("刚刚完成")
    panel.c.mark()
    assert panel.events.itemAt(0).widget() is newest and newest.text().endswith("刚刚完成")
    assert panel.events.itemAt(59).widget() is oldest and oldest.text().endswith("第 1 项")
    panel.j.events.clear()
    panel.c.mark()
    assert panel.events.count() == 1 and "回忆" in panel.events.itemAt(0).widget().text()


def test_unicode_task_and_nickname_edit_roundtrip_without_utf16_truncation(panel):
    name = "旅" + "🌠" * 15
    title = "001" + "🌠" * 77
    panel.c.option("nickname", name)
    panel.navigate(7)
    assert panel.nickname.text() == name
    panel.rename()
    assert panel.j.options["nickname"] == name
    panel.nickname.setText(name + "超")
    panel.rename()
    assert panel.j.options["nickname"] == name
    panel.j.add(title)
    panel.navigate(4)
    panel.edit_task(0)
    assert panel.task.text() == title
    panel.repeat.setCurrentIndex(2)
    panel.add_task()
    assert panel.j.errands[0]["text"] == title
    panel.edit_task(0)
    panel.task.setText("📚" * 81)
    panel.add_task()
    assert panel._editing_task is not None and "80" in panel.toast.text()
    assert panel.j.errands[0]["text"] == title
    panel.task.setText("阅读 👩‍💻")
    panel.add_task()
    assert panel.j.errands[0]["text"] == "阅读 👩‍💻"
    assert panel.c.flush() and read_save(panel.c.store.path) == panel.j


@pytest.mark.parametrize("daily", [False, True])
def test_rename_keeps_checked_reminder_without_rearming_it(panel, daily):
    from datetime import datetime

    due = int(time.time()) + 4512
    when = datetime.fromtimestamp(due)
    minute = when.hour * 60 + when.minute if daily else -1
    panel.j.add("标题", due, minute)
    panel.navigate(4)
    panel.check_task(0)
    saved = panel.j.errands[0].copy()
    panel.edit_task(0)
    panel.task.setText("只改名称")
    panel.add_task()
    assert panel.j.errands[0] == dict(saved, text="只改名称")
    assert panel.j.totals["task"] == 1
    panel.edit_task(0)
    panel.task_time.setDateTime(panel.task_time.dateTime().addSecs(3600))
    panel.add_task()
    assert not panel.j.errands[0]["done"]
    assert panel.j.errands[0]["due"] != saved["due"]


def test_reminder_firing_during_title_edit_is_not_replayed(panel):
    due = int(time.time()) + 3650
    panel.j.add("旧标题", due)
    panel.navigate(4)
    panel.edit_task(0)
    panel.j.advance(due + 1)
    panel.task.setText("新标题")
    panel.add_task()
    assert panel.j.errands[0]["text"] == "新标题"
    assert not panel.j.errands[0]["due"]
    assert panel.j.inbox == ["旧标题"]


def test_undo_is_single_use_informs_when_full_and_clears_after_import(panel, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    panel.navigate(4)
    for i in range(100):
        assert panel.j.add(str(i))
    panel.c.mark()
    panel.delete_task(0)
    panel.undo_delete()
    panel.delete_task(0)
    panel.task.setText("补满")
    panel.add_task()
    panel.undo_delete()
    assert len(panel.j.errands) == 100 and "已满" in panel.toast.text()
    panel.delete_task(0)
    panel.undo_delete()
    assert panel.deleted is None
    panel.delete_task(0)
    foreign = tmp_path / "empty.json"
    foreign.write_bytes(encode(Journal()))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(foreign), "JSON"))
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
    panel.import_data()
    assert panel.deleted is None
    panel.undo_delete()
    assert not panel.j.errands


def test_chat_long_unicode_never_silently_truncates_or_sends(panel):
    panel.navigate(5)
    chat = panel.chat_pane
    before = chat.history.toPlainText()
    text = "📔" * 1601
    chat.input.setText(text)
    chat.send_message()
    assert chat.input.text() == text and chat.history.toPlainText() == before
    assert "1600" in chat.status.text()


def test_offline_guide_search_jump_and_return_preserve_drafts(panel, app):
    panel.navigate(4)
    panel.task.setText("这里是私人草稿")
    panel.open_guide()
    app.processEvents()
    guide = panel.guide
    assert panel.stack.currentWidget() is guide and panel.help_button.isChecked()
    assert panel.title.text() == "使用帮助" and guide.matches[0][0] == 4
    guide.search.setText("私人草稿")
    assert not guide.matches and guide.empty.isVisible()
    guide.search.setText("穿透 找回")
    assert guide.matches and guide.matches[0][0] == 7
    QTest.keyClick(guide.search, Qt.Key_Return)
    assert panel.current == 7 and panel.nav[7].isChecked()
    assert not panel._checks["click_through"].isChecked()
    panel.navigate(4)
    panel.help_button.click()
    assert panel.guide is guide and not guide.search.text()
    QTest.keyClick(guide.search, Qt.Key_Escape)
    assert panel.isVisible() and panel.current == 4 and panel.nav[4].isChecked()
    assert panel.task.text() == "这里是私人草稿"


def test_offline_guide_does_not_send_or_resume_games(panel, app):
    panel.navigate(3)
    panel.switch_game(1)
    panel.mail_button.click()
    assert panel.courier.clock.isActive()
    panel.c.option("theme", "night")
    panel.open_guide()
    app.processEvents()
    assert not panel.courier.clock.isActive()
    guide = panel.guide
    guide.search.setText("openai")
    assert [page for page, _ in guide.matches] == [5]
    guide.search.returnPressed.emit()
    assert panel.current == 5 and panel.chat_pane.reply is None
    assert panel.chat_pane.mode.currentIndex() == 0
    panel.open_guide()
    guide.search.setText("备份")
    assert guide.matches[0][0] == 7
    panel.open_guide()
    assert panel.stack.currentWidget() is panel._pages[5]
    panel.navigate(3)
    assert not panel.courier.clock.isActive()


@pytest.mark.parametrize("theme", ["light", "night"])
def test_short_window_keeps_every_sidebar_action_reachable(panel, app, theme):
    from PySide6.QtWidgets import QScrollArea

    panel.c.option("theme", theme)
    side = panel.nav[0].parentWidget()
    scroll = side.parentWidget().parentWidget()
    assert isinstance(scroll, QScrollArea)
    for height in (520, 580, 647, 718, 520):
        panel.resize(780, height)
        for _ in range(3):
            app.processEvents()
        assert scroll.verticalScrollBar().maximum() == 0
        assert panel.show_pet.geometry().bottom() < scroll.viewport().height()
        assert panel.help_button.isVisible() and all(b.height() >= 32 for b in panel.nav)
        assert panel.nav[1].height() >= (42 if height == 718 else 32)


def test_title_bar_close_hides_guide_on_first_click(panel):
    panel.open_guide()
    assert panel.help_button.isChecked()
    assert panel.close()
    assert panel.isHidden() and panel.pet.isVisible()


def record_presented_frames(pet):
    frames = []
    display = pet.player.on_frame

    def record(clip, frame):
        frames.append((clip.source, frame))
        display(clip, frame)

    pet.player.on_frame = record
    return frames


@pytest.mark.parametrize("entry", ["panel", "menu", "tray", "auto"])
def test_seated_sleep_never_shows_standing_frames(panel, pet, entry):
    pet._on_pet_action("sit")
    pet.player.update(800)
    assert pet.state_machine.current == PetState.SIT
    frames = record_presented_frames(pet)
    if entry == "panel":
        panel.home_buttons["sleep"].click()
    elif entry == "menu":
        pet._on_pet_action("sleep")
    elif entry == "tray":
        next(a for a in pet._tray_interactions.actions() if a.text() == "睡觉").trigger()
    else:
        pet._start_request(PetState.SLEEP_ENTER, "autonomous sleep")
    assert pet.state_machine.current == PetState.SLEEP
    assert frames == [("sleep", 9)]
    pet.player.update(2200)
    assert pet.state_machine.current == PetState.SLEEP
    assert frames and ("sleep", 9) in frames
    assert set(frames) == {("sleep", 9), ("sleep", 8)}
    assert not pet._pending_steps
    assert (pet._auto_rest_until is not None) == (entry == "auto")
    assert pet._request_wake()
    pet.player.update(2100)
    assert pet.state_machine.current == PetState.IDLE


def test_sleep_requested_mid_sit_finishes_descent_and_can_be_cancelled(pet):
    pet._on_pet_action("sit")
    pet.player.update(160)
    frames = record_presented_frames(pet)
    pet._on_pet_action("sleep")
    pet.player.update(2600)
    assert pet.state_machine.current == PetState.SLEEP
    assert frames[:3] == [("sit", 3), ("sit", 4), ("sit", 5)]
    assert frames[3] == ("sleep", 9)
    assert set(frames[3:]) <= {("sleep", 9), ("sleep", 8)}
    pet._reset_state()
    pet._on_pet_action("sit")
    pet._on_pet_action("sleep")
    pet._request_sit_stand()
    pet.player.update(2600)
    assert pet.state_machine.current == PetState.IDLE and not pet._pending_steps


@pytest.mark.parametrize("preparing", [False, True])
def test_sleep_interrupts_stand_without_losing_later_stand_request(pet, preparing):
    pet._on_pet_action("sit")
    pet.player.update(800)
    pet.player.play("sit")
    if preparing:
        pet.player.update(280)
    pet._request_sit_stand()
    frames = record_presented_frames(pet)
    pet._on_pet_action("sleep")
    assert not pet._sit_prepare_timer.isActive() and not pet._sit_exit_requested
    pet._finish_sit_prepare()
    pet.player.update(2400)
    assert pet.state_machine.current == PetState.SLEEP
    assert set(frames) == {("sleep", 9), ("sleep", 8)}
    pet._request_wake()
    pet.player.update(2100)
    pet._on_pet_action("sit")
    pet.player.update(720)
    pet._request_sit_stand()
    pet.player.update(1100)
    assert pet.state_machine.current == PetState.IDLE


def test_auto_sit_with_low_energy_falls_asleep_then_wakes_without_standing_first(pet):
    pet.companion.data.energy = 5
    pet._start_request(PetState.SIT_ENTER, "automatic sit")
    pet.player.update(800)
    pet._auto_rest_until = time.monotonic() - 1
    frames = record_presented_frames(pet)
    pet._consider_behavior()
    pet.player.update(2400)
    assert pet.state_machine.current == PetState.SLEEP
    assert set(frames) == {("sleep", 9), ("sleep", 8)}
    assert pet._auto_rest_until > time.monotonic()
    pet._auto_rest_until = time.monotonic() - 1
    pet._consider_behavior()
    pet.player.update(2200)
    assert pet.state_machine.current == PetState.IDLE


def test_standing_sleep_keeps_full_descent_and_manual_sit_remains_manual(pet):
    frames = record_presented_frames(pet)
    pet._on_pet_action("sleep")
    pet.player.update(1800)
    assert frames[:3] == [("sleep", 1), ("sleep", 2), ("sleep", 3)]
    pet._reset_state()
    pet.companion.data.energy = 5
    pet._on_pet_action("sit")
    pet.player.update(820)
    pet._last_activity = time.monotonic() - 200
    pet._consider_behavior()
    assert pet.state_machine.current == PetState.SIT and pet._auto_rest_until is None
