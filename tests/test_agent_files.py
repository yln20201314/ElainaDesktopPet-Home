"""Only synthetic files under pytest's own temporary folders are touched."""

import os
from pathlib import Path

import pytest

from src.agent_files import scan


def test_preview_is_read_only_and_mixed_types_round_trip(tmp_path):
    examples = {
        "出发.JpG": "图片",
        "周报.docx": "文档",
        "茶点.pdf": "文档",
        "故事.flac": "音频",
        "旅行.mp4": "视频",
        "备份.7z": "压缩包",
    }
    for name in examples:
        (tmp_path / name).write_text(name, encoding="utf8")
    plan = scan(tmp_path)
    assert plan.root == tmp_path and plan.skipped == 0
    assert isinstance(plan.moves, tuple)
    assert {p.name for p in tmp_path.iterdir()} == set(examples)
    assert dict(plan.moves) == {
        tmp_path / name: tmp_path / "伊蕾娜整理" / group / name for name, group in examples.items()
    }
    result = plan.apply()
    assert result.failed == 0 and result.moves == plan.moves
    for original, target in result.moves:
        assert not original.exists() and target.read_text(encoding="utf8") == original.name
    undo = result.undo()
    assert undo.failed == 0 and dict(undo.moves) == {b: a for a, b in result.moves}
    for original, target in result.moves:
        assert not target.exists() and original.read_text(encoding="utf8") == original.name
    assert not result.undo().moves


def test_skip_unrecognized_private_programs_links_and_subfolders(tmp_path):
    names = [
        "app.exe",
        "app.bat",
        "链接.lnk",
        "web.url",
        "photo.jpg.cmd",
        "桌面.ini",
        ".private.jpg",
        "session.lock",
        "~$编辑中.docx",
        "家书.docm",
        "草稿.json",
        "任意.bin",
        "spoof\u202e.exe.jpg",
    ]
    for name in names:
        (tmp_path / name).write_bytes(b"abc")
    subfolder = tmp_path / "folder.png"
    subfolder.mkdir()
    (subfolder / "code.txt").write_text("keep")
    source = tmp_path / "twin.jpg"
    source.write_text("keep")
    (tmp_path / "linked.jpg").hardlink_to(source)
    plan = scan(tmp_path)
    assert not plan.moves and plan.skipped == len(names) + 3
    assert not plan.apply().moves and not (tmp_path / "伊蕾娜整理").exists()
    assert (subfolder / "code.txt").read_text() == "keep"


def test_only_previewed_unchanged_files_can_move(tmp_path):
    names = ("updated.txt", "missing.txt", "replaced.txt", "collide.txt", "ok.txt")
    for name in names:
        (tmp_path / name).write_text("old")
    plan = scan(tmp_path)
    (tmp_path / "updated.txt").write_text("changed data")
    (tmp_path / "missing.txt").rename(tmp_path / "renamed.txt")
    replaced = tmp_path / "replaced.txt"
    original = replaced.stat()
    replaced.rename(tmp_path / "keep.txt")
    replaced.write_text("new")
    os.utime(replaced, ns=(original.st_atime_ns, original.st_mtime_ns))
    collision = tmp_path / "伊蕾娜整理" / "文档" / "collide.txt"
    collision.parent.mkdir(parents=True)
    collision.write_text("existing")
    result = plan.apply()
    assert result.failed == 4 and [s.name for s, _ in result.moves] == ["ok.txt"]
    assert collision.read_text() == "existing" and (tmp_path / "collide.txt").read_text() == "old"
    assert replaced.read_text() == "new" and (tmp_path / "keep.txt").read_text() == "old"
    assert (tmp_path / "updated.txt").read_text() == "changed data"
    assert (tmp_path / "renamed.txt").read_text() == "old"
    assert (tmp_path / "collide.txt") not in dict(scan(tmp_path).moves)


