"""Desktop drag gestures delivered only to a temporary, off-screen pet."""

import time

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QContextMenuEvent, QMouseEvent
from PySide6.QtWidgets import QApplication

from main import create_window
from src.state_machine import PetState
from src.walk_system import WalkDirection


@pytest.fixture(autouse=True)
def menus(pet, monkeypatch):
    """Replace the modal menu before delivering any synthetic mouse events."""
    calls = []

    class MenuProbe:
        def exec(self, pos):
            calls.append(pos)

        def deleteLater(self):
            pass

    monkeypatch.setattr(pet, "_create_pet_context_menu", MenuProbe)
    pet.move(pet.screen().availableGeometry().topLeft() + QPoint(122, 116))
    return calls


def mouse(pet, kind, pos, button, buttons):
    event = QMouseEvent(kind, QPointF(pos - pet.pos()), QPointF(pos), button, buttons, Qt.NoModifier)
    QApplication.sendEvent(pet, event)


def press(pet, button=Qt.RightButton, held=Qt.NoButton):
    point = pet.pos() + QPoint(87, 119)
    mouse(pet, QEvent.MouseButtonPress, point, button, button | held)
    return point


def move(pet, pos, held=Qt.RightButton):
    mouse(pet, QEvent.MouseMove, pos, Qt.NoButton, held)


def release(pet, pos, button=Qt.RightButton, held=Qt.NoButton):
    mouse(pet, QEvent.MouseButtonRelease, pos, button, held)


def context(pet, pos):
    # Windows normally sends this separately, after the right button comes up.
    event = QContextMenuEvent(QContextMenuEvent.Mouse, pos - pet.pos(), pos)
    event.setAccepted(False)
    QApplication.sendEvent(pet, event)
    return event.isAccepted()


def check_parked(pet, position):
    assert pet.pos() == position
    assert pet.state_machine.current == PetState.IDLE and pet.player.current.name == "idle"
    assert not pet._physics_timer.isActive() and not pet._long_press_timer.isActive()
    assert not pet._press_active and not pet._dragging
    assert pet.companion.data.bond == 0 and not pet.companion.data.daily.get("touch")
    assert pet.emotion.anger == pet.emotion.happiness == 0


@pytest.mark.parametrize("gravity,snap", [(True, False), (False, True), (True, True), (False, False)])
def test_right_drag_grabs_beyond_12_pixels_and_stays_where_released(pet, gravity, snap):
    pet.companion.option("gravity", gravity)
    pet.companion.option("snap", snap)
    before = len(pet.state_machine.history)
    origin = pet.pos()
    down = press(pet)
    move(pet, down + QPoint(12, 0))
    assert pet.pos() == origin and pet.state_machine.current == PetState.IDLE
    assert not pet._long_press_timer.isActive()
    move(pet, down + QPoint(13, 0))
    assert pet.pos() == origin + QPoint(13, 0)
    assert pet.state_machine.current == PetState.GRAB_ENTER and pet.player.current.name == "grab_enter"
    pet.player.update(450)
    assert pet.state_machine.current == PetState.GRAB_HOLD and pet.player.current.name == "grab_hold"
    target = pet.screen().availableGeometry().topLeft() + QPoint(18, 20)
    point = target + (down - origin)
    move(pet, point)
    assert pet.pos() == target and pet.player.current.name == "grab_hold"
    release(pet, point)
    pet._tick_physics()
    check_parked(pet, target)
    assert [item.target for item in list(pet.state_machine.history)[before:]] == [
        PetState.GRAB_ENTER,
        PetState.GRAB_HOLD,
        PetState.IDLE,
    ]
    assert pet.companion.data.options["gravity"] is gravity
    assert pet.companion.data.options["snap"] is snap


