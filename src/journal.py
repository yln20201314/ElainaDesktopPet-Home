"""Local-only companion simulation. No Qt, network requests or implicit user paths."""

from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

FOODS = {
    "bread": ("蜂蜜面包", 6, 26, 4, 3, "烤得正好！我可以再带一块上路吗？"),
    "tea": ("薄荷红茶", 8, 8, 8, 32, "茶香把瞌睡虫赶跑了。"),
    "cake": ("草莓蛋糕", 12, 18, 30, 6, "最后那颗草莓，我们一人一半。"),
}
AURAS = {
    "none": ("素色", 0, "#a89aba", "保留原画"),
    "starlight": ("流星雨", 0, "#ffe1a1", "金色星芒"),
    "petals": ("花吹雪", 30, "#ff97bd", "飘落的花瓣"),
    "snow": ("初雪", 45, "#a1dbff", "六角雪花"),
    "fireflies": ("夏夜", 60, "#72ebcc", "萤火微光"),
}
CHARMS = {
    "plain": ("原装", 0),
    "bow": ("绯红丝带", 0),
    "butterfly": ("琉璃蝶", 35),
    "crescent": ("月下蔷薇", 55),
}
TRIPS = (
    ("风铃小径", 60, 8, "风穿过玻璃风铃，我把最好听的那一声装进信封了。"),
    ("蔷薇花市", 300, 18, "在卖花人的摊位上，一只小猫睡在找零钱的盒子里。"),
    ("星砂海岸", 900, 35, "潮水退去，沙滩上多了一整个星空。"),
    ("云端书塔", 1800, 55, "这里的书会自己飞回书架，只有游记总是迷路。"),
    ("月影之城", 3600, 90, "城里的人把愿望写在灯上。猜猜我写了什么？"),
)
QUESTS = (("touch", "摸摸帽子", 3), ("feed", "分享点心", 1), ("game", "完成一次翻牌", 1))
BADGES = (
    ("初次见面", "第一次签到", "days", 1),
    ("点心大师", "分享 10 份点心", "feed", 10),
    ("心有灵犀", "亲密度达到 100", "bond", 100),
    ("小小旅人", "带回 5 张明信片", "cards", 5),
    ("魔法学徒", "完成 3 次翻牌", "game", 3),
    ("时光收藏家", "累计专注 60 分钟", "focus", 60),
    ("说到做到", "完成 5 项待办", "task", 5),
    ("七日之约", "累计签到 7 天", "days", 7),
    ("衣橱收藏家", "拥有全部光效", "looks", len(AURAS)),
    ("星河信使", "飞行得分达到 25 分", "airmail", 25),
    ("魔女的帽盒", "收齐全部帽饰", "pins", len(CHARMS)),
    ("掌间温度", "累计摸摸 50 次", "touch", 50),
)
OPTIONS = dict(
    opacity=100,
    effects=True,
    bubbles=True,
    voice=False,
    chime=False,
    silent=False,
    quiet_focus=True,
    pause_hidden=True,
    tray_start=False,
    fullscreen=False,
    follow=False,
    speed=100,
    gravity=True,
    snap=False,
    hourly=False,
    water=0,
    nickname="旅行者",
    greeting=True,
    hotkeys=False,
    economy=False,
    reading=True,
    counter=True,
    ambient=True,
    petting=True,
    scene="auto",
    game_sound=False,
    theme="light",
)
LIMIT = 512 * 1024
TASK_LENGTH = 80
NICKNAME_LENGTH = 16
TASK_CAPACITY = 100


def clean_line(text):
    # Retain the joiners used by combined emoji and connected scripts.
    text = "".join(c if c.isprintable() or c in ("\u200c", "\u200d") else " " for c in text)
    return " ".join(text.split()) if any(c.isprintable() and not c.isspace() for c in text) else ""


def today(now):
    return datetime.fromtimestamp(now).date().isoformat()


