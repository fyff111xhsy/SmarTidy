"""设置板块便利性优化单元测试：忽略目录、重复保留策略、同名冲突策略、映射管理与配置导入导出。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from core.db import HistoryDB
from core.executor import execute_plan
from core.rules import generate_rule_plan
from core.scanner import scan_directory
from core.settings import UserSettings, parse_excluded_dirs


def test_parse_excluded_dirs_and_scan_skips_custom_dirs(tmp_path: Path) -> None:
    assert parse_excluded_dirs("重要备份, 个人隐私；D:\\a\\归档项目  重要备份") == [
        "重要备份",
        "个人隐私",
        "归档项目",
    ]

    keep_dir = tmp_path / "常规"
    skip_dir = tmp_path / "重要备份"
    keep_dir.mkdir()
    skip_dir.mkdir()
    (keep_dir / "a.txt").write_text("ok", encoding="utf-8")
    (skip_dir / "secret.txt").write_text("ignore", encoding="utf-8")

    settings = UserSettings(custom_excluded_dirs=["重要备份"])
    scan = scan_directory(tmp_path, excluded_dirs=settings.effective_excluded_dirs())
    assert [f.name for f in scan.files] == ["a.txt"]


def test_duplicate_keep_policies_oldest_newest_and_shortest_name(tmp_path: Path) -> None:
    f_old_long = tmp_path / "very_long_older_copy.pdf"
    f_new_short = tmp_path / "a.pdf"
    f_old_long.write_bytes(b"EXACT-DUP-DATA")
    f_new_short.write_bytes(b"EXACT-DUP-DATA")
    os.utime(f_old_long, (1_700_000_000, 1_700_000_000))
    os.utime(f_new_short, (1_800_000_000, 1_800_000_000))

    res_old = scan_directory(tmp_path, duplicate_keep_policy="oldest")
    kept_old = [f.name for f in res_old.files if not f.is_duplicate_extra]
    assert kept_old == ["very_long_older_copy.pdf"]

    res_new = scan_directory(tmp_path, duplicate_keep_policy="newest")
    kept_new = [f.name for f in res_new.files if not f.is_duplicate_extra]
    assert kept_new == ["a.pdf"]

    # 强制把短名设为更早、长名设为更晚，验证 shortest_name 独立生效
    os.utime(f_old_long, (1_800_000_000, 1_800_000_000))
    os.utime(f_new_short, (1_700_000_000, 1_700_000_000))
    res_short = scan_directory(tmp_path, duplicate_keep_policy="shortest_name")
    kept_short = [f.name for f in res_short.files if not f.is_duplicate_extra]
    assert kept_short == ["a.pdf"]


def test_conflict_policy_skip_preserves_both_files_untouched(tmp_path: Path) -> None:
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    (dst / "文档").mkdir(parents=True)
    incoming = src / "report.pdf"
    existing = dst / "文档" / "report.pdf"
    incoming.write_bytes(b"new-version")
    existing.write_bytes(b"existing-version")

    db = HistoryDB(tmp_path / "skip.db")
    scan = scan_directory(src)
    plans = generate_rule_plan(scan, mode="type", target_root=dst)
    report = execute_plan(src, plans, db=db, conflict_policy="skip")

    assert report.success_count == 0
    assert report.skipped_count == 1
    assert "跳过保护" in report.records[0].message
    assert incoming.read_bytes() == b"new-version"
    assert existing.read_bytes() == b"existing-version"
    assert not (dst / "文档" / "report (1).pdf").exists()


def test_library_mapping_remove_and_clear(tmp_path: Path) -> None:
    lib1 = tmp_path / "lib1"
    lib2 = tmp_path / "lib2"
    settings = UserSettings()
    settings.set_library_mapping(lib1, "代码", "代码库")
    settings.set_library_mapping(lib1, "数据与配置", "数据仓")
    settings.set_library_mapping(lib2, "图片", "图库")

    key1 = UserSettings._library_key(lib1)
    assert settings.remove_library_mapping(key1, "代码") is True
    assert settings.remove_library_mapping(key1, "不存在") is False
    assert settings.get_library_mapping(lib1) == {"数据与配置": "数据仓"}

    assert settings.remove_library_mapping(key1, "数据与配置") is True
    assert key1 not in settings.library_mappings

    assert settings.clear_library_mappings() == 1
    assert settings.library_mappings == {}


def test_settings_import_export_and_legacy_defaults(tmp_path: Path) -> None:
    export_path = tmp_path / "backup.json"
    orig = UserSettings(
        appearance_mode="Dark",
        default_organize_mode="type_sub",
        duplicate_keep_policy="newest",
        conflict_policy="skip",
        default_preview_view="grouped",
        default_library_mode=True,
        custom_excluded_dirs=["重要备份", "个人隐私"],
    )
    orig.save(export_path)

    imported = UserSettings.import_from_file(export_path)
    assert imported.appearance_mode == "Dark"
    assert imported.default_organize_mode == "type_sub"
    assert imported.duplicate_keep_policy == "newest"
    assert imported.conflict_policy == "skip"
    assert imported.default_preview_view == "grouped"
    assert imported.default_library_mode is True
    assert imported.custom_excluded_dirs == ["重要备份", "个人隐私"]

    # 损坏 JSON 与非对象 JSON 应抛出 ValueError
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{broken", encoding="utf-8")
    with pytest.raises(ValueError, match="有效的 JSON"):
        UserSettings.import_from_file(bad_json)

    list_json = tmp_path / "list.json"
    list_json.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON 对象"):
        UserSettings.import_from_file(list_json)

    # 旧版缺字段 JSON 保持向后兼容默认行为
    legacy = tmp_path / "legacy.json"
    legacy.write_text('{"appearance_mode": "Light"}', encoding="utf-8")
    loaded = UserSettings.load(legacy)
    assert loaded.duplicate_keep_policy == "oldest"
    assert loaded.conflict_policy == "rename"
    assert loaded.default_preview_view == "list"
    assert loaded.default_library_mode is False
    assert loaded.custom_excluded_dirs == []
