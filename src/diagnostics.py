"""Offline release smoke check. Uses a temporary profile and never registers startup."""

from PySide6.QtCore import Qt


def check_assets(root):
    import wave

    from PySide6.QtGui import QImageReader

    from .resources import runtime_paths
    from .artwork import artwork_path

    for path in runtime_paths(root):
        file = str(root / path)
        if path.suffix == ".png":
            image = QImageReader(artwork_path(root / path)).read()
            if image.isNull() or ("elaina" in path.parts and not image.hasAlphaChannel()):
                raise RuntimeError(f"invalid PNG {path}")
        if path.suffix in (".ico", ".svg") and QImageReader(file).read().isNull():
            raise RuntimeError(f"invalid interface icon {path}")
        if path.suffix == ".wav":
            with wave.open(file, "rb") as f:
                if f.getsampwidth() != 2 or not f.getnframes() or not any(f.readframes(f.getnframes())):
                    raise RuntimeError(f"invalid sound {path}")


def smoke(app, pet):
    import sys
    from PySide6.QtCore import QEvent, QPoint, QPointF
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtNetwork import QSslSocket
    from PySide6.QtTextToSpeech import QTextToSpeech

    from .journal import read_save
    from .memories import MemoryStore
    from .voice_input import helper_path
    from .panel import TravelPanel
    from .state_machine import PetState
    from .walk_system import WalkDirection

    c = pet.companion
    if getattr(sys, "frozen", False) and not helper_path().is_file():
        raise RuntimeError("missing packaged speech bridge")
    c.data.options["silent"] = False
    greeting = "下午好，旅行者。今天也一起旅行吧。"
    pet._show_bubble(greeting)
    bubble = pet._bubble
    if (
        bubble is None
        or not bubble.isVisible()
        or bubble.contentsRect().width() < bubble.fontMetrics().horizontalAdvance(greeting)
        or bubble.height() < bubble.heightForWidth(bubble.width())
    ):
        raise RuntimeError("clipped startup greeting")
    backing = bubble.grab().toImage()
    if backing.pixelColor(backing.width() // 2, round(5 * backing.devicePixelRatio())).alpha() < 215:
        raise RuntimeError("missing bubble background")
    pet._hide_bubble()

    def check_line(category):
        lines = pet.dialogue_config["bubbles"][category]
        if not bubble.isVisible() or bubble.text() not in lines:
            raise RuntimeError(f"missing interaction dialogue: {category}")
        if bubble.height() < bubble.heightForWidth(bubble.width()):
            raise RuntimeError(f"clipped interaction dialogue: {category}")

    check_assets(pet.root)
    pet._on_pet_action("sit")
    check_line("sit")
    pet.player.update(800)
    if pet.state_machine.current != PetState.SIT:
        raise RuntimeError("failed to sit")
    pet._on_pet_action("sleep")
    check_line("sleep_seated")
    if (
        pet.state_machine.current != PetState.SLEEP
        or pet.player.current.name != "sleep"
        or pet.player.current_frame != 9
        or set(pet.player.current.sequence) != {8, 9}
    ):
        raise RuntimeError("seated sleep must jump directly to the sleeping loop")
    pet._on_pet_action("wake")
    check_line("greeting")
    pet.player.update(2200)
    if pet.state_machine.current != PetState.IDLE:
        raise RuntimeError("failed to wake")
    c.option("silent", True)
    pet._show_random_dialogue("magic")
    if bubble.isVisible() or pet._bubble_timer.isActive():
        raise RuntimeError("interaction dialogue bypassed quiet mode")
    # Deliver events to this hidden, temporary pet only. No OS cursor input.
    def right_mouse(kind, point):
        button = Qt.NoButton if kind == QEvent.MouseMove else Qt.RightButton
        buttons = Qt.NoButton if kind == QEvent.MouseButtonRelease else Qt.RightButton
        event = QMouseEvent(
            kind, QPointF(point - pet.pos()), QPointF(point), button, buttons, Qt.NoModifier
        )
        app.sendEvent(pet, event)

    anchor = pet.rect().center()
    target = pet.screen().availableGeometry().topLeft() + QPoint(20, 24)
    right_mouse(QEvent.MouseButtonPress, pet.pos() + anchor)
    right_mouse(QEvent.MouseMove, target + anchor + QPoint(20, 0))
    if pet.state_machine.current != PetState.GRAB_ENTER:
        raise RuntimeError("right drag pickup")
    pet.player.update(450)
    if pet.state_machine.current != PetState.GRAB_HOLD:
        raise RuntimeError("right drag animation")
    right_mouse(QEvent.MouseButtonRelease, target + anchor)
    if pet.state_machine.current != PetState.IDLE or pet._physics_timer.isActive() or pet.pos() != target:
        raise RuntimeError("right drag placement")
    panel = c.panel = TravelPanel(c)
    panel.setAttribute(Qt.WA_DontShowOnScreen)
    panel.resize(980, 718)
    panel.show()
    for page in range(8):
        panel.navigate(page)
        app.processEvents()
        if panel.grab().isNull():
            raise RuntimeError("empty panel")
    if not QSslSocket.supportsSsl() or "sapi" not in QTextToSpeech.availableEngines():
        raise RuntimeError("missing TLS or Windows voice plugin")
    if any(
        pm.isNull()
        for pm in (
            panel.back,
            panel.backdrop,
            panel.scene_atlas,
            panel.courier.sky,
            c.pin.piece("bow"),
            *panel.faces,
        )
    ):
        raise RuntimeError("scene asset unavailable")
    if any(c.special_frame(name).isNull() for name in ("tea", "bread", "cake", "read", "left", "right")):
        raise RuntimeError("special pose unavailable")
    panel.open_guide()
    panel.guide.search.setText("穿透 找回")
    if not panel.guide.matches or panel.guide.grab().isNull():
        raise RuntimeError("offline guide")
    panel.guide.open_first()
    if panel.current != 7 or panel.help_button.isChecked():
        raise RuntimeError("guide navigation")
    c.option("scene", "morning")
    c.option("theme", "night")
    panel.navigate(0)
    if panel.morning.isNull() or not panel.dark:
        raise RuntimeError("theme or daylight background")
    panel.navigate(3)
    panel.switch_game(1)
    panel.mail_button.click()
    panel.courier.run.advance(3)
    panel.navigate(5)
    if panel.courier.clock.isActive():
        raise RuntimeError("background game still active")
    c.pat()
    c.feed("bread")
    panel.sign_in()
    panel.chat_pane.input.setText("查看状态")
    panel.chat_pane.send_message()
    if "饱腹" not in panel.chat_pane.history.toPlainText():
        raise RuntimeError("local chat")
    chat = panel.chat_pane
    chat.input.setText("记住，我喜欢喝热可可")
    chat.send_message()
    chat.clear()
    if MemoryStore(c.memories.path).items != ("我喜欢喝热可可",):
        raise RuntimeError("memory round trip")
    chat.input.setText("我喜欢喝什么？")
    chat.send_message()
    if "你喜欢喝热可可" not in chat.history.toPlainText() or chat.dictation.active:
        raise RuntimeError("local memory recall")
    chat.show_memories()
    if chat.editor.entries.count() != 1 or chat.editor.grab().isNull():
        raise RuntimeError("memory manager")
    chat.back_to_chat()
    if chat.mode.count() != 3 or chat.provider() or not chat.setup.isolated:
        raise RuntimeError("offline agent defaults")
    chat.input.setText("添加待办 整理笔记，然后专注25分钟")
    chat.send_message()
    if [step.action for step in chat.review.steps] != ["task", "focus"] or c.data.errands or c.data.timer:
        raise RuntimeError("agent consent")
    chat.review.reject.click()
    for mode in (1, 2):
        chat.mode.setCurrentIndex(mode)
        chat.input.setText("说个故事吧")
        chat.send_message()
        if chat.reply is not None or "自检" not in chat.status.text():
            raise RuntimeError("agent isolation")
    chat.mode.setCurrentIndex(0)
    chat.input.setText("10分钟后提醒我喝水")
    chat.send_message()
    chat.review.confirm.click()
    if not c.data.errands or c.data.errands[0]["text"] != "喝水" or c.data.timer:
        raise RuntimeError("agent reminder")
    panel.open_author()
    if len(panel.author.copy_buttons) != 3 or panel.author.grab().isNull():
        raise RuntimeError("author page")
    panel.navigate(0)
    pet._start_focus_timer(60, "专注")
    c.pause_timer()
    c.pause_timer()
    pet._cancel_focus_timer()
    pet._reset_state()
    pet._request_walk(WalkDirection.LEFT, 3)
    pet._tick_walk(400)
    c.fly()
    for _ in range(24):
        c.frame(0.1)
    if c.flight or not c.flush() or read_save(c.store.path).bag["bread"] != 3:
        raise RuntimeError("journal or animation")
    pet.close()
