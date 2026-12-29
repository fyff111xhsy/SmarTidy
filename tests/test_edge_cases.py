"""Milestone 2 边界测试：空目录、0字节占位、兄弟前缀目录、部分失败隔离、hybrid 撤销与旧版配置兼容。"""

from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

import pytest

from core.db import HistoryDB
from core.executor import execute_plan, undo_batch
from core.rules import generate_rule_plan, validate_target_directory
from core.scanner import scan_directory
from core.settings import UserSettings


def test_scan_empty_dir_and_missing_dir(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    res = scan_directory(empty)
    assert res.total_files == 0
    assert res.total_size_bytes == 0
    assert res.duplicate_groups == {}

    with pytest.raises(FileNotFoundError):
        scan_directory(tmp_path / "does_not_exist")


def test_zero_byte_files_are_not_flagged_as_duplicates(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_bytes(b"")
    (tmp_path / "b.py").write_bytes(b"")
    (tmp_path / "c.txt").write_bytes(b"")

    res = scan_directory(tmp_path)
    assert res.total_files == 3
    assert res.duplicate_groups == {}
    assert all(not item.is_duplicate_extra for item in res.files)


def test_validate_target_directory_allows_sibling_prefix(tmp_path: Path) -> None:
    src = tmp_path / "docs"
    sibling = tmp_path / "docs_archive"
    nested = src / "sub"
    src.mkdir()
    sibling.mkdir()
    nested.mkdir()

    assert validate_target_directory(src, sibling) == sibling.resolve()
    assert validate_target_directory(src, src) == src.resolve()
    with pytest.raises(ValueError, match="不能位于源目录内部"):
        validate_target_directory(src, nested)


def test_undo_protects_newly_created_source_file_and_keeps_parent_dirs(tmp_path: Path) -> None:
    src = tmp_path / "inbox"
    dst = tmp_path / "archive"
    src.mkdir()
    dst.mkdir()
    orig = src / "report.pdf"
    orig.write_bytes(b"original-pdf")

    db = HistoryDB(tmp_path / "undo_conflict.db")
    scan = scan_directory(src)
    plans = generate_rule_plan(scan, mode="type", target_root=dst)
    report = execute_plan(src, plans, db=db)
    assert report.success_count == 1
    moved = dst / "文档" / "report.pdf"
    assert moved.exists()

    # 用户在原位新建了同名文件
    orig.write_bytes(b"brand-new-content")
    undo_res = undo_batch(report.batch_id, db)

    assert undo_res["conflicts"] == 1
    assert undo_res["restored"] == 0
    # 绝不覆盖用户新文件，原已移动文件也安全保留在原地
    assert orig.read_bytes() == b"brand-new-content"
    assert moved.exists()
    assert dst.exists()


def test_partial_permission_error_isolates_failed_item_and_undo_only_restores_succeeded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "work"
    src.mkdir()
    f1 = src / "a.pdf"
    f2 = src / "locked.docx"
    f3 = src / "c.png"
    f1.write_bytes(b"1")
    f2.write_bytes(b"2")
    f3.write_bytes(b"3")

    real_move = shutil.move

    def flaky_move(src_path: str, dst_path: str, *args, **kwargs):
        if Path(src_path).name == "locked.docx":
            raise PermissionError("file is locked by another process")
        return real_move(src_path, dst_path, *args, **kwargs)

    monkeypatch.setattr("core.executor.shutil.move", flaky_move)

    db = HistoryDB(tmp_path / "partial.db")
    scan = scan_directory(src)
    plans = generate_rule_plan(scan, mode="type")
    report = execute_plan(src, plans, db=db)

    assert report.success_count == 2
    assert report.failed_count == 1
    assert f2.exists()
    assert (src / "文档" / "a.pdf").exists()
    assert (src / "图片" / "c.png").exists()

    # 恢复真实 move 执行撤销：仅还原成功的 2 项
    monkeypatch.setattr("core.executor.shutil.move", real_move)
    undo_res = undo_batch(report.batch_id, db)
    assert undo_res["restored"] == 2
    assert undo_res["missing"] == 0
    assert f1.exists() and f2.exists() and f3.exists()


def test_hybrid_mode_with_external_target_and_duplicates_roundtrip(tmp_path: Path) -> None:
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    doc = src / "paper.pdf"
    dup1 = src / "img_1.png"
    dup2 = src / "img_2.png"
    doc.write_bytes(b"pdf-data")
    dup1.write_bytes(b"same-img-bytes")
    dup2.write_bytes(b"same-img-bytes")

    db = HistoryDB(tmp_path / "hybrid.db")
    scan = scan_directory(src)
    plans = generate_rule_plan(scan, mode="hybrid", target_root=dst)
    report = execute_plan(src, plans, db=db)

    month_dir = datetime.fromtimestamp(doc.stat().st_mtime if doc.exists() else (dst / "文档").stat().st_mtime).strftime("%Y-%m")
    assert report.success_count == 3
    assert (dst / "文档" / month_dir / "paper.pdf").exists()
    assert (dst / "_重复文件待处理").exists()

    undo_res = undo_batch(report.batch_id, db)
    assert undo_res["restored"] == 3
    assert doc.exists() and dup1.exists() and dup2.exists()
    # 空分类目录（包括 hybrid 的月份与分类两层）被清理，但用户外部目标根目录 dst 完好保留
    assert not (dst / "文档").exists()
    assert not (dst / "_重复文件待处理").exists()
    assert dst.exists()


def test_legacy_partial_settings_json_backwards_compatible(tmp_path: Path) -> None:
    cfg_file = tmp_path / "user_settings.json"
    cfg_file.write_text(
        json.dumps({"appearance_mode": "Dark", "active_profile": "developer"}, ensure_ascii=False),
        encoding="utf-8",
    )

    loaded = UserSettings.load(cfg_file)
    assert loaded.appearance_mode == "Dark"
    assert loaded.active_profile == "developer"
    # 缺失的新字段应自动补齐默认值
    assert loaded.default_organize_mode == "type"
    assert loaded.include_subdirs is True
    assert loaded.detect_duplicates is True
    assert loaded.auto_export_format == "markdown"