def test_undo_never_overwrites_or_restores_modified_files(tmp_path):
    for name in ("changed.txt", "reused.txt", "intact.txt"):
        (tmp_path / name).write_text("old")
    result = scan(tmp_path).apply()
    changed = dict(result.moves)[tmp_path / "changed.txt"]
    changed.write_text("modified in archive")
    (tmp_path / "reused.txt").write_text("new")
    undo = result.undo()
    assert undo.failed == 2 and [p.name for _, p in undo.moves] == ["intact.txt"]
    assert (tmp_path / "reused.txt").read_text() == "new"
    assert dict(result.moves)[tmp_path / "reused.txt"].read_text() == "old"
    assert changed.read_text() == "modified in archive"
    assert (tmp_path / "intact.txt").read_text() == "old"

    assert undo.retry is not None
    assert undo.retry.moves == tuple(pair for pair in result.moves if pair[0].name != "intact.txt")
    (tmp_path / "reused.txt").rename(tmp_path / "new-copy.txt")
    retried = undo.retry.undo()
    assert retried.failed == 1 and [p.name for _, p in retried.moves] == ["reused.txt"]
    assert (tmp_path / "reused.txt").read_text() == "old"
    assert (tmp_path / "new-copy.txt").read_text() == "new"
    assert retried.retry.moves == ((tmp_path / "changed.txt", changed),)
    assert not retried.retry.undo().moves and changed.read_text() == "modified in archive"


def test_undo_retry_is_cleared_only_after_last_conflict_resolves(tmp_path):
    original = tmp_path / "same.txt"
    original.write_text("first")
    applied = scan(tmp_path).apply()
    assert applied.retry is None
    original.write_text("new")
    failed = applied.undo()
    assert failed.failed == 1 and failed.retry.moves == applied.moves
    original.rename(tmp_path / "keep.txt")
    restored = failed.retry.undo()
    assert restored.failed == 0 and restored.retry is None
    assert original.read_text() == "first" and (tmp_path / "keep.txt").read_text() == "new"


@pytest.mark.skipif(os.name != "nt", reason="Windows reserved device names")
def test_windows_without_isreserved_can_organize_and_rejects_each_unsafe_component(tmp_path, monkeypatch):
    monkeypatch.delattr(os.path, "isreserved", raising=False)
    source = tmp_path / "生活记录.pdf"
    source.write_bytes(b"ok")
    result = scan(tmp_path).apply()
    assert len(result.moves) == 1 and result.undo().failed == 0
    for component in ("a:b", "aux.txt", "Nul .jpg", "COM¹.txt", "LPT9", "CONIN$", "tail.", "space ", "a?b"):
        with pytest.raises(ValueError):
            scan(tmp_path / component / "child")


def test_reject_unsafe_roots_and_output_file_collisions(tmp_path):
    with pytest.raises(ValueError):
        scan(Path("."))
    with pytest.raises(ValueError):
        scan(tmp_path / ".." / tmp_path.name)
    (tmp_path / "伊蕾娜整理").write_text("keep")
    (tmp_path / "book.pdf").write_text("keep")
    assert not scan(tmp_path).moves
    assert (tmp_path / "伊蕾娜整理").read_text() == "keep"


def test_reject_nesting_and_unusable_destination(tmp_path):
    category = tmp_path / "伊蕾娜整理" / "图片"
    category.mkdir(parents=True)
    (category / "one.jpg").write_bytes(b"one")
    with pytest.raises(ValueError):
        scan(category)
    (category.parent / "文档").write_bytes(b"already a file")
    (tmp_path / "new.txt").write_bytes(b"two")
    (tmp_path / "new.JPG").write_bytes(b"more")
    plan = scan(tmp_path)
    assert plan.moves == ((tmp_path / "new.JPG", category / "new.JPG"),)
    assert plan.skipped == 2


