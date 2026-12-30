import json
import time
from datetime import datetime, timedelta

import pytest

from src.journal import (
    AURAS,
    FOODS,
    LIMIT,
    TRIPS,
    Journal,
    JournalStore,
    daily_next,
    decode,
    encode,
    read_save,
    today,
)


def test_check_in_never_duplicates_rewards_and_missed_day_resets_streak():
    j = Journal()
    start = datetime(2026, 1, 1, 12)
    j.sign(start.timestamp())
    assert j.coins == 53 and j.bond == 3 and j.bag["bread"] == 4
    j.sign(start.timestamp())
    assert j.coins == 53
    j.sign((start + timedelta(days=1)).timestamp())
    assert j.streak == 2 and j.totals["days"] == 2
    j.sign(start.timestamp())
    assert j.streak == 2 and j.coins == 67
    j.sign((start + timedelta(days=4)).timestamp())
    assert j.streak == 1 and j.totals["days"] == 3


def test_daily_quests_grant_once_and_reset():
    j = Journal()
    now = time.time()
    for _ in range(24):
        j.touch(now)
    assert j.coins == 45 and j.bond == 15 and j.mood == 100
    j.feed("cake")
    assert j.coins == 50 and j.bag["cake"] == 0
    j.feed("cake")
    assert j.bag["cake"] == 0 and j.coins == 50
    j.win(12)
    j.win(9)
    assert j.coins == 75 and j.best == 9
    j.advance(now + 2 * 86400)
    assert j.daily == {} and j.totals["game"] == 2


@pytest.mark.parametrize("k", FOODS)
def test_buy_eat_and_reward(k):
    j = Journal()
    before = j.bag[k]
    j.shop(k)
    assert j.coins == 40 - FOODS[k][1] and j.bag[k] == before + 1
    j.feed(k)
    assert j.bag[k] == before and j.bond == 3
    j.coins = 0
    j.shop(k)
    assert j.bag[k] == before
    assert decode(encode(j)) == j


@pytest.mark.parametrize("k", AURAS)
def test_unlock_charged_only_once(k):
    j = Journal(coins=100)
    j.shop(k)
    j.shop("none")
    j.shop(k)
    assert j.coins == 100 - AURAS[k][1] and j.aura == k
    assert j.owned.count(k) == 1


@pytest.mark.parametrize("idx", range(len(TRIPS)))
def test_trip_survives_reload_and_rewards_once(idx):
    now = int(time.time())
    j = Journal()
    j.depart(idx, now)
    j.depart((idx + 1) % len(TRIPS), now)
    assert j.energy == 80
    due = now + TRIPS[idx][1]
    assert not j.advance(due - 1)
    restored = decode(encode(j))
    assert restored.advance(due, offline=True)
    assert not restored.advance(due + 300)
    assert restored.coins == 40 + TRIPS[idx][2]
    assert restored.cards == [idx] and not restored.trip


def test_aging_is_bounded_and_partition_invariant():
    now = 1773000000
    a, b = Journal(last=now), Journal(last=now)
    for i in range(120):
        a.advance(now + 60 * (i + 1))
    b.advance(now + 7200)
    assert a == b
    a.advance(now + 7200 + 60 * 60 * 72, offline=True)
    assert 10 <= a.food <= 100 and 20 <= a.mood <= 100 and a.energy == 100
    a.advance(now)
    assert a.last == now


def test_reminders_are_coalesced_private_and_recoverable():
    now = int(time.time())
    j = Journal()
    j.add("单次私密文本", now)
    j.add("每日私密文本", now - 86400 * 3, 700)
    j.add("已完成", now, 820)
    j.toggle(j.errands[2])
    j.options["water"] = 25
    j.water_due = now - 1000
    notices = j.advance(now, offline=True)
    assert len(notices) == 3 and all("私密" not in s for s in notices)
    assert j.inbox == ["每日私密文本", "单次私密文本"]
    assert j.errands[0]["due"] == 0
    assert j.errands[1]["due"] == daily_next(now, 700) > now
    assert not j.errands[2]["done"]
    assert j.water_due == now + 1500
    assert decode(encode(j)).advance(now) == []


def test_tasks_normalize_pasted_text_and_never_block_saving():
    j = Journal()
    assert j.add("  first\nsecond\t第三段\x00  ")
    assert j.errands[0]["text"] == "first second 第三段"
    assert not j.add("\t\n\x00")
    j.add("x" * 100)
    assert len(j.errands[1]["text"]) == 80
    for _ in range(4):
        j.toggle(j.errands[0])
    assert j.totals["task"] == 1
    assert decode(encode(j)) == j


def test_new_day_daily_alarm_chooses_future_local_time():
    now = datetime(2026, 12, 31, 23, 59).timestamp()
    assert today(daily_next(now, 23 * 60 + 59)) == "2027-01-01"


