import json
import wave

import pytest

from src import japanese_voice as jp
from src.voice_lines import GREETING, LINES
from src.voice_pack import approved
from src.journal import encode
from voice.worker import phrases, serve
from io import BytesIO


def pack(root):
    root.mkdir()
    for entry in ("ElainaSpeech.exe", "sample.wav", "sample.txt", "omnivoice.gguf",
                  "translation/source.spm", "translation/model.bin", "translation/config.json",
                  "translation/shared_vocabulary.json", "engine/audiocpp.dll"):
        file = root / entry
        file.parent.mkdir(exist_ok=True)
        file.touch()
    path = jp.phrase_file(root, GREETING)
    path.parent.mkdir()
    with wave.open(str(path), "wb") as f:
        f.setparams((1, 2, 24000, 0, "NONE", ""))
        f.writeframes(b"\x10\x00" * 5000)
    return root


def test_voice_optional_offline_and_local_preference(tmp_path, pet, monkeypatch):
    c = pet.companion
    assert not c.japanese.available and c.japanese.mode == "system"
    j = c.japanese
    p = pack(tmp_path / "voice-ja")
    before = encode(c.data)
    j.configure(tmp_path, p)
    assert j.available and j.mode == "auto"
    output = []
    monkeypatch.setattr(j.player, "play", output.append)
    c.speak(GREETING, preview=True)
    assert len(output) == 1 and j.player_busy and not j.process
    c.stop_voice()
    assert not j.status and not j.player_busy
    assert j.choose("cpu") and (tmp_path / jp.PREFERENCE).read_bytes() == b"cpu"
    assert before == encode(c.data) and not approved(p)
    notices = []
    j.notice.connect(notices.append)
    j.say("没有预先配音的新回复")
    assert not j.process and not j.pending and "校验" in notices[-1]
    assert j.choose("system")
    j.configure(tmp_path, p)
    assert j.mode == "system"


def test_japanese_mute_and_no_system_fallback(tmp_path, pet, monkeypatch):
    c = pet.companion
    c.japanese.configure(tmp_path, pack(tmp_path / "voice-ja"))
    out = []
    monkeypatch.setattr(c.japanese, "say", out.append)
    c.data.options["voice"] = True
    c.data.options["silent"] = True
    c.speak("不能读")
    c.data.options["silent"] = False
    c.listening = True
    c.speak("不能读")
    c.listening = False
    c.speak("中文气泡")
    assert c.voice is None and out == ["中文气泡"]
    pet._hide_bubble()
    text = pet._show_random_dialogue("tap")
    pet._show_random_dialogue("tap")
    assert text in LINES and out == ["中文气泡", text]


def test_all_modes_feed_full_chinese_reply_once(panel, pet, tmp_path, monkeypatch):
    c = pet.companion
    c.japanese.configure(tmp_path, pack(tmp_path / "voice-ja"))
    panel.navigate(5)
    chat = panel.chat_pane
    c.data.options["voice"] = True
    output = []
    monkeypatch.setattr(c.japanese, "say", output.append)
    monkeypatch.setattr(panel, "isActiveWindow", lambda: True)
    answer = "中文内容继续保留。" * 36
    for idx in range(3):
        chat.mode.setCurrentIndex(idx)
        chat.answer(answer)
        assert answer in chat.history.toPlainText()
        chat.answer("不播放的私密内容", speak=False)
    assert output == [answer] * 3 and all(len(s) > 250 for s in output)


def test_worker_protocol_lookahead_and_segmentation():
    class Voice:
        def generate(self, mode, text):
            assert mode == "zh" and text == "任意回复"
            yield b"1234"
            yield b"abcd"

    raw = json.dumps(dict(language="zh", text="任意回复")).encode() + b"\n"
    out = BytesIO()
    assert serve(BytesIO(raw + b"\n\n"), out, Voice()) == 0
    assert out.getvalue() == b"\4\0\0\0" + b"1234" + b"\4\0\0\0abcd" + bytes(4)
    out = BytesIO()
    assert serve(BytesIO(raw), out, Voice()) == 0
    assert out.getvalue() == b"\4\0\0\0" + b"1234"
    phrase = "我们一起走吧。" * 70
    pieces = list(phrases(phrase, 48))
    assert "".join(pieces) == phrase and max(map(len, pieces)) <= 48


