"""Local notebook, kept separate from the model conversation and save exports."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLineEdit, QListWidget, QMessageBox, QVBoxLayout, QWidget

from .agent import secret_like
from .memories import MAX_CHARS, MAX_COUNT, SAVE_ERROR
from .style import button, label, row, symbol


class MemoryEditor(QWidget):
    back = Signal()
    redacted = Signal()

    def __init__(self, store, contains_key=secret_like):
        super().__init__()
        self.store = store
        self.contains_key = contains_key
        self.index = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.count = label("", 13, "#695d80")
        self.back_button = button("回到对话", self.back.emit, "light", "chat")
        layout.addWidget(
            row(symbol("book"), label("记忆本", 17, bold=True), self.count, None, self.back_button)
        )
        layout.addWidget(
            label(
                "仅在这台电脑上明文保存。不会发给联网模型，也不随手帐导出。请勿填写密码或密钥。",
                13,
                "#695d80",
                wrap=True,
            )
        )
        self.entries = QListWidget()
        self.entries.setAccessibleName("本地记忆")
        self.entries.setWordWrap(True)
        self.entries.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.entries.currentRowChanged.connect(self.controls)
        self.entries.itemDoubleClicked.connect(lambda item: self.edit())
        self.entries.setSpacing(3)
        layout.addWidget(self.entries, 1)
        self.edit_button = button("修改", self.edit, "light", "feather")
        self.erase_button = button("忘记", self.remove, "flat")
        self.empty_button = button("清空全部", self.clear_all, "flat")
        layout.addWidget(row(self.edit_button, self.erase_button, None, self.empty_button))
        self.draft = QLineEdit()
        self.draft.setAccessibleName("记忆内容")
        self.draft.setPlaceholderText("例如，我喜欢喝热可可")
        self.draft.returnPressed.connect(self.save)
        self.save_button = button("记住", self.save, "primary")
        self.undo_button = button("取消修改", self.reset_draft, "flat")
        layout.addWidget(row(self.draft, self.undo_button, self.save_button))
        self.status = label("", 13, "#695d80", wrap=True)
        layout.addWidget(self.status)
        self.refresh()

    def refresh(self, message=""):
        self.entries.clear()
        self.entries.addItems(list(self.store.items))
        self.count.setText(f"{len(self.store.items)} / {MAX_COUNT}")
        self.status.setText(
            self.store.warning
            or message
            or (
                f"每条最多 {MAX_CHARS} 个字符。选中可修改或忘记，操作后会清空本页对话。"
                if self.store.items
                else "还没有记忆。可以在这里添加，也可以在对话里说「记住，我喜欢喝热可可」。"
            )
        )
        self.draft.setEnabled(not self.store.warning)
        self.save_button.setEnabled(not self.store.warning)
        self.controls()

    def controls(self, *_):
        selected = self.index is None and self.entries.currentRow() >= 0
        self.edit_button.setEnabled(selected)
        self.erase_button.setEnabled(selected)
        self.empty_button.setEnabled(self.index is None and bool(self.store.items))
        self.undo_button.setVisible(self.index is not None)
        self.save_button.setText("保存修改" if self.index is not None else "记住")

    def reset_draft(self):
        self.index = None
        self.draft.clear()
        self.entries.setEnabled(True)
        self.controls()

    def edit(self):
        index = self.entries.currentRow()
        if index < 0 or self.index is not None:
            return
        self.index = index
        self.draft.setText(self.store.items[index])
        self.entries.setEnabled(False)
        self.draft.setFocus()
        self.controls()

    def commit(self, action, notice, *, redact=True):
        try:
            action()
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        except OSError:
            self.status.setText(SAVE_ERROR)
            return
        self.reset_draft()
        if redact:
            self.redacted.emit()
        self.refresh(notice)

    def save(self):
        text = self.draft.text().strip()
        if self.contains_key(text):
            self.draft.clear()
            self.status.setText("疑似密钥，未保存。请在「连接设置」中填写。")
            return
        if self.index is not None:
            self.commit(lambda: self.store.replace(self.index, text), "记忆已更新。")
        elif text in self.store.items:
            self.status.setText("这件事已经记过了。")
        else:
            self.commit(lambda: self.store.add(text), "已记在本机。", redact=False)

    def confirm(self, question):
        return (
            QMessageBox.question(
                self,
                "确认忘记",
                question + " 这会同时清空本页对话。",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        )

    def remove(self):
        index = self.entries.currentRow()
        if index >= 0 and self.confirm("要忘记选中的这条记忆吗？"):
            self.commit(lambda: self.store.remove(index), "已忘记这条记忆。")

    def clear_all(self):
        if self.confirm(f"要清空全部 {len(self.store.items)} 条记忆吗？此操作无法撤销。"):
            self.commit(self.store.clear, "已清空本地记忆。")