def test_late_collision_and_locked_file_do_not_block_other_entries(tmp_path, monkeypatch):
    from src import agent_files

    names = ("busy.txt", "collision.txt", "ok.txt")
    for name in names:
        (tmp_path / name).write_text("before")
    plan = scan(tmp_path)
    rename = agent_files._rename

    def race(source, target):
        if source.name == "busy.txt":
            raise PermissionError
        if source.name == "collision.txt":
            target.write_text("appeared during move")
        rename(source, target)

    monkeypatch.setattr(agent_files, "_rename", race)
    result = plan.apply()
    assert result.failed == 2 and [p.name for p, _ in result.moves] == ["ok.txt"]
    assert (tmp_path / "busy.txt").read_text() == "before"
    assert (tmp_path / "collision.txt").read_text() == "before"
    assert dict(plan.moves)[tmp_path / "collision.txt"].read_text() == "appeared during move"


def test_change_during_directory_creation_is_detected(tmp_path, monkeypatch):
    from src import agent_files

    source = tmp_path / "book.txt"
    source.write_bytes(b"v1")
    plan = scan(tmp_path)
    check = agent_files._check_destination

    def race(path, *, create=False):
        check(path, create=create)
        if create:
            source.write_bytes(b"new contents")

    monkeypatch.setattr(agent_files, "_check_destination", race)
    assert plan.apply().failed == 1
    assert source.read_bytes() == b"new contents"


def test_same_size_edit_preserving_mtime_is_skipped_in_both_directions(tmp_path):
    import time

    source = tmp_path / "notes.txt"
    source.write_bytes(b"abc")
    plan = scan(tmp_path)

    def edit(path):
        info = path.stat()
        time.sleep(0.025)
        path.write_bytes(b"xyz" if path == source else b"zyx")
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))

    edit(source)
    assert plan.apply().failed == 1
    result = scan(tmp_path).apply()
    target = result.moves[0][1]
    edit(target)
    assert result.undo().failed == 1 and target.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows application directories")
def test_reject_program_and_device_roots(tmp_path, monkeypatch):
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    application = tmp_path / "app"
    application.mkdir()
    for path in (application, Path(tmp_path.anchor), Path(r"\\?\D:\sample"), Path(r"\\server\share\test")):
        with pytest.raises(ValueError):
            scan(path)


def test_reject_substituted_root_before_moving(tmp_path):
    selected = tmp_path / "我的资料"
    selected.mkdir()
    (selected / "a.txt").write_text("keep")
    plan = scan(selected)
    previous = tmp_path / "上次"
    selected.rename(previous)
    selected.mkdir()
    (previous / "a.txt").rename(selected / "a.txt")
    result = plan.apply()
    assert result.failed == 1 and not result.moves
    assert (selected / "a.txt").read_text() == "keep"


def test_reparse_point_cannot_redirect_output(tmp_path):
    selected = tmp_path / "源"
    outside = tmp_path / "外部"
    selected.mkdir()
    outside.mkdir()
    (selected / "data.txt").write_text("keep")
    plan = scan(selected)
    output = selected / "伊蕾娜整理"
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(outside), str(output))
    else:
        output.symlink_to(outside, target_is_directory=True)
    assert not scan(selected).moves
    assert plan.apply().failed == 1
    assert not list(outside.iterdir())
    assert (selected / "data.txt").read_text() == "keep"
    with pytest.raises(ValueError):
        scan(output)


@pytest.mark.skipif(os.name != "nt", reason="Windows file attributes")
def test_skip_hidden_system_and_changed_attributes(tmp_path):
    import ctypes
    import stat

    set_attrs = ctypes.windll.kernel32.SetFileAttributesW
    hidden = tmp_path / "hidden.txt"
    system = tmp_path / "system.png"
    hidden.write_text("keep")
    system.write_text("keep")
    plan = scan(tmp_path)
    assert set_attrs(str(hidden), stat.FILE_ATTRIBUTE_HIDDEN)
    assert set_attrs(str(system), stat.FILE_ATTRIBUTE_SYSTEM)
    assert not scan(tmp_path).moves
    assert plan.apply().failed == 2
    assert hidden.exists() and system.exists()