def daily_next(now, minute):
    current = datetime.fromtimestamp(now)
    target = current.replace(hour=minute // 60, minute=minute % 60, second=0, microsecond=0)
    if target.timestamp() <= now:
        target += timedelta(days=1)
    return int(target.timestamp())


@dataclass
class Journal:
    version: int = 1
    coins: int = 40
    bond: int = 0
    food: int = 68
    mood: int = 82
    energy: int = 90
    last: int = field(default_factory=lambda: int(time.time()))
    day: str = ""
    signed: str = ""
    streak: int = 0
    aura: str = "none"
    pin: str = "plain"
    pins: list = field(default_factory=lambda: ["plain", "bow"])
    owned: list = field(default_factory=lambda: ["none", "starlight"])
    bag: dict = field(default_factory=lambda: {"bread": 3, "tea": 2, "cake": 1})
    options: dict = field(default_factory=lambda: OPTIONS.copy())
    daily: dict = field(default_factory=dict)
    totals: dict = field(default_factory=dict)
    cards: list = field(default_factory=list)
    errands: list = field(default_factory=list)
    events: list = field(default_factory=list)
    inbox: list = field(default_factory=list)
    trip: dict = field(default_factory=dict)
    timer: dict = field(default_factory=dict)
    water_due: int = 0
    best: int = 0
    best_mail: int = 0
    focus_days: dict = field(default_factory=dict)

    @property
    def level(self):
        return self.bond // 50 + 1

    def badge_count(self, key):
        return {
            "bond": self.bond,
            "cards": len(self.cards),
            "looks": len(self.owned),
            "airmail": self.best_mail,
            "pins": len(self.pins),
        }.get(key, self.totals.get(key, 0))

    def record(self, text, now=None):
        stamp = datetime.fromtimestamp(time.time() if now is None else now).strftime("%m/%d  %H:%M")
        self.events.insert(0, f"{stamp}     {text}")
        del self.events[60:]

    def rollover(self, now):
        key = today(now)
        if self.day < key:
            # A checkmark belongs to one local day. When we were closed at the
            # previous reminder, skip that completed occurrence as well.
            if self.day:
                for item in self.errands:
                    if item["minute"] < 0:
                        continue
                    if item["done"] and today(item["due"]) <= self.day:
                        hour, minute = divmod(item["minute"], 60)
                        target = datetime.fromtimestamp(now).replace(
                            hour=hour, minute=minute, second=0, microsecond=0
                        )
                        item["due"] = int(target.timestamp())
                    item["done"] = item["rewarded"] = False
            self.day = key
            self.daily.clear()
            return True
        return False

    def credit(self, kind, count=1, *, now=None):
        now = time.time() if now is None else now
        self.rollover(now)
        self.daily[kind] = self.daily.get(kind, 0) + count
        self.totals[kind] = self.totals.get(kind, 0) + count
        for key, title, goal in QUESTS:
            if key == kind and self.daily[key] - count < goal <= self.daily[key]:
                self.coins += 5
                self.record(f"完成「{title}」，获得 5 枚星币", now)

    def sign(self, now):
        self.rollover(now)
        if self.signed >= today(now):
            return "今天已经签到啦。"
        yesterday = (date.fromisoformat(self.day) - timedelta(days=1)).isoformat()
        self.streak = self.streak + 1 if self.signed == yesterday else 1
        self.signed = self.day
        self.credit("days", now=now)
        self.bag["bread"] += 1
        self.bond += 3
        gain = 12 + min(7, self.streak)
        self.coins += gain
        msg = f"连续签到 {self.streak} 天，获得 {gain} 枚星币和一块面包"
        self.record(msg, now)
        return msg

    def touch(self, now):
        self.credit("touch", now=now)
        if self.daily["touch"] <= 15:
            self.bond += 1
        self.mood = min(100, self.mood + 3)

    def feed(self, key):
        label, _, food, mood, energy, phrase = FOODS[key]
        if not self.bag[key]:
            return f"{label}用完了，去小铺补充吧。"
        self.bag[key] -= 1
        self.food = min(100, self.food + food)
        self.mood = min(100, self.mood + mood)
        self.energy = min(100, self.energy + energy)
        self.bond += 3
        self.credit("feed")
        self.record(f"分享了{label}，亲密度 +3")
        return phrase

    def wear(self, key):
        name, price = CHARMS[key]
        if key not in self.pins:
            if self.coins < price:
                return "星币不够了，签到或翻牌试试吧。"
            self.pins.append(key)
            self.coins -= price
            self.record(f"收藏帽饰「{name}」，花费 {price} 枚星币")
        self.pin = key
        return f"已戴上「{name}」" if key != "plain" else "已取下帽饰"

    def shop(self, key):
        consumable = key in FOODS
        label, price, *_ = (FOODS if consumable else AURAS)[key]
        if not consumable and key in self.owned:
            self.aura = key
            return f"已换上「{label}」"
        if self.coins < price:
            return "星币不够了，签到或玩翻牌就能获得。"
        if consumable and self.bag[key] >= 999:
            return "背包已经装满了。"
        self.coins -= price
        if consumable:
            self.bag[key] += 1
        else:
            self.owned.append(key)
            self.aura = key
        self.record(f"购入{label}，花费 {price} 枚星币")
        return f"{label}已放入背包" if consumable else f"已解锁并换上「{label}」"

    def win(self, moves):
        self.best = min(self.best or moves, moves)
        self.credit("game")
        self.mood = min(100, self.mood + 12)
        self.bond += 2
        gain = 12 if moves <= 10 else 8
        self.coins += gain
        msg = f"{moves} 步配对成功，获得 {gain} 枚星币"
        self.record(msg)
        return msg

    def deliver(self, score):
        self.best_mail = max(self.best_mail, score)
        if not score:
            return "下一趟，试试瞄准金色信封吧。"
        gain = min(18, (score + 2) // 3)
        self.coins += gain
        self.bond += 2
        self.mood = min(100, self.mood + 8)
        msg = f"星河邮差获得 {score} 分，收下 {gain} 枚星币"
        self.record(msg)
        return msg

    def depart(self, index, now):
        if self.trip:
            return "这段旅程还没结束。"
        name, seconds, *_ = TRIPS[index]
        if self.energy < 10:
            return "旅途需要 10 点精力，先喝红茶或睡一觉吧。"
        self.energy -= 10
        self.trip = dict(index=index, due=int(now) + seconds)
        self.record(f"出发前往{name}", now)
        return f"向{name}出发！回来给你寄明信片。"

    def finish_focus(self, seconds, now):
        minutes = seconds // 60
        if minutes:
            day = today(now)
            self.focus_days[day] = self.focus_days.get(day, 0) + minutes
            if len(self.focus_days) > 31:
                self.focus_days.pop(min(self.focus_days))
            if self.day <= day:
                self.credit("focus", minutes, now=now)
            else:
                self.totals["focus"] = self.totals.get("focus", 0) + minutes
            self.coins += minutes
            self.bond += max(1, minutes // 5)
            self.record(f"完成 {minutes} 分钟专注，获得 {minutes} 枚星币", now)

    def week(self, now):
        end = datetime.fromtimestamp(now).date()
        dates = [end - timedelta(days=i) for i in reversed(range(7))]
        return [(d, self.focus_days.get(d.isoformat(), 0)) for d in dates]

    def add(self, text, due=0, minute=-1):
        text = clean_line(text)
        if (
            not text
            or len(self.errands) >= TASK_CAPACITY
            or type(due) is not int
            or not 0 <= due <= 10**10
            or type(minute) is not int
            or not -1 <= minute < 1440
            or (minute >= 0 and not due)
        ):
            return False
        self.errands.append(
            dict(text=text[:TASK_LENGTH], due=int(due), minute=minute, done=False, rewarded=False)
        )
        return True

    def toggle(self, item, *, now=None):
        now = time.time() if now is None else now
        self.rollover(now)
        item["done"] = not item["done"]
        if item["done"] and not item["rewarded"]:
            item["rewarded"] = True
            self.credit("task", now=now)

    def advance(self, now, *, sleeping=False, offline=False):
        """Coalesce overdue reminders, never replay an entire missed day."""
        notices = []
        self.rollover(now)
        if self.last > now:
            self.last = int(now)
        minutes = int(now - self.last) // 60
        if minutes:
            end = self.last + minutes * 60
            start = max(self.last, end - (6 * 3600 if offline else 24 * 3600))

            def steps(period):
                return end // (period * 60) - start // (period * 60)

            self.food = max(10, self.food - steps(8))
            self.mood = max(20, self.mood - steps(12))
            if offline or sleeping:
                self.energy = min(100, self.energy + (steps(4) if offline else minutes * 4))
            else:
                self.energy = max(0, self.energy - steps(10))
            self.last = end
        if self.trip and self.trip["due"] <= now:
            index = self.trip["index"]
            name, _, gain, _ = TRIPS[index]
            if index not in self.cards:
                self.cards.append(index)
            self.coins += gain
            self.bond += 5
            self.trip.clear()
            msg = f"收到来自{name}的明信片和 {gain} 枚星币"
            notices.append(msg)
            self.record(msg, now)
        for item in self.errands:
            if item["due"] and item["due"] <= now:
                if not item["done"]:
                    self.inbox.insert(0, item["text"])
                    del self.inbox[100:]
                    notices.append("有待办已到时间，打开专注清单查看。")
                if item["minute"] >= 0:
                    item["due"] = daily_next(now, item["minute"])
                    item["done"] = False
                else:
                    item["due"] = 0
        water = self.options["water"]
        if water and self.water_due <= now:
            if self.water_due:
                notices.append("喝口水，活动一下肩膀吧。")
            self.water_due = int(now) + water * 60
        return notices


def decode(raw: bytes) -> Journal:
    """Strict schema for imports and recovery. No commands, paths or API credentials."""

    def check(ok):
        if not ok:
            raise ValueError("存档格式或版本不匹配")

    def integer(n, lo=0, hi=10**10):
        return type(n) is int and lo <= n <= hi

    def string(s, size):
        return (
            type(s) is str
            and len(s) <= size
            and not any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in s)
        )

    check(len(raw) <= LIMIT)
    data = json.loads(raw.decode("utf-8-sig"))
    if isinstance(data, dict):
        data.setdefault("inbox", [])
        data.setdefault("best_mail", 0)
        if "focus_days" not in data:
            data["focus_days"] = {}
            if isinstance(data.get("daily"), dict) and isinstance(data.get("day"), str) and data["day"]:
                if data["daily"].get("focus"):
                    data["focus_days"][data["day"]] = data["daily"]["focus"]
        data.setdefault("pin", "plain")
        data.setdefault("pins", ["plain", "bow"])
        if isinstance(data.get("options"), dict):
            for key in ("reading", "counter", "ambient", "petting", "scene", "game_sound", "theme"):
                data["options"].setdefault(key, OPTIONS[key])
    check(isinstance(data, dict) and data.keys() == Journal.__dataclass_fields__.keys())
    j = Journal(**data)
    check(integer(j.version, 1, 1))
    for key in ("coins", "bond", "last", "streak", "water_due", "best", "best_mail"):
        check(integer(data[key]))
    for key in ("food", "mood", "energy"):
        check(integer(data[key], 0, 100))
    for d in (j.day, j.signed):
        check(string(d, 10) and (not d or date.fromisoformat(d).isoformat() == d))
    check(isinstance(j.focus_days, dict) and len(j.focus_days) <= 31)
    for d, minutes in j.focus_days.items():
        check(string(d, 10) and date.fromisoformat(d).isoformat() == d and integer(minutes))
    check(isinstance(j.pins, list) and all(isinstance(k, str) and k in CHARMS for k in j.pins))
    check("plain" in j.pins and len(j.pins) == len(set(j.pins)) and j.pin in j.pins)
    check(isinstance(j.owned, list) and all(isinstance(k, str) and k in AURAS for k in j.owned))
    check("none" in j.owned and len(j.owned) == len(set(j.owned)) and j.aura in j.owned)
    check(
        isinstance(j.bag, dict) and j.bag.keys() == FOODS.keys() and all(integer(n) for n in j.bag.values())
    )
    check(isinstance(j.options, dict) and j.options.keys() == OPTIONS.keys())
    for key, default in OPTIONS.items():
        check(type(j.options[key]) is type(default))
    check(j.options["scene"] in ("auto", "morning", "twilight"))
    check(j.options["theme"] in ("light", "night", "auto"))
    check(integer(j.options["opacity"], 30, 100) and integer(j.options["speed"], 50, 200))
    check(integer(j.options["water"], 0, 240) and string(j.options["nickname"], NICKNAME_LENGTH))
    for counts in (j.daily, j.totals):
        check(
            isinstance(counts, dict) and counts.keys() <= {"touch", "game", "feed", "days", "focus", "task"}
        )
        check(all(integer(n) for n in counts.values()))
    check(isinstance(j.cards, list) and all(integer(i, 0, len(TRIPS) - 1) for i in j.cards))
    check(len(set(j.cards)) == len(j.cards))
    check(isinstance(j.events, list) and len(j.events) <= 60 and all(string(s, 200) for s in j.events))
    check(isinstance(j.inbox, list) and len(j.inbox) <= 100 and all(string(t, TASK_LENGTH) for t in j.inbox))
    check(isinstance(j.errands, list) and len(j.errands) <= TASK_CAPACITY)
    for e in j.errands:
        check(isinstance(e, dict) and e.keys() == {"text", "due", "minute", "done", "rewarded"})
        check(
            string(e["text"], TASK_LENGTH)
            and integer(e["due"])
            and integer(e["minute"], -1, 1439)
            and (e["minute"] < 0 or e["due"])
        )
        check(type(e["done"]) is bool and type(e["rewarded"]) is bool)
    check(isinstance(j.trip, dict) and isinstance(j.timer, dict))
    if j.trip:
        check(
            j.trip.keys() == {"index", "due"}
            and integer(j.trip["due"])
            and integer(j.trip["index"], 0, len(TRIPS) - 1)
        )
    if j.timer:
        t = j.timer
        check(t.keys() == {"label", "seconds", "due", "paused"} and t["label"] in ("专注", "休息"))
        check(integer(t["seconds"], 1, 10800) and integer(t["paused"], 0, t["seconds"]) and integer(t["due"]))
        check(bool(t["due"]) != bool(t["paused"]))
    return j


def atomic_write(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".journal-", delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            # A Windows indexer can briefly hold either file open. Keep the
            # old contents intact while retrying the very same replacement.
            for delay in (0.008, 0.016, 0.032, None):
                try:
                    os.replace(temp, path)
                    break
                except PermissionError as exc:
                    if delay is None or getattr(exc, "winerror", None) not in (5, 32, 33):
                        raise
                    time.sleep(delay)
        finally:
            f.close()
            temp.unlink(missing_ok=True)


def read_save(path):
    with path.open("rb") as f:
        return decode(f.read(LIMIT + 1))


def encode(journal):
    raw = json.dumps(asdict(journal), ensure_ascii=False, indent=2, allow_nan=False).encode()
    decode(raw)
    return raw


class JournalStore:
    def __init__(self, path):
        self.path = path
        self.backup = path.with_suffix(".backup.json")
        self.rollback = path.with_name("before-import.json")
        self.warning = ""
        self.blocked = False
        self.recovering = False

    def load(self):
        missing = 0
        for path in (self.path, self.backup):
            try:
                journal = read_save(path)
                if path == self.backup:
                    self.warning = "已从上次备份恢复手帐。"
                    self.recovering = True
                return journal
            except FileNotFoundError:
                missing += 1
            except (OSError, ValueError, RecursionError):
                continue
        if missing != 2:
            self.blocked = True
            self.warning = "无法读取旧手帐，已保护原文件。本次进度请手动导出。"
        return Journal()

    def preserve_originals(self):
        # Keep unreadable data for later inspection, even after an explicit recovery.
        import shutil

        for p in (self.path, self.backup):
            if p.exists():
                shutil.copyfile(p, p.with_suffix(f".{time.time_ns()}.preserved"))

    def restore(self, current, candidate):
        """Commit a verified import before rotating either possible input file."""
        raw, previous = encode(candidate), encode(current)
        if self.blocked or self.recovering:
            self.preserve_originals()
        saved = self.path.with_name(f"before-import-{time.time_ns()}.json")
        atomic_write(saved, previous)
        # Until the main replacement succeeds both the old rollback and the
        # automatic backup remain untouched, even if one was selected as input.
        try:
            atomic_write(self.path, raw)
        except OSError:
            saved.unlink(missing_ok=True)
            raise
        damaged = self.blocked
        self.blocked = self.recovering = False
        self.warning = ""
        try:
            os.replace(saved, self.rollback)
        except OSError:
            self.warning = f"手帐已恢复，原进度另存为 {saved.name}"
        try:
            atomic_write(self.backup, raw if damaged else previous)
        except OSError:
            if not self.warning:
                self.warning = "手帐已恢复，自动备份写入失败，原进度在 before-import.json。"
        return self.warning

    def save(self, journal):
        if self.blocked:
            raise OSError(self.warning)
        raw = encode(journal)
        if self.recovering:
            self.preserve_originals()
            self.recovering = False
        try:
            previous = encode(read_save(self.path))
        except FileNotFoundError:
            previous = raw if not self.backup.exists() else None
        except (ValueError, RecursionError):
            previous = None
        if previous:
            atomic_write(self.backup, previous)
        atomic_write(self.path, raw)
