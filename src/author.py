"""The journal's optional author card. No remote content is loaded by the page."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QFrame, QScrollArea, QVBoxLayout

from .style import box, button, label, row, symbol
from .version import AUTHOR_HANDLE, VERSION

RIGHTS_NOTICE = (
    "《魔女之旅》非官方同人桌宠 · 源码版禁止商用，详见 LICENSE。\n"
    "原作、角色、第三方素材及软件的相关权利归各自权利人所有。"
)


@dataclass(frozen=True)
class Profile:
    name: str
    account: str
    url: str
    caption: str
    glyph: str
    color: str


# A Douyin account name is searchable but is not a profile URL's opaque user ID.
PROFILES = (
    Profile(
        "抖音",
        "yln201314999",
        "https://www.douyin.com/search/yln201314999",
        "新动作和桌面日常",
        "clip",
        "#d75170",
    ),
    Profile(
        "B 站", "1736824114", "https://space.bilibili.com/1736824114", "开发记录和完整演示", "tv", "#399cc1"
    ),
    Profile(
        "GitHub", AUTHOR_HANDLE, f"https://github.com/{AUTHOR_HANDLE}", "作者主页和公开项目", "code", "#9569d5"
    ),
)


class AuthorPage(QScrollArea):
    def __init__(self, banner, back):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        body, layout = box(gap=8, pad=(0, 0, 4, 0))
        self.setWidget(body)
        title = QVBoxLayout(banner)
        title.setContentsMargins(22, 12, 12, 12)
        title.setSpacing(3)
        title.addWidget(label("谢谢你陪她旅行", 22, "#ffffff", True))
        self.developer = label(f"桌宠开发  @{AUTHOR_HANDLE}    ·    v{VERSION}", 14, "#f4dbad", True)
        title.addWidget(self.developer)
        layout.addWidget(banner)
        self.rights = label(RIGHTS_NOTICE, 13, "#695d80", wrap=True)
        layout.addWidget(self.rights)
        self.copy_buttons = {}
        self.open_buttons = {}
        for profile in PROFILES:
            card, items = box(False, card=True, pad=(17, 10, 12, 10), gap=12)
            items.addWidget(symbol(profile.glyph, profile.color, 26))
            details, col = box(gap=3)
            uid = "UID " if profile.name == "B 站" else "@"
            account = label(uid + profile.account, 13, "#695d80")
            account.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
            col.addWidget(row(label(profile.name, 16, bold=True), account, None))
            col.addWidget(label(profile.caption, 13, "#766e89"))
            items.addWidget(details, 1)
            copy = button(
                "复制抖音号"
                if profile.name == "抖音"
                else "复制 UID"
                if profile.name == "B 站"
                else "复制账号",
                lambda p=profile: self.copy(p),
                "flat",
            )
            copy.setAccessibleName(f"复制{profile.name}账号")
            visit = button(
                "站内搜索" if profile.name == "抖音" else "打开主页",
                lambda p=profile: self.visit(p),
                "light",
                "arrow",
            )
            visit.setAccessibleName(profile.name + visit.text())
            visit.setToolTip("在默认浏览器中打开 " + profile.url)
            self.copy_buttons[profile.name] = copy
            self.open_buttons[profile.name] = visit
            items.addWidget(copy)
            items.addWidget(visit)
            layout.addWidget(card)
        self.notice = label("", 13, "#695d80", wrap=True)
        self.back = button("返回手帐", back)
        self.verify = button("核对版本", self.verify_release, "light", "arrow")
        self.verify.setToolTip("在浏览器中查看项目主页的文件校验值和署名说明")
        footer = row(self.notice, self.verify, self.back)
        footer.layout().setStretch(0, 1)
        layout.addWidget(footer)
        layout.addStretch()

    def showEvent(self, event):
        self.notice.setText("自愿关注。点击链接后才会打开浏览器。")
        self.verticalScrollBar().setValue(0)
        super().showEvent(event)

    def copy(self, profile):
        QApplication.clipboard().setText(profile.account)
        self.notice.setText(
            "已复制抖音号，打开抖音粘贴搜索即可。"
            if profile.name == "抖音"
            else f"已复制{profile.name}账号。"
        )

    def verify_release(self):
        url = QUrl(f"https://github.com/{AUTHOR_HANDLE}/ElainaDesktopPet-Home")
        if not QDesktopServices.openUrl(url):
            self.notice.setText("无法打开浏览器。请从 GitHub 作者主页查找 ElainaDesktopPet-Home。")

    def visit(self, profile):
        opened = QDesktopServices.openUrl(QUrl(profile.url))
        if not opened:
            self.notice.setText("浏览器未能打开。可以复制账号，在对应平台搜索。")
        elif profile.name == "抖音":
            self.notice.setText("在搜索结果里选「用户」，核对抖音号 yln201314999。")
        else:
            self.notice.setText(f"已请求在浏览器中打开{profile.name}主页。")
