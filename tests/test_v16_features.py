"""v1.6.0 专项测试：扩展名全覆盖、特例文件、点文件开关、视频/音频分离、图书馆两级适配、二级细分、源空目录清理与历史删除。"""

from __future__ import annotations

from pathlib import Path

from core.db import HistoryDB
from core.executor import execute_plan, undo_batch
from core.library import generate_library_plan, scan_library
from core.rules import classify_file, generate_rule_plan
from core.scanner import scan_directory
from core.settings import RULE_PROFILES, UserSettings


def test_14_previously_missed_extensions_and_special_filenames_are_classified() -> None:
    expected = {
        "song.aac": "音频",
        "ring.m4r": "音频",
        "voice.amr": "音频",
        "sfx.ogg": "音频",
        "clip.wmv": "视频",
        "movie.rmvb": "视频",
        "banner.psd": "图片",
        "index.html": "代码",
        "style.css": "代码",
        "header.h": "代码",
        "deploy.sh": "代码",
        "Dockerfile": "代码",
        "Makefile": "代码",
        "font.ttf": "字体",
        "font.ttc": "字体",
        "app.db": "数据与配置",
        "debug.log": "数据与配置",
        "config.ini": "数据与配置",
        "patch.reg": "数据与配置",
        "cache.tmp": "数据与配置",
        "old.bak": "数据与配置",
        "raw.dat": "数据与配置",
        ".gitignore": "数据与配置",
    }
    for fname, cat in expected.items():
        ext = Path(fname).suffix.lower()
        assert classify_file(fname, ext) == cat, f"{fname} should map to {cat}"


def test_include_dotfiles_option_and_os_junk_always_skipped(tmp_path: Path) -> None:
    (tmp_path / ".gitignore").write_text("*.pyc\n", encoding="utf-8")
    (tmp_path / "normal.txt").write_text("hello", encoding="utf-8")
    (tmp_path / ".DS_Store").write_bytes(b"junk")
    (tmp_path / "Thumbs.db").write_bytes(b"junk")

    default_scan = scan_directory(tmp_path, include_dotfiles=False)
    assert [f.name for f in default_scan.files] == ["normal.txt"]

    dot_scan = scan_directory(tmp_path, include_dotfiles=True)
    names = sorted(f.name for f in dot_scan.files)
    assert names == [".gitignore", "normal.txt"]


def test_all_persona_profiles_separate_video_and_audio() -> None:
    for key in ("default", "developer", "office", "student", "designer"):
        cats = RULE_PROFILES[key]["categories"]
        assert isinstance(cats, dict)
        assert not any("音视频" in name for name in cats), f"{key} should separate video and audio"
        assert any("视频" in name for name in cats), f"{key} missing video category"
        assert any("音频" in name for name in cats), f"{key} missing audio category"


def test_library_separates_video_audio_data_and_reuses_existing_duplicate_dir(tmp_path: Path) -> None:
    src = tmp_path / "inbox"
    lib = tmp_path / "library"
    src.mkdir()
    (lib / "01_文档资料").mkdir(parents=True)
    (lib / "03_视频影像").mkdir(parents=True)
    (lib / "04_音乐音频").mkdir(parents=True)
    (lib / "08_数据文件").mkdir(parents=True)
    (lib / "10_重复文件").mkdir(parents=True)

    # 造一对源内重复文件 + 视频 + 音频 + 数据文件
    (src / "clip.wmv").write_bytes(b"video-bytes")
    (src / "voice.amr").write_bytes(b"audio-bytes")
    (src / "app.db").write_bytes(b"sqlite-bytes")
    (src / "doc_a.pdf").write_bytes(b"DUP-DOC")
    (src / "doc_b.pdf").write_bytes(b"DUP-DOC")

    scan = scan_directory(src)
    profile = scan_library(lib)
    assert profile.duplicate_dir == (lib / "10_重复文件").resolve()

    plans = generate_library_plan(scan, profile)
    by_name = {p.source_path.name: p for p in plans}

    assert by_name["clip.wmv"].target_path == (lib / "03_视频影像" / "clip.wmv").resolve()
    assert by_name["voice.amr"].target_path == (lib / "04_音乐音频" / "voice.amr").resolve()
    assert by_name["app.db"].target_path == (lib / "08_数据文件" / "app.db").resolve()

    dup_items = [p for p in plans if p.action == "quarantine_duplicate"]
    assert len(dup_items) == 1
    assert dup_items[0].target_path.parent == (lib / "10_重复文件").resolve()
    assert dup_items[0].requires_new_dir is False
    assert dup_items[0].user_approved is True
    assert dup_items[0].selected is True