def test_every_interaction_line_has_a_japanese_reading(pet):
    lines = {line for group in pet.dialogue_config["bubbles"].values() for line in group}
    missing = sorted(line for line in lines if not LINES.get(line, "").strip())
    assert not missing, (len(missing), missing[:4])
    assert all(any("ぁ" <= ch <= "ヿ" for ch in LINES[line]) for line in lines)


@pytest.fixture
def playing(pet, tmp_path, monkeypatch):
    """Use distinct, synthetic PCM fixtures through the real Japanese player queue."""
    c = pet.companion
    root = pack(tmp_path / "voice-ja")
    c.japanese.configure(tmp_path, root)
    c.data.options["voice"] = True
    text_for_audio = {}
    for group in ("fly", "fly_land", "happy", "angry", "magic", "tap", "hat", "hungry"):
        for line in pet.dialogue_config["bubbles"][group]:
            audio = (len(text_for_audio) + 101).to_bytes(2, "little") * 5000
            with wave.open(str(jp.phrase_file(root, line)), "wb") as f:
                f.setparams((1, 2, 24000, 0, "NONE", ""))
                f.writeframes(audio)
            text_for_audio[audio] = line
    text_for_audio[jp.read_clip(jp.phrase_file(root, GREETING))] = GREETING
    started = []
    monkeypatch.setattr(c.japanese.player, "play", lambda audio: started.append(text_for_audio[audio]))
    return started


def test_landing_waits_for_takeoff_audio_to_finish(pet, playing):
    c = pet.companion
    c.fly()
    takeoff = pet._bubble.text()
    c.frame(2.2)
    landing = pet._bubble.text()
    assert takeoff != landing and playing == [takeoff]
    c.japanese.player.finished.emit()
    assert playing == [takeoff, landing]
    c.japanese.player.finished.emit()
    assert not c.japanese.status


def test_interactions_wait_for_chat_but_new_chat_replaces_pending_actions(pet, playing):
    c = pet.companion
    c.speak(GREETING)
    first = pet._show_random_dialogue("happy")
    second = pet._show_random_dialogue("angry")
    assert playing == [GREETING]
    c.japanese.player.finished.emit()
    assert playing == [GREETING, first]
    c.japanese.player.finished.emit()
    assert playing == [GREETING, first, second]
    pet._show_random_dialogue("magic")
    c.speak(GREETING)
    c.japanese.player.finished.emit()
    assert playing == [GREETING, first, second, GREETING]


@pytest.mark.parametrize("cancel", ["silent", "stop", "timeout", "hidden", "listening", "focus"])
def test_waiting_actions_never_replay_after_stop_or_privacy_change(pet, playing, cancel, monkeypatch):
    c = pet.companion
    c.speak(GREETING)
    pet._show_random_dialogue("magic")
    assert playing == [GREETING]
    if cancel == "silent":
        c.option("silent", True)
        c.option("silent", False)
    elif cancel == "stop":
        c.stop_voice()
    elif cancel == "hidden":
        pet.hide()
    elif cancel == "listening":
        c.listening = True
    elif cancel == "focus":
        pet._start_focus_timer(120, "专注")
    else:
        import time
        later = time.monotonic() + 15
        monkeypatch.setattr(time, "monotonic", lambda: later)
    c.japanese.player.finished.emit()
    assert playing == [GREETING] and not c.japanese.status


def test_background_dialogue_never_interrupts_or_queues_behind_chat(pet, playing):
    c = pet.companion
    pet._hide_bubble()
    c.speak(GREETING)
    pet._show_random_dialogue("hungry", automatic=True)
    c.japanese.player.finished.emit()
    assert playing == [GREETING]


@pytest.mark.parametrize("leave", ["close", "first_chat", "leave_chat"])
def test_panel_navigation_preserves_flight_but_still_stops_private_audio(panel, pet, playing, leave):
    c = pet.companion
    if leave == "leave_chat":
        panel.navigate(5)
    c.fly()
    takeoff = pet._bubble.text()
    c.frame(2.2)
    landing = pet._bubble.text()
    if leave == "close":
        panel.hide()
    else:
        panel.navigate(5 if leave == "first_chat" else 0)
    assert c.japanese.player_busy and playing == [takeoff]
    c.japanese.player.finished.emit()
    assert playing == [takeoff, landing]
    c.japanese.player.finished.emit()
    c.open(5)
    c.speak(GREETING)
    assert c.japanese.player_busy
    panel.navigate(0)
    assert not c.japanese.player_busy and not c.japanese.status
    c.speak(GREETING, preview=True)
    panel.hide()
    assert not c.japanese.player_busy and not c.japanese.status
