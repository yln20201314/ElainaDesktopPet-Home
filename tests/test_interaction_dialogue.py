"""Real interaction paths using temporary pet profiles and a controllable clock."""

import time

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from src.journal import AURAS, CHARMS, FOODS, TRIPS
from src.state_machine import PetState


@pytest.fixture
def clock(pet, monkeypatch):
    now = [time.monotonic()]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])

    def advance(seconds):
        now[0] += seconds

    return advance


def check(pet, category):
    assert pet._bubble.isVisible() and pet._bubble_timer.isActive()
    text = pet._bubble.text()
    assert text in pet.dialogue_config["bubbles"][category]
    return text


def tap(pet, y=0.6):
    QTest.mouseClick(pet, Qt.LeftButton, pos=QPoint(pet.width() // 2, round(pet.height() * y)))


@pytest.fixture
def narration(pet, monkeypatch):
    c = pet.companion
    c.data.options["voice"] = True
    c.japanese.mode = "auto"
    lines = []
    monkeypatch.setattr(c.japanese, "say", lines.append)
    return lines


@pytest.mark.parametrize("action,setup,category", [
    ("pat", "", "pat"), ("bread", "", "bread"), ("magic", "", "magic"),
    ("fly", "", "fly"), ("reset", "", "reset"), ("happy", "", "happy"),
    ("angry", "", "angry"), ("sit", "", "sit"), ("stand", "sit", "stand"),
    ("sleep", "", "sleep"), ("sleep", "sit", "sleep_seated"),
    ("wake", "sleep", "greeting"), ("walk_left", "", "walk_left"),
    ("walk_right", "", "walk_right"), ("walk_stop", "walk_right", "walk_stop"),
])
def test_tray_interactions_read_the_caption_exactly_once(pet, narration, action, setup, category):
    if setup:
        pet._on_pet_action(setup)
        if setup in ("sit", "sleep"):
            pet.player.update(2200)
    narration.clear()
    pet._on_tray_pet_action(action)
    assert narration == [check(pet, category)]


def test_every_dialogue_group_uses_its_actual_chinese_line(pet, narration):
    for category in pet.dialogue_config["bubbles"]:
        pet._hide_bubble()
        narration.clear()
        pet._show_random_dialogue(category)
        assert narration == [check(pet, category)], category


def test_interactions_independent_of_captions_but_respect_silence_and_privacy(pet, narration):
    c = pet.companion
    c.option("bubbles", False)
    pet._on_pet_action("happy")
    pet._on_pet_action("happy")
    assert len(narration) == 1 and narration[0] in pet.dialogue_config["bubbles"]["happy"]
    assert not pet._bubble.isVisible()
    c.option("silent", True)
    pet._on_pet_action("angry")
    c.option("silent", False)
    c.listening = True
    pet._show_random_dialogue("tap")
    c.listening = False
    c.option("voice", False)
    pet._on_pet_action("reset")
    assert len(narration) == 1
    c.data.options["voice"] = True
    c.option("bubbles", True)
    pet._show_bubble("不应朗读调试信息和个人数据")
    assert len(narration) == 1


def test_landing_and_right_placement_have_different_readings(pet, narration):
    pos = pet.rect().center()
    QTest.mousePress(pet, Qt.RightButton, pos=pos)
    QTest.mouseRelease(pet, Qt.RightButton, pos=pos - QPoint(30, 0))
    move = check(pet, "move")
    assert narration == [move] and pet.state_machine.current == PetState.IDLE
    QTest.mousePress(pet, Qt.LeftButton, pos=pos)
    pet._begin_grab(pet.mapToGlobal(pos))
    pet.player.update(450)
    grab = check(pet, "grab")
    QTest.mouseRelease(pet, Qt.LeftButton, pos=pos)
    pet._grab_ground_y = pet.y()
    pet._tick_physics()
    assert narration == [move, grab, check(pet, "land")]


def test_flight_arrival_works_when_captions_are_disabled(pet, narration, clock):
    c = pet.companion
    c.option("bubbles", False)
    c.fly()
    clock(2.2)
    c.frame(2.2)
    assert len(narration) == 2
    assert narration[0] in pet.dialogue_config["bubbles"]["fly"]
    assert narration[1] in pet.dialogue_config["bubbles"]["fly_land"]
    assert not pet._bubble.isVisible()


@pytest.mark.parametrize("initial", [True, False])
def test_changing_captions_in_flight_preserves_arrival(pet, narration, clock, initial):
    c = pet.companion
    c.option("bubbles", initial)
    c.fly()
    clock(1)
    c.option("bubbles", not initial)
    clock(1.2)
    c.frame(2.2)
    assert len(narration) == 2 and narration[-1] in pet.dialogue_config["bubbles"]["fly_land"]
    assert pet._bubble.isVisible() is not initial


def test_action_plan_reads_only_the_confirmed_action_not_private_task(panel, pet, narration):
    panel.navigate(5)
    chat = panel.chat_pane
    chat.input.setText("添加待办 私人内容，然后开心")
    chat.send_message()
    assert chat.review.isVisible() and not narration
    chat.review.confirm.click()
    assert narration == [check(pet, "happy")]
    assert "私人内容" not in narration[0]


@pytest.mark.parametrize("end", ["done", "failed", "cancelled", "idle", "disconnect"])
def test_dsh_finishes_only_its_own_reading_pose_and_uses_public_cues(pet, narration, end):
    from src.voice_lines import LINES

    c = pet.companion
    c.dsh_reaction("thinking")
    assert c.pose == "read" and narration and narration[-1] in LINES
    c.dsh_reaction("working")
    assert len(narration) == 2 and narration[-1] in LINES
    if end == "disconnect":
        c.dsh.close()
    else:
        c.dsh_reaction(end)
    assert c.pose is None and pet.state_machine.current != PetState.READ
    if end in ("done", "failed", "cancelled"):
        assert len(narration) == 3
        assert narration[-1] == pet._bubble.text() and narration[-1] in LINES
    else:
        assert len(narration) == 2


def test_focus_reading_does_not_require_dsh_and_never_reads_a_task(pet, narration):
    c = pet.companion
    c.option("quiet_focus", False)
    pet._start_focus_timer(300, "专注")
    assert c.pose == "read" and narration == ["专注计时开始"]
    c.dsh.close()
    c.dsh_reaction("done")
    assert c.pose == "read" and len(narration) == 1
    pet._cancel_focus_timer()
    pet._start_focus_timer(300, "专注", restoring=True)
    assert len(narration) == 1
    pet._cancel_focus_timer()
    c.option("quiet_focus", True)
    pet._start_focus_timer(300, "专注")
    assert len(narration) == 1


def test_dsh_does_not_speak_over_chat_or_with_background_speech_disabled(pet, narration):
    c = pet.companion
    c.option("ambient", False)
    c.dsh_reaction("thinking")
    c.dsh_reaction("working")
    c.dsh_reaction("approval")
    assert c.pose is None and not narration
    c.option("ambient", True)
    c.dsh_reaction("approval")
    assert narration == [pet._bubble.text()]


def test_quick_sit_sleep_and_click_wake_replace_the_correct_line(panel, pet, clock):
    panel.home_buttons["sit"].click()
    check(pet, "sit")
    pet.player.update(800)
    panel.home_buttons["sleep"].click()
    assert pet.state_machine.current == PetState.SLEEP and pet.player.current_frame == 9
    check(pet, "sleep_seated")
    tap(pet)
    assert pet.state_machine.current == PetState.SLEEP_EXIT
    greeting = check(pet, "greeting")
    tap(pet)
    assert pet._bubble.text() == greeting


def test_tray_and_click_stand_and_cancelled_sit_sleep(pet):
    action = next(a for a in pet._tray_interactions.actions() if a.text() == "坐下")
    action.trigger()
    check(pet, "sit")
    pet._on_pet_action("sleep")
    check(pet, "sleep_seated")
    tap(pet)
    assert not pet._pending_steps
    check(pet, "stand")
    pet.player.update(1800)
    pet._on_pet_action("sleep")
    check(pet, "sleep")
    pet._on_pet_action("wake")
    check(pet, "greeting")


def test_click_hat_body_and_anger_with_rapid_repeat(pet, clock):
    tap(pet, 0.25)
    first = check(pet, "hat")
    clock(0.12)
    tap(pet, 0.25)
    assert check(pet, "hat") == first and pet.companion.data.daily["touch"] == 1
    clock(2)
    tap(pet)
    check(pet, "tap")
    pet.emotion.anger = pet.emotion.anger_trigger
    clock(0.6)
    tap(pet)
    assert pet.state_machine.current == PetState.ANGRY_ENTER
    angry = check(pet, "angry")
    clock(0.1)
    tap(pet)
    assert check(pet, "angry") == angry


def test_repeat_button_preserves_line_voice_and_deadline(pet, clock, monkeypatch):
    said = []
    monkeypatch.setattr(pet.companion, "speak", said.append)
    pet._on_pet_action("magic")
    first = check(pet, "magic")
    pet._bubble_timer.start(800)
    clock(0.3)
    pet._on_pet_action("magic")
    assert check(pet, "magic") == first and pet._bubble_timer.remainingTime() <= 900
    assert said == [first]
    clock(2)
    pet._on_pet_action("magic")
    second = check(pet, "magic")
    assert second != first and said == [first, second]


def test_cycle_without_replacement_does_not_steer_actions(pet, clock):
    pool = pet.dialogue_config["bubbles"]["happy"]
    rng = pet.behavior.rng.getstate()
    lines = []
    for _ in range(3 * len(pool)):
        pet._show_random_dialogue("happy")
        lines.append(check(pet, "happy"))
        clock(2)
    for start in range(0, len(lines), len(pool)):
        assert set(lines[start : start + len(pool)]) == set(pool)
    assert all(a != b for a, b in zip(lines, lines[1:]))
    assert pet.behavior.rng.getstate() == rng


def test_reminder_wins_over_interactions_and_ambient_without_queueing(pet, clock, monkeypatch):
    c = pet.companion
    said = []
    monkeypatch.setattr(c, "speak", said.append)
    c.notify("专注结束，起来活动一下吧。")
    c.pat()
    c.magic()
    pet._on_pet_action("sit")
    assert pet._bubble.text() == "专注结束，起来活动一下吧。"
    assert said == [pet._bubble.text()]
    assert c.data.daily["touch"] == 1
    clock(4.2)
    pet.player.update(4200)
    assert pet.state_machine.current == PetState.SIT
    pet._hide_bubble()
    assert not pet._bubble_timer.isActive()
    pet._on_pet_action("sleep")
    check(pet, "sleep_seated")


@pytest.mark.parametrize("first", ["happy", "angry"])
def test_sleep_during_expression_exit_keeps_latest_intent_and_line(pet, first):
    pet._on_pet_action(first)
    check(pet, first)
    pet._on_pet_action("sit")
    check(pet, "sit")
    pet._on_pet_action("sleep")
    last = check(pet, "sleep")
    pet.player.update(4800)
    assert pet.state_machine.current == PetState.SLEEP and not pet._pending_steps
    assert pet._bubble.text() == last


@pytest.mark.parametrize("option", ["silent", "bubbles", "focus", "hidden", "paused"])
def test_suppressed_interactions_do_not_block_first_visible_line(pet, option):
    c = pet.companion
    if option in ("silent", "bubbles"):
        c.option(option, option == "silent")
    elif option == "focus":
        pet._start_focus_timer(300, "专注")
    elif option == "hidden":
        pet.hide()
    else:
        pet._set_pause_reason("manual", True)
    pet._show_random_dialogue("happy")
    assert not pet._bubble.isVisible() and not pet._bubble_timer.isActive()
    if option in ("silent", "bubbles"):
        c.option(option, option == "bubbles")
    elif option == "focus":
        pet._cancel_focus_timer()
    elif option == "hidden":
        pet.show()
    else:
        pet._set_pause_reason("manual", False)
    pet._on_pet_action("happy")
    check(pet, "happy")


def test_turning_off_ambient_keeps_manual_replies_and_manual_walk_stop(pet):
    c = pet.companion
    c.option("ambient", False)
    pet._hide_bubble()
    pet._last_activity = time.monotonic() - 120
    c._talk_at = 0
    c.ambient_line()
    assert not pet._bubble.isVisible()
    for command in ("walk_left", "walk_right"):
        pet._on_pet_action(command)
        check(pet, command)
        pet._on_pet_action("walk_stop")
        check(pet, "walk_stop")


def test_no_success_for_invalid_commands_or_auto_walk(pet):
    from src.walk_system import WalkDirection

    pet._hide_bubble()
    for command in ("stand", "wake", "walk_stop"):
        pet._on_pet_action(command)
    assert not pet._bubble.isVisible()
    pet._request_walk(WalkDirection.LEFT, automatic=True)
    assert not pet._bubble.isVisible()
    pet._interrupt_walk()
    pet.state_machine.request_transition(PetState.DROP_FALL, force=True)
    pet._on_pet_action("sleep")
    assert not pet._bubble.isVisible()


def test_gestures_and_real_landing(pet, clock):
    pos = pet.rect().center()
    QTest.mousePress(pet, Qt.LeftButton, pos=pos)
    clock(0.65)
    pet._begin_grab(pet.mapToGlobal(pos))
    pet.player.update(450)
    first = check(pet, "grab")
    clock(2)
    assert pet._bubble.text() == first
    QTest.mouseRelease(pet, Qt.LeftButton, pos=pos)
    pet._grab_ground_y = pet.y()
    pet._tick_physics()
    assert pet.state_machine.current == PetState.LAND_IMPACT
    check(pet, "land")
    pet._reset_state()
    pet.companion.option("gravity", False)
    QTest.mousePress(pet, Qt.LeftButton, pos=pos)
    QTest.mouseRelease(pet, Qt.LeftButton, pos=pos - QPoint(35, 12))
    check(pet, "move")


def test_quick_drag_does_not_flash_an_airborne_line_after_landing(pet):
    pos = pet.rect().center()
    pet._hide_bubble()
    QTest.mousePress(pet, Qt.LeftButton, pos=pos)
    QTest.mouseRelease(pet, Qt.LeftButton, pos=pos - QPoint(30, 0))
    assert not pet._bubble.isVisible()
    pet._grab_ground_y = pet.y()
    pet._tick_physics()
    check(pet, "land")


def test_only_completed_flights_can_reply_on_arrival(pet, clock):
    c = pet.companion
    c.fly()
    first = check(pet, "fly")
    clock(2.2)
    c.end_flight()
    assert pet._bubble.text() == first
    c.fly()
    check(pet, "fly")
    clock(2.2)
    c.frame(2.2)
    check(pet, "fly_land")


def test_expired_departure_never_claims_the_traveller_returned(panel, pet):
    panel.depart(0)
    check(pet, "trip_0")
    pet._bubble_timer.timeout.emit()
    pet.companion.frame(2.2)
    assert panel.j.trip and not pet._bubble.isVisible()


def test_departure_succeeds_while_seated_without_an_unrelated_flight(panel, pet):
    panel.act("sit")
    pet.player.update(800)
    panel.depart(1)
    assert panel.j.trip and pet.state_machine.current == PetState.SIT
    original = check(pet, "trip_1")
    panel.depart(0)
    assert panel.j.trip["index"] == 1 and pet._bubble.text() == original


def test_food_flavours_say_one_matching_line_and_consume_once(pet, monkeypatch):
    c = pet.companion
    spoken, feedback = [], []
    monkeypatch.setattr(c, "speak", spoken.append)
    c.feedback.connect(feedback.append)
    for key in FOODS:
        c.data.bag[key] = 1
        c.feed(key)
        assert spoken[-1] == feedback[-1] == check(pet, key)
        assert c.data.bag[key] == 0
    assert len(spoken) == len(FOODS) and c.data.bond == 3 * len(FOODS)
    c.feed("cake")
    assert "用完了" in pet._bubble.text() and len(spoken) == len(FOODS)


def test_successful_changes_use_specific_lines_only(panel, pet):
    c = pet.companion
    c.data.coins = 0
    pet._hide_bubble()
    c.wear("crescent")
    panel.buy("snow")
    c.data.energy = 0
    panel.depart(0)
    assert not pet._bubble.isVisible()
    c.data.coins = 500
    c.data.energy = 100
    for key in (*list(CHARMS)[1:], "plain"):
        c.wear(key)
        check(pet, "pin_" + key)
    for key in (*list(AURAS)[1:], "none"):
        panel.buy(key)
        check(pet, "aura_" + key)
    for i in range(len(TRIPS)):
        c.data.trip.clear()
        panel.depart(i)
        check(pet, f"trip_{i}")
        c.end_flight()
    assert c.data.energy == 100 - len(TRIPS) * 10


def test_all_authored_replies_render_inside_desktop_bubble(pet):
    unique = set()
    for key, lines in pet.dialogue_config["bubbles"].items():
        assert len(lines) >= 3
        for line in lines:
            assert line and line == line.strip() and line not in unique and "\n" not in line, key
            unique.add(line)
            pet._show_bubble(line)
            bubble = pet._bubble
            assert bubble.height() >= bubble.heightForWidth(bubble.width())
            assert pet.screen().availableGeometry().contains(bubble.geometry())


def test_fallback_and_invalid_lines_stay_local():
    from src.interaction import DialogueDeck

    for bad in (None, [], {}, {"bubbles": None}, {"bubbles": {"tap": "oops"}}):
        deck = DialogueDeck(bad)
        assert deck.draw("tap", "你好") == "你好"
    deck = DialogueDeck({"bubbles": {"tap": ["  你好", "你好", "", {}, None, "再见"]}})
    for _ in range(5):
        assert {deck.draw("tap"), deck.draw("tap")} == {"你好", "再见"}


def test_sweep_is_one_stroke_and_one_touch(pet, clock):
    c = pet.companion
    for x in (0.2, 0.55, 0.22, 0.62):
        c.stroke_hat(QPoint(round(x * pet.width()), round(pet.height() * 0.22)))
        clock(0.1)
    check(pet, "stroke")
    assert c.data.daily["touch"] == 1 and c.data.bond == 1


def test_hourly_chime_cannot_overwrite_a_due_task(pet, monkeypatch):
    from datetime import datetime

    class Noon(datetime):
        @classmethod
        def now(cls):
            return cls(2026, 1, 2, 12)

    c = pet.companion
    c.data.options["hourly"] = True
    c._hour = 11
    c.data.add("绝对不能显示这行", int(time.time()) - 1)
    monkeypatch.setattr("src.companion.datetime", Noon)
    spoken = []
    monkeypatch.setattr(c, "speak", spoken.append)
    c.tick()
    assert "待办" in pet._bubble.text() and "绝对" not in pet._bubble.text()
    assert spoken == [pet._bubble.text()]


def test_complete_flight_does_not_overwrite_newer_interaction(pet, clock):
    c = pet.companion
    c.fly()
    clock(0.6)
    c.wear("bow")
    pin = check(pet, "pin_bow")
    clock(1.6)
    c.frame(2.2)
    assert pet._bubble.text() == pin


def test_no_reply_for_failed_purchase_or_disabled_effects(panel, pet):
    panel.buy("bread")
    check(pet, "stock")
    pet._hide_bubble()
    pet.companion.data.coins = 0
    panel.buy("tea")
    assert not pet._bubble.isVisible()
    pet.companion.option("effects", False)
    panel.buy("starlight")
    assert not pet._bubble.isVisible()


def test_focus_finish_survives_deferred_notice_and_rewards(panel, pet, monkeypatch):
    c = pet.companion
    spoken = []
    monkeypatch.setattr(c, "speak", spoken.append)
    pet._start_focus_timer(120, "专注")
    c.data.add("私人字句", int(time.time()) - 2)
    c.tick()
    assert c._deferred and not spoken
    pet.focus_timer.deadline = time.monotonic() - 1
    pet._update_focus_timer()
    c.tick()
    panel.sign_in()
    message = pet._bubble.text()
    assert "专注结束" in message and "勿扰" in message and "私人字句" not in message
    assert c.data.signed and not c._deferred and spoken == [message]


def test_local_action_and_bubble_share_one_reply_without_echoing_chat(panel, pet, monkeypatch):
    panel.navigate(5)
    chat = panel.chat_pane
    spoken = []
    monkeypatch.setattr(pet.companion, "speak", spoken.append)
    monkeypatch.setattr(panel, "isActiveWindow", lambda: True)
    for command, category in (
        ("坐下", "sit"),
        ("起身", "stand"),
        ("坐下", "sit"),
        ("睡觉", "sleep_seated"),
        ("醒醒", "greeting"),
    ):
        chat.input.setText(command)
        chat.send_message()
        line = check(pet, category)
        assert line in chat.history.toPlainText() and spoken == [line]
        spoken.clear()
        pet.player.update(2200)
    pet._hide_bubble()
    for private in ("记住，我喜欢热可可", "我喜欢什么？", "今天的待办"):
        chat.input.setText(private)
        chat.send_message()
        assert not pet._bubble.isVisible() and not spoken


def test_unchanged_economy_and_options_with_bubbles_disabled(pet, monkeypatch):
    c = pet.companion
    c.option("bubbles", False)
    spoken = []
    monkeypatch.setattr(c, "speak", spoken.append)
    c.pat()
    c.feed("tea")
    c.wear("butterfly")
    # Feed quest pays five coins once, then the butterfly pin costs 35.
    assert c.data.bag["tea"] == 1 and c.data.bond == 4 and c.data.coins == 10
    assert not pet._bubble.isVisible() and not pet._bubble_timer.isActive()
    assert len(spoken) == 2
    c.option("bubbles", True)
    c.magic()
    check(pet, "magic")