@pytest.mark.parametrize(
    "field,value",
    [
        ("version", 2),
        ("last", -2),
        ("coins", True),
        ("bond", "1"),
        ("energy", 107),
        ("cards", [-1]),
        ("cards", [[0]]),
        ("aura", "invalid"),
        ("bag", {"cake": 1}),
        ("options", {"start_on_login": True}),
        ("events", ["x" * 201]),
        ("errands", [{}]),
        ("trip", {"index": 5, "due": 0}),
        ("timer", {"seconds": 1}),
        ("inbox", ["\x00"]),
        ("daily", {"unknown": 999}),
        ("owned", ["none", "none"]),
        ("unexpected", "key"),
        ("day", "invalid"),
    ],
)
def test_import_validation_rejects_invalid_types_and_unknown_fields(field, value):
    data = json.loads(encode(Journal()))
    data[field] = value
    with pytest.raises(ValueError):
        decode(json.dumps(data).encode())


def test_oversized_and_truncated_saves_are_rejected(tmp_path):
    path = tmp_path / "journal.json"
    path.write_bytes(b" " * LIMIT + b"{}")
    with pytest.raises(ValueError):
        read_save(path)
    with pytest.raises(ValueError):
        decode(b'{"version":1')


def test_recovery_saves_preserved_copy_and_protects_both_damaged_files(tmp_path):
    store = JournalStore(tmp_path / "journal.json")
    previous = store.load()
    store.save(previous)
    store.save(Journal(coins=77))
    store.path.write_bytes(b"broken")
    assert store.load() == previous and store.warning
    store.save(previous)
    assert read_save(store.path) == previous
    assert b"broken" in [p.read_bytes() for p in tmp_path.glob("*.preserved")]
    store.path.write_bytes(b"corrupt")
    store.backup.write_bytes(b"also corrupt")
    store.load()
    assert store.blocked
    with pytest.raises(OSError):
        store.save(Journal())
    assert store.path.read_bytes() == b"corrupt" and store.backup.read_bytes() == b"also corrupt"


def test_failed_atomic_replacement_leaves_prior_profile_and_no_temp(monkeypatch, tmp_path):
    store = JournalStore(tmp_path / "journal.json")
    first = Journal()
    store.save(first)
    from src import journal

    replace = journal.os.replace

    def fail(src, dst):
        if dst == store.path:
            raise OSError("test")
        replace(src, dst)

    monkeypatch.setattr(journal.os, "replace", fail)
    with pytest.raises(OSError):
        store.save(Journal(coins=19))
    assert read_save(store.path) == first
    assert not list(tmp_path.glob(".journal-*"))


@pytest.mark.parametrize("due,minute", [(10413792000, -1), (-1, -1), (0, 60), (123, 1440), (True, -1)])
def test_unrepresentable_alarms_cannot_poison_the_profile(due, minute):
    j = Journal()
    assert not j.add("time", due, minute)
    assert decode(encode(j)) == j and not j.errands


def test_hat_price_ownership_and_backwards_compatibility():
    j = Journal()
    j.wear("crescent")
    assert j.pin == "plain" and j.coins == 40
    j.wear("butterfly")
    j.wear("bow")
    j.wear("butterfly")
    assert j.pin == "butterfly" and j.coins == 5
    raw = json.loads(encode(j))
    for k in ("pins", "pin", "inbox"):
        del raw[k]
    del raw["options"]["reading"]
    assert decode(json.dumps(raw).encode()).pin == "plain"


def test_completed_daily_task_rearms_after_midnight_even_after_reload():
    day = datetime(2026, 12, 29, 10)
    now = day.timestamp()
    j = Journal(last=int(now))
    j.add("morning", int(now), 600)
    j.add("once")
    j.toggle(j.errands[1], now=now)
    for n in range(7):
        now = (day + timedelta(days=n)).timestamp()
        assert len(j.advance(now, offline=True)) == 1
        assert j.inbox == ["morning"] * (n + 1)
        j.toggle(j.errands[0], now=now + 5)
        assert j.errands[0]["done"] and j.errands[1]["done"]
        j = decode(encode(j))
    assert j.totals["task"] == 8


def test_daily_early_completion_survives_offline_until_next_day():
    day = datetime(2026, 12, 30, 10)
    due = int(day.timestamp())
    j = Journal(last=due - 7200)
    j.add("early", due, 600)
    j.toggle(j.errands[0], now=due - 3600)
    j = decode(encode(j))
    tomorrow = int((day + timedelta(days=1)).timestamp())
    assert j.advance(tomorrow - 60, offline=True) == []
    assert j.errands[0]["due"] == tomorrow
    assert not j.errands[0]["done"]
    assert len(j.advance(tomorrow)) == 1


@pytest.mark.parametrize(
    "name",
    [
        "journal-v1.backup.json",
        "agent-v1.json",
        "agent-key.bin",
        "credentials.dat",
        "window-layout-v1.json",
        "before-import.json",
        ".env.local",
        "session.lock",
        "crash.log",
        "elaina.log.1",
        "old.preserved",
        "settings.json",
    ],
)
def test_private_and_misplaced_files_block_packaging(tmp_path, name):
    from tools.package_release import validate_contents

    folder = tmp_path / "_internal/config"
    folder.mkdir(parents=True)
    (folder / "settings.json").write_text("{}")
    validate_contents(tmp_path)
    (tmp_path / name).write_text("unrelated")
    with pytest.raises(RuntimeError):
        validate_contents(tmp_path)