@pytest.mark.parametrize("state", [PetState.SIT, PetState.SLEEP])
@pytest.mark.parametrize("dx", [0, 12])
def test_right_click_and_jitter_open_menu_without_waking_or_standing(pet, menus, state, dx):
    pet._on_pet_action("sit")
    pet.player.update(800)
    if state == PetState.SLEEP:
        pet._on_pet_action("sleep")
    assert pet.state_machine.current == state
    before = (pet.pos(), pet.player.current.name, list(pet.state_machine.history))
    point = press(pet) + QPoint(dx, 0)
    if dx:
        move(pet, point)
    release(pet, point)
    context(pet, point)
    assert menus == [point]
    assert (pet.pos(), pet.player.current.name, list(pet.state_machine.history)) == before
    assert not pet._press_active and not pet._long_press_timer.isActive()


@pytest.mark.parametrize("moved", [False, True])
def test_release_uses_last_pointer_position_and_suppresses_just_its_menu(pet, menus, moved):
    origin = pet.pos()
    point = press(pet)
    if moved:
        move(pet, point + QPoint(22, 0))
    delta = QPoint(68, 28)
    release(pet, point + delta)
    check_parked(pet, origin + delta)
    assert context(pet, point + delta) and not menus
    click = press(pet)
    release(pet, click)
    context(pet, click)
    assert menus == [click]


def test_next_right_click_still_opens_menu_if_drag_did_not_generate_one(pet, menus):
    start = press(pet)
    move(pet, start + QPoint(9, 9))
    assert pet.state_machine.current == PetState.GRAB_ENTER
    release(pet, start)
    click = press(pet)
    release(pet, click)
    context(pet, click)
    assert menus == [click]


@pytest.mark.parametrize("state", [PetState.SLEEP, PetState.WALK_RIGHT, PetState.FLY, PetState.DROP_FALL])
def test_right_drag_stops_previous_motion_and_preserves_pointer_anchor(pet, state):
    if state == PetState.SLEEP:
        pet._on_pet_action("sleep")
        pet.player.update(2100)
    elif state == PetState.WALK_RIGHT:
        assert pet._request_walk(WalkDirection.RIGHT, target_steps=5)
    elif state == PetState.FLY:
        pet.companion.fly()
        pet.companion.frame(0.4)
    else:
        point = press(pet, Qt.LeftButton) + QPoint(25, -32)
        move(pet, point, Qt.LeftButton)
        release(pet, point, Qt.LeftButton)
        assert pet._physics_timer.isActive()
    assert pet.state_machine.current == state
    origin = pet.pos()
    before = len(pet.state_machine.history)
    delta = QPoint(42, 36)
    end = press(pet) + delta
    move(pet, end)
    assert pet.pos() == origin + delta and pet.state_machine.current == PetState.GRAB_ENTER
    assert not pet._physics_timer.isActive() and not pet.companion.flight and not pet.walk_session
    release(pet, end)
    check_parked(pet, origin + delta)
    transitions = {item.target for item in list(pet.state_machine.history)[before:]}
    assert not transitions.intersection({PetState.SLEEP_EXIT, PetState.DROP_FALL, PetState.LAND_IMPACT})


@pytest.mark.parametrize("interruption", ["pause", "hide", "hide-without-pause", "ungrab"])
def test_interrupted_right_drag_cannot_resume_or_drop(pet, interruption):
    pet._set_pause_when_hidden(interruption != "hide-without-pause")
    point = press(pet) + QPoint(38, 15)
    move(pet, point)
    pet.player.update(450)
    assert pet.state_machine.current == PetState.GRAB_HOLD
    stopped = pet.pos()
    if interruption == "pause":
        pet._set_pause_reason("manual", True)
        pet._set_pause_reason("manual", False)
    elif interruption == "ungrab":
        QApplication.sendEvent(pet, QEvent(QEvent.UngrabMouse))
    else:
        pet._toggle_visible()
        pet._toggle_visible()
    # A delayed move/release may arrive after visibility or focus is restored.
    move(pet, point + QPoint(24, 8))
    release(pet, point + QPoint(24, 8))
    check_parked(pet, stopped)


