"""Search the bundled guide without reading chat messages or journal entries."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLineEdit, QScrollArea, QVBoxLayout, QWidget

from .style import INK, PURPLE, box, button, label, row, symbol

# Destination, question, answer, search aliases. Following a result only
# switches pages. The guide cannot write a setting or invoke a network action.
TOPICS = (
    (
        0,
        "怎样和她互动？",
        "点点帽檐，再试试左右轻扫，她的回应会不一样。中键打开手帐，右键挑动作。坐着选「睡觉」会直接闭眼入睡，轻点就能唤醒。连点太快她会生气哦。",
        "摸头 点击 起床 睡觉 轻抚 坐下 气泡 台词",
    ),
    (
        7,
        "桌宠不见了，或点不到她",
        "单击托盘里的帽子，或再次启动程序，在手帐左下角点「找回桌宠」。开启了鼠标穿透时，右键托盘图标，在「桌面选项」里取消穿透。",
        "找不到 消失 隐藏 恢复 点击 透明",
    ),
    (
        7,
        "如何移动、缩放或换屏？",
        "按住右键拖动，松开后她会留在原处，不会掉下来或吸附到边缘。单击右键打开菜单。左键拖动默认会下落，可在设置中关闭。Ctrl + 滚轮缩放，也可在「停靠位置」选择屏幕。",
        "重力 拖拽 拖动 左键 右键 摆放 半空 多显示器 小 大 吸附",
    ),
    (
        0,
        "如何获得星币和亲密度？",
        "每天签到能领星币和蜂蜜面包。完成今日约定会自动发放奖励。摸摸、分享点心、专注和旅行都能增进感情，每 50 点亲密度升一级。",
        "养成 升级 金币 任务",
    ),
    (
        1,
        "点心、帽饰和光效在哪里？",
        "在魔女小铺选点心、买帽饰或切换光效。已拥有的装饰可反复换上。选「原装」取下帽饰，选「素色」关闭常驻光效。星币仅在游戏内获得和使用。",
        "换装 喂食 背包 衣服 装扮",
    ),
    (
        2,
        "怎样收集旅行明信片？",
        "选一个地点出发，每次消耗 10 点精力。结束后点亮明信片，点击可放大阅读。退出程序后仍按原定时间结算，重启就能收到。精力不足时可以喝红茶或睡一觉。",
        "寄信 目的地 奖励",
    ),
    (
        3,
        "星月翻牌和星河邮差怎么玩？",
        "翻开两张一样的牌，找齐六对即完成。飞行时用鼠标或上下方向键接信封、躲雷云。空格暂停，切到其他页面也会暂停，返回后点「继续」。",
        "小游戏 魔法游戏 得分",
    ),
    (
        4,
        "专注结束后在哪里看记录？",
        "选择专注或休息，设定 1 到 180 分钟后点「开始」。隐藏桌宠不会暂停计时。完成专注后在旅途回忆查看近七日统计，手动结束不计入。",
        "番茄钟 倒计时 周报 学习",
    ),
    (
        4,
        "如何添加待办与每日提醒？",
        "填好内容后选择「仅待办」「单次提醒」或「每天提醒」。每条最多 80 个字符。单击羽毛可以编辑。程序退出期间不弹通知，重启后到期事项会汇总在清单里。",
        "闹钟 清单 任务 日程 撤销",
    ),
    (
        5,
        "聊天会联网吗？",
        "启动时为普通模式，离线使用。智能模式在「连接设置」选 DeepSeek 或 OpenAI，填自己的 API Key。验证仅查询模型，发送聊天会提交当前消息和最近 6 轮模型对话，可能收费。本地模式点「检测本机」选择 Ollama 已安装的本地模型，无需密钥。",
        "隐私 AI API 密钥 离线 网络 记住 验证",
    ),
    (
        5,
        "Agent 能帮我做什么？",
        "试试「添加待办 整理笔记，然后专注25分钟」或「每天09:00提醒我喝水」。计划确认后依次执行。发送「整理桌面」可选一个文件夹，预览后分类移动第一层文件。本次运行可输入「撤销整理」复核上次移动。联网搜索确认后在浏览器打开。",
        "助手 指令 工具 计划 确认 计算器 记事本 整理文件",
    ),
    (
        5,
        "她能记住我的喜好吗？",
        "在悄悄话里说「记住，我喜欢喝热可可」，重启后问「我喜欢喝什么？」。点「记忆本」查看、修改或忘记。最多存 40 条，每条 120 字。本机明文保存，不随手帐导出，不自动附给联网模型。",
        "记忆 偏好 记住 名字 删除 清空 隐私",
    ),
    (
        5,
        "怎样用语音聊天？",
        "点「听写」对着麦克风说一句普通话，识别结果先填入草稿，确认后再发送。切页或离开窗口会停止听写。声音版可在「个性设置 → 朗读音色」选伊蕾娜日语，聊天仍显示中文。点击「试听」听效果。「朗读回复与互动」控制聊天与动作语音，关掉「对话气泡」仍有声音。未安装语音包时可使用 Windows 系统中文。",
        "麦克风 录音 听写 语音 输入 朗读 声音 日语 音色",
    ),
    (
        7,
        "怎样联动 DeepSeek Harness？",
        "在个性设置开启 DSH 联动并复制插件路径。粘贴到 DSH 的「插件 → 添加插件」后启用。任务状态会同步到桌宠。要发送新任务，在空闲的目标会话输入 /elaina，再到悄悄话的 DSH 任务页填入六位码，核对全文并确认。审批和结果都在 DSH 中。",
        "DSH 插件 联动 任务 Agent DeepSeek Harness 配对码",
    ),
    (
        0,
        "在哪里关注作者？",
        "点手帐右上角「关注作者」。可以复制抖音号或站内搜索，也可以前往 B 站、GitHub 主页。只有点外部链接时才会打开浏览器。",
        "抖音 哔哩哔哩 B站 github 作者",
    ),
    (
        6,
        "怎样查看勋章和旅行日记？",
        "旅途回忆中有 12 枚勋章，每枚都会标出完成条件和当前进度。下方保留最近 60 条旅行日记。完成一次专注后，还能看到七天统计图。",
        "成就 收集 历史 记录",
    ),
    (
        7,
        "如何安静地陪伴？",
        "想保留互动气泡、减少闲聊，可以打开「对话气泡」，关闭「主动搭话」。启动问候也能单独关闭。全局勿扰会抑制提示音、朗读、气泡和通知。专注与休息期间默认勿扰。系统朗读需要 Windows 中文语音包。",
        "静音 声音 音量 免打扰 提醒",
    ),
    (
        7,
        "如何备份、迁移或恢复手帐？",
        "在设置底部导出手帐，再到目标电脑导入。导入会替换进度和待办，保留本机偏好及当前计时。导入前会保留原进度快照。文件是明文，请妥善保管。",
        "丢失 回档 存档 JSON 数据 还原",
    ),
    (
        7,
        "怎样使用快捷键和退出程序？",
        "在手帐中按 Alt + 1 到 Alt + 8 切换页面，F1 打开或收起帮助。启用全局快捷键后，Ctrl + Alt + E 打开手帐，Ctrl + Alt + H 切换桌宠显隐。右键桌宠或托盘图标选「退出」可完全关闭。",
        "后台 关掉 热键",
    ),
    (
        7,
        "开机启动、节能与卸载",
        "开机启动默认关闭。准备移动或卸载程序时，先关掉开机启动并导出手帐。设置里的节能模式可以降低动作刷新频率。安装版可在 Windows 已安装的应用中卸载。",
        "自启 启动项 电量 性能",
    ),
)


class Guide(QWidget):
    def __init__(self, pages, jump):
        super().__init__()
        self.jump = jump
        self.pages = pages
        self.cards = []
        self.matches = []
        self.context = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.setSpacing(12)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("搜索使用帮助")
        self.search.setPlaceholderText("搜索帮助，例如「穿透」「备份」「开机启动」")
        self.back = button("返回", lambda: self.jump(self.context))
        layout.addWidget(row(self.search, self.back))
        self.count = label("", 13, "#766e89")
        layout.addWidget(row(self.count, None, label("Enter 打开首项  ·  Esc 返回", 12, "#766e89")))
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        body, self.listing = box(gap=12, pad=(0, 0, 5, 0))
        self.scroll.setWidget(body)
        layout.addWidget(self.scroll, 1)
        for page, title, answer, aliases in TOPICS:
            glyph, name = pages[page]
            card, group = box(card=True, gap=6, pad=(16, 12, 12, 15))
            go = button(name, lambda index=page: self.jump(index), "flat", "arrow")
            group.addWidget(row(symbol(glyph, PURPLE, 19), label(title, 15, INK, True), None, go))
            group.addWidget(label(answer, 14, "#695d80", wrap=True))
            terms = " ".join((name, title, answer, aliases)).casefold()
            self.cards.append((page, card, terms))
        self.empty = label("没有找到匹配的帮助。试试「提醒」「移动」或「找回」。", 14, "#766e89", wrap=True)
        self.listing.addWidget(self.empty)
        self.listing.addStretch()
        self.search.textChanged.connect(self.filter)
        self.search.returnPressed.connect(self.open_first)

    def reset(self, context):
        self.context = context
        self.back.setText("返回" + self.pages[context][1])
        self.cards = sorted(self.cards, key=lambda row: (row[0] != context, row[0]))
        for i, (_, card, _) in enumerate(self.cards):
            self.listing.insertWidget(i, card)
        self.search.clear()
        self.filter()
        self.search.setFocus(Qt.ShortcutFocusReason)

    def filter(self, *_):
        words = self.search.text().casefold().split()
        self.matches.clear()
        for page, card, terms in self.cards:
            show = all(word in terms for word in words)
            card.setVisible(show)
            if show:
                self.matches.append((page, card))
        self.empty.setVisible(not self.matches)
        self.count.setText(
            f"找到 {len(self.matches)} 条帮助" if words else f"离线帮助   ·   {len(self.matches)} 个常见问题"
        )
        self.scroll.verticalScrollBar().setValue(0)

    def open_first(self):
        if self.matches:
            self.jump(self.matches[0][0])
