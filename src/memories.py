"""Explicit, local-only memories. Never include them in a journal or model request."""

from __future__ import annotations

import json
import re
from pathlib import Path

from .agent import secret_like
from .journal import atomic_write

FILENAME = "memories-v1.json"
MAX_COUNT = 40
MAX_CHARS = 120
MAX_BYTES = 32768
BLANK = "记忆本还是空的。试试说「记住，我喜欢草莓蛋糕」。"
SAVE_ERROR = "记忆未保存，请检查磁盘空间和写入权限。"


def valid_item(value):
    return (
        isinstance(value, str)
        and 0 < len(value) <= MAX_CHARS
        and value == value.strip()
        and all(ch.isprintable() or ch in "\u200d\u3000" for ch in value)
    )


def valid_list(values):
    return (
        isinstance(values, list)
        and len(values) <= MAX_COUNT
        and all(valid_item(s) for s in values)
        and len(set(values)) == len(values)
    )


class MemoryStore:
    """Commit only after atomic replacement. Unreadable profiles remain read-only."""

    def __init__(self, path: Path | None):
        self.path = path
        self.items: tuple[str, ...] = ()
        self.warning = ""
        if path is None:
            self.warning = "此会话无法保存个人记忆。"
            return
        try:
            with path.open("rb") as src:
                raw = src.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise ValueError
            data = json.loads(raw.decode("utf8"))
            if (
                not isinstance(data, dict)
                or data.keys() != {"v", "items"}
                or type(data["v"]) is not int
                or data["v"] != 1
                or not valid_list(data["items"])
            ):
                raise ValueError
            self.items = tuple(data["items"])
        except FileNotFoundError:
            pass
        except (OSError, ValueError, RecursionError):
            self.warning = "记忆文件无法读取，原件已保留。请检查 memories-v1.json 后重启。"

    def _commit(self, values):
        if self.warning:
            raise ValueError(self.warning)
        if len(values) > MAX_COUNT:
            raise ValueError(f"记忆本已满，最多 {MAX_COUNT} 条，请先整理。")
        if not valid_list(values):
            raise ValueError(f"每条记忆限 1 至 {MAX_CHARS} 个字符，请勿重复或使用换行。")
        if any(secret_like(text) for text in values if text not in self.items):
            raise ValueError("请勿将密钥写入记忆本，请在「连接设置」的 API Key 栏填写。")
        raw = json.dumps({"v": 1, "items": values}, ensure_ascii=False, indent=2).encode()
        if len(raw) > MAX_BYTES:
            raise ValueError("记忆本已满。")
        atomic_write(self.path, raw)
        self.items = tuple(values)

    def add(self, text):
        text = text.strip()
        if text in self.items:
            return False
        self._commit([*self.items, text])
        return True

    def replace(self, index, text):
        values = list(self.items)
        if not 0 <= index < len(values):
            raise ValueError("请重新选择要修改的记忆。")
        values[index] = text.strip()
        self._commit(values)

    def remove(self, index):
        values = list(self.items)
        if not 0 <= index < len(values):
            raise ValueError("请先选择要忘记的内容。")
        values.pop(index)
        self._commit(values)

    def clear(self):
        self._commit([])

    def reply(self, message):
        """Intercept memory requests in every chat mode, before provider dispatch."""
        text = message.strip().rstrip("。！？!?").strip()
        match = re.fullmatch(r"(?:请|帮我|请帮我|麻烦你)?[，,：: \u3000]*记住[，,：: \u3000]*(.*)", text)
        if match:
            value = match[1].strip()
            if not value:
                return "想让我记住什么呢？试试「记住，我喜欢草莓蛋糕」。"
            if not self.add(value):
                return "这件事我已经记在本机啦。"
            return "记住啦！这条记忆只保存在本机。"
        if text.startswith(("忘记", "请忘记", "删除记忆", "清空记忆", "帮我忘记")):
            return "在「记忆本」里选中一条点「忘记」，或者点「清空全部」。我会等你确认。"
        if re.fullmatch(r"(?:你还?记得)?(?:我叫什么(?:名字)?|我的名字是什么)(?:吗|呢)?", text):
            for item in reversed(self.items):
                name = re.fullmatch(r"(?:我叫|我的名字是|叫我) *(.+)", item)
                if name:
                    return f"当然记得，你叫{name[1]}。"
            return self.warning or "告诉我「记住，我叫小星」这样的句子，下次我就知道啦。"
        question = re.fullmatch(r"(?:你还?记得)?我(最?)喜欢([吃喝]?)什么(?:吗|呢)?", text)
        if question:
            likes = []
            for item in self.items:
                preference = re.fullmatch(r"我?(最?)喜欢(.+)", item)
                if (
                    preference
                    and (not question[1] or preference[1])
                    and preference[2].startswith(question[2])
                ):
                    likes.append(preference[2])
            if not likes:
                return self.warning or "这条喜好我还不知道。下次可以说「记住，我喜欢喝热可可」。"
            return f"我记得呀，你{question[1]}喜欢" + "、".join(likes) + "。"
        if text in (
            "查看记忆",
            "我的记忆",
            "打开记忆本",
            "记忆本",
            "你记得什么",
            "你还记得什么",
            "你记住了什么",
            "你还记得我吗",
        ):
            return self.warning or ("\n".join(f"{i} · {s}" for i, s in enumerate(self.items, 1)) or BLANK)
        # Ambiguous dictation, pasted multiline commands and punctuation must
        # never turn a local action into a request to a network provider.
        compact = "".join(c for c in text if c.isalnum())
        if any(
            key in compact
            for key in (
                "记住",
                "忘记",
                "记下来",
                "记下",
                "记一下",
                "帮我记",
                "记忆本",
                "记忆里",
                "我的记忆",
                "查看记忆",
                "清空记忆",
                "删除记忆",
                "你记得",
                "你还记得",
                "你还记不记得",
            )
        ):
            raise ValueError("这条消息已留在本机。请用「记住，我喜欢红茶」的格式，或打开记忆本。")
        return None