def test_library_two_level_routing_without_creating_new_subdirs(tmp_path: Path) -> None:
    src = tmp_path / "inbox"
    lib = tmp_path / "library"
    src.mkdir()
    (lib / "01_文档资料" / "PDF").mkdir(parents=True)
    (lib / "02_图片图像" / "截图").mkdir(parents=True)
    (lib / "07_代码工程" / "Python").mkdir(parents=True)

    (src / "paper.pdf").write_bytes(b"pdf")
    (src / "微信截图_2026.png").write_bytes(b"png-shot")
    (src / "photo.png").write_bytes(b"png-normal")
    (src / "tool.py").write_bytes(b"print(1)")
    (src / "main.go").write_bytes(b"package main")

    scan = scan_directory(src)
    profile = scan_library(lib)
    plans = generate_library_plan(scan, profile)
    by_name = {p.source_path.name: p for p in plans}

    assert by_name["paper.pdf"].target_path == (lib / "01_文档资料" / "PDF" / "paper.pdf").resolve()
    assert by_name["微信截图_2026.png"].target_path == (lib / "02_图片图像" / "截图" / "微信截图_2026.png").resolve()
    assert by_name["tool.py"].target_path == (lib / "07_代码工程" / "Python" / "tool.py").resolve()
    # 无匹配二级目录的普通文件应稳妥落在一级目录，绝不擅自建新二级目录
    assert by_name["photo.png"].target_path == (lib / "02_图片图像" / "photo.png").resolve()
    assert by_name["main.go"].target_path == (lib / "07_代码工程" / "main.go").resolve()


def test_type_sub_mode_and_undo_cleans_two_levels(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    pdf = work / "report.pdf"
    py_file = work / "script.py"
    font = work / "regular.ttf"
    pdf.write_bytes(b"pdf")
    py_file.write_bytes(b"py")
    font.write_bytes(b"ttf")

    db = HistoryDB(tmp_path / "sub.db")
    scan = scan_directory(work)
    plans = generate_rule_plan(scan, mode="type_sub")
    report = execute_plan(work, plans, db=db)

    assert report.success_count == 3
    assert (work / "文档" / "PDF文档" / "report.pdf").exists()
    assert (work / "代码" / "Python" / "script.py").exists()
    # 字体保持一级不过度嵌套
    assert (work / "字体" / "regular.ttf").exists()

    undo_res = undo_batch(report.batch_id, db)
    assert undo_res["restored"] == 3
    assert pdf.exists() and py_file.exists() and font.exists()
    assert not (work / "文档").exists()
    assert not (work / "代码").exists()
    assert not (work / "字体").exists()


def test_cleanup_empty_source_dirs_only_removes_emptied_moved_subdirs_and_undo_recreates(
    tmp_path: Path,
) -> None:
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    moved_sub = src / "下载"
    untouched_empty = src / "原有空文件夹"
    moved_sub.mkdir(parents=True)
    untouched_empty.mkdir(parents=True)
    dst.mkdir()
    sample = moved_sub / "notes.pdf"
    sample.write_bytes(b"notes")

    db = HistoryDB(tmp_path / "clean.db")
    scan = scan_directory(src)
    plans = generate_rule_plan(scan, mode="type", target_root=dst)
    report = execute_plan(src, plans, db=db, cleanup_empty_source_dirs=True)

    assert report.success_count == 1
    assert not moved_sub.exists()
    # 绝不删除源根或本次未从中移走文件的无关空文件夹
    assert src.exists()
    assert untouched_empty.exists()

    # 一键撤销必须能自动重建原路径并无损还原文件
    undo_res = undo_batch(report.batch_id, db)
    assert undo_res["restored"] == 1
    assert sample.exists()


def test_history_delete_batch_and_clear_undone_never_touch_real_files(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    f1 = work / "a.pdf"
    f2 = work / "b.png"
    f1.write_bytes(b"a")
    f2.write_bytes(b"b")

    db = HistoryDB(tmp_path / "hist.db")
    scan1 = scan_directory(work)
    r1 = execute_plan(work, generate_rule_plan(scan1, mode="type"), db=db)
    undo_batch(r1.batch_id, db)

    scan2 = scan_directory(work)
    r2 = execute_plan(work, generate_rule_plan(scan2, mode="type"), db=db)

    assert len(db.list_batches()) == 2
    removed = db.delete_undone_batches()
    assert removed == [r1.batch_id]
    assert [b["batch_id"] for b in db.list_batches()] == [r2.batch_id]

    assert db.delete_batch(r2.batch_id) is True
    assert db.list_batches() == []
    assert db.get_batch_operations(r2.batch_id) == []
    # 删除历史记录绝不删除磁盘上的真实已归档文件
    assert (work / "文档" / "a.pdf").exists()
    assert (work / "图片" / "b.png").exists()


def test_user_settings_persists_v16_options_with_legacy_defaults(tmp_path: Path) -> None:
    cfg = tmp_path / "user_settings.json"
    s = UserSettings(
        default_organize_mode="type_sub",
        include_dotfiles=True,
        cleanup_empty_source_dirs=True,
    )
    s.save(cfg)

    loaded = UserSettings.load(cfg)
    assert loaded.default_organize_mode == "type_sub"
    assert loaded.include_dotfiles is True
    assert loaded.cleanup_empty_source_dirs is True

    # 旧版缺少新字段时安全回退默认关闭
    legacy = tmp_path / "legacy.json"
    legacy.write_text('{"appearance_mode": "Dark"}', encoding="utf-8")
    loaded_legacy = UserSettings.load(legacy)
    assert loaded_legacy.include_dotfiles is False
    assert loaded_legacy.cleanup_empty_source_dirs is False