def test_migrate_journal_without_cosmetic_options_and_game_record():
    raw = json.loads(encode(Journal(coins=77)))
    del raw["best_mail"]
    for key in ("theme", "scene", "petting", "counter", "ambient", "game_sound"):
        del raw["options"][key]
    restored = decode(json.dumps(raw).encode())
    assert restored.coins == 77 and restored.best_mail == 0
    assert restored.options["theme"] == "light" and not restored.options["game_sound"]
    for key in ("theme", "scene"):
        updated = json.loads(encode(restored))
        updated["options"][key] = "unknown"
        with pytest.raises(ValueError):
            decode(json.dumps(updated).encode())


def test_weekly_focus_is_attributed_to_completion_day_and_keeps_31_entries():
    end = datetime(2027, 1, 7, 10, 15)
    profile = Journal()
    for i in range(40):
        stamp = (end - timedelta(days=39 - i)).timestamp()
        profile.finish_focus(25 * 60, stamp)
    assert len(profile.focus_days) == 31
    assert profile.totals["focus"] == 1000 and profile.daily["focus"] == 25
    profile.finish_focus(45 * 60, (end - timedelta(days=1)).timestamp())
    report = decode(encode(profile)).week(end.timestamp())
    assert [minutes for day, minutes in report] == [25, 25, 25, 25, 25, 70, 25]
    assert profile.daily["focus"] == 25 and profile.totals["focus"] == 1045


def test_focus_day_migration_and_strict_validation():
    raw = json.loads(encode(Journal(day="2026-12-30", daily={"focus": 25})))
    del raw["focus_days"]
    assert decode(json.dumps(raw).encode()).focus_days == {"2026-12-30": 25}
    for days in ([], {"bad": 1}, {"2026-12-25": -1}, {"2026-12-25": 1.1}, {"2026-12-25": False}):
        raw["focus_days"] = days
        with pytest.raises(ValueError):
            decode(json.dumps(raw).encode())


def test_leap_year_of_play_unlocks_every_medal_without_seeded_inventory(monkeypatch):
    """Exercise the normal economy for a leap year, including daily save/load."""
    from types import SimpleNamespace

    from src.journal import BADGES, CHARMS

    start = datetime(2028, 1, 1, 9, 0)
    now = int(start.timestamp())
    monkeypatch.setattr("src.journal.time", SimpleNamespace(time=lambda: now))
    journal = Journal()
    assert journal.add("每天整理书桌", now, 9 * 60)
    unlocked = None
    for i in range(366):
        now = int((start + timedelta(days=i)).timestamp())
        notices = journal.advance(now, offline=True)
        assert len(notices) == 1 and journal.inbox[0] == "每天整理书桌"
        assert not journal.errands[0]["done"]
        journal.toggle(journal.errands[0], now=now)
        journal.sign(now)
        journal.feed("bread")
        for _ in range(3):
            journal.touch(now)
        journal.win(9)
        journal.deliver(28)
        journal.finish_focus(25 * 60, now)
        dest = i % len(TRIPS)
        journal.depart(dest, now)
        assert journal.trip["index"] == dest
        now += TRIPS[dest][1]
        assert len(journal.advance(now)) == 1
        for name in AURAS:
            if name not in journal.owned:
                journal.shop(name)
        for name in CHARMS:
            if name not in journal.pins:
                journal.wear(name)
        assert journal.coins >= 0 and journal.bag["bread"] == 3
        if unlocked is None and all(journal.badge_count(key) >= goal for _, _, key, goal in BADGES):
            unlocked = i + 1
        journal = decode(encode(journal))
    assert unlocked and unlocked <= 366
    assert journal.streak == 366 and journal.totals["days"] == 366
    assert journal.totals["focus"] == 25 * 366 and journal.totals["task"] == 366
    assert len(journal.inbox) == 100 and len(journal.events) == 60 and len(journal.focus_days) == 31
    assert journal.day == "2028-12-31" and today(journal.errands[0]["due"]) == "2029-01-01"
    assert len(journal.cards) == len(TRIPS)


def test_full_unicode_journal_survives_save_backup_and_recovery(tmp_path):
    store = JournalStore(tmp_path / "journal-v1.json")
    journal = Journal()
    for i in range(100):
        assert journal.add(f"{i:03d}" + "🌠" * 77)
        journal.inbox.append(journal.errands[-1]["text"])
    for _ in range(60):
        journal.record("旅行" * 85)
    assert not journal.add("超过上限")
    store.save(journal)
    assert store.path.stat().st_size < LIMIT
    assert store.load() == journal and read_save(store.backup) == journal
    store.path.write_bytes(b"corrupt")
    recovered = JournalStore(store.path)
    assert recovered.load() == journal and recovered.recovering
    recovered.save(journal)
    assert read_save(store.path) == journal and read_save(store.backup) == journal
    assert any(path.read_bytes() == b"corrupt" for path in tmp_path.glob("*.preserved"))