def test_remembered_placement_survives_immediate_close_after_release(pet, tmp_path):
    pet._set_remember_window(True)
    target = pet.pos() + QPoint(48, 22)
    point = press(pet) + QPoint(48, 22)
    move(pet, point)
    release(pet, point)
    store = pet._window_memory_store
    assert pet.close()  # No event loop turn for the normal debounced save.
    saved = store.load()
    assert saved.enabled and QPoint(saved.x, saved.y) == target
    restored = create_window(tmp_path, isolated=True)
    try:
        restored.setAttribute(Qt.WA_DontShowOnScreen)
        assert restored._remember_window and restored.pos() == target
    finally:
        restored.close()


def test_automatic_follow_waits_after_right_drag_then_resumes(pet, monkeypatch):
    now = [time.monotonic()]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    area = pet.screen().availableGeometry()
    monkeypatch.setattr("src.companion.QCursor.pos", lambda: area.bottomRight() - QPoint(8, 8))
    pet.companion.option("follow", True)
    pet._set_auto_behavior(True)
    pet._set_auto_walk(True)
    point = press(pet) - QPoint(70, 42)
    move(pet, point)
    release(pet, point)
    placed = pet.pos()
    now[0] += 1.0
    pet.companion.tick()
    assert not pet.walk_session and pet.pos() == placed
    now[0] += 4.0
    pet.companion.tick()
    assert pet.walk_session and pet._auto_walk_session


@pytest.mark.parametrize("first_up", [Qt.LeftButton, Qt.RightButton])
def test_left_button_cannot_drop_or_pet_a_right_drag(pet, first_up):
    origin = pet.pos()
    point = press(pet) + QPoint(44, 17)
    move(pet, point)
    assert pet.state_machine.current == PetState.GRAB_ENTER
    press(pet, Qt.LeftButton, held=Qt.RightButton)
    move(pet, point, Qt.LeftButton | Qt.RightButton)
    last = Qt.RightButton if first_up == Qt.LeftButton else Qt.LeftButton
    release(pet, point, first_up, held=last)
    if last == Qt.RightButton:
        assert pet.state_machine.current == PetState.GRAB_ENTER
    release(pet, point, last)
    check_parked(pet, origin + QPoint(44, 17))
    # The next genuine left click still works after both buttons are up.
    click = press(pet, Qt.LeftButton)
    release(pet, click, Qt.LeftButton)
    assert pet.state_machine.current == PetState.HAPPY_ENTER and pet.companion.data.bond == 1


def test_left_drag_after_right_drag_still_falls_and_lands(pet):
    right = press(pet) + QPoint(40, 0)
    move(pet, right)
    release(pet, right)
    left = press(pet, Qt.LeftButton) + QPoint(40, -20)
    move(pet, left, Qt.LeftButton)
    assert pet.state_machine.current == PetState.GRAB_ENTER
    pet.player.update(450)
    assert pet.player.current.name == "grab_hold"
    release(pet, left, Qt.LeftButton)
    assert pet.state_machine.current == PetState.DROP_FALL and pet._physics_timer.isActive()
    pet._grab_ground_y = pet.y()
    pet._tick_physics()
    assert pet.state_machine.current == PetState.LAND_IMPACT and pet.player.current.name == "land_impact"


def test_right_button_during_left_drag_does_not_steal_it_or_open_menu(pet, menus):
    point = press(pet, Qt.LeftButton) + QPoint(30, 22)
    move(pet, point, Qt.LeftButton)
    press(pet, Qt.RightButton, held=Qt.LeftButton)
    point += QPoint(38, 0)
    move(pet, point, Qt.LeftButton | Qt.RightButton)
    release(pet, point, Qt.RightButton, held=Qt.LeftButton)
    assert context(pet, point) and not menus
    assert pet.state_machine.current == PetState.GRAB_ENTER
    release(pet, point, Qt.LeftButton)
    assert pet.state_machine.current == PetState.DROP_FALL and pet._physics_timer.isActive()
