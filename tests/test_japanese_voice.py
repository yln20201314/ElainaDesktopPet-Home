import json
import wave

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
