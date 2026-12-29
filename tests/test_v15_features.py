"""v1.5.0 专项测试：自定义规则去重与合法性校验、跨画像图书馆匹配、跨库去重、目录分组、最近目录与 CSV 导出。"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from core.library import generate_library_plan, scan_library
from core.models import PlanItem
from core.reporter import export_batch_csv
from core.rules import classify_by_extension
from core.scanner import scan_directory
from core.settings import (
    UserSettings,
    upsert_custom_category,
    validate_category_name,
)
from ui.state import AppState


def test_validate_category_name_rejects_unsafe_names() -> None:
    assert validate_category_name("电子发票") == "电子发票"
    assert validate_category_name("  Project_Docs  ") == "Project_Docs"

    for bad in ("", "   ", ".", "..", "../evil", "a/b", "a\\b", "bad:name", "CON", "nul.txt", "end."):
        with pytest.raises(ValueError):
            validate_category_name(bad)


def test_upsert_custom_category_migrates_conflicting_extensions() -> None:
    categories = {"文档": [".pdf", ".docx"], "图片": [".png"]}
    migrated = upsert_custom_category(categories, "发票", [".pdf", ".ofd"])

    assert migrated == [(".pdf", "文档")]
    assert categories["文档"] == [".docx"]
    assert categories["发票"] == [".pdf", ".ofd"]
    # 验证新规则在分类器中确实优先命中（不会被旧分类抢占）
    assert classify_by_extension(".pdf", {k: tuple(v) for k, v in categories.items()}) == "发票"


def test_upsert_custom_category_drops_emptied_old_category() -> None:
    categories = {"单扩展": [".pdf"]}
    migrated = upsert_custom_category(categories, "新分类", [".pdf"])

    assert migrated == [(".pdf", "单扩展")]
    assert "单扩展" not in categories
    assert categories == {"新分类": [".pdf"]}


def test_library_cross_persona_semantic_matching_for_empty_dirs(tmp_path: Path) -> None:
    src = tmp_path / "inbox"
    lib = tmp_path / "library"
    src.mkdir()
    # 空目录（无历史文件），只能靠跨画像语义关键词匹配
    (lib / "课程文档").mkdir(parents=True)
    (lib / "设计素材").mkdir(parents=True)
    (lib / "源码项目").mkdir(parents=True)

    (src / "paper.tex").write_bytes(b"latex")
    (src / "poster.psd").write_bytes(b"psd")
    (src / "script.py").write_bytes(b"print(1)")

    scan = scan_directory(src)
    profile = scan_library(lib)

    student_plans = generate_library_plan(
        scan, profile, categories=UserSettings(active_profile="student").get_active_categories()
    )
    assert {p.source_path.name: p.category for p in student_plans}["paper.tex"] == "课程文档"

    designer_plans = generate_library_plan(
        scan, profile, categories=UserSettings(active_profile="designer").get_active_categories()
    )
    assert {p.source_path.name: p.category for p in designer_plans}["poster.psd"] == "设计素材"

    dev_plans = generate_library_plan(
        scan, profile, categories=UserSettings(active_profile="developer").get_active_categories()
    )
    assert {p.source_path.name: p.category for p in dev_plans}["script.py"] == "源码项目"


def test_library_cross_duplicate_detection_respects_approval_and_size_only_diff(tmp_path: Path) -> None:
    src = tmp_path / "inbox"
    lib = tmp_path / "library"
    src.mkdir()
    (lib / "课程资料").mkdir(parents=True)
    (lib / "课程资料" / "existing.pdf").write_bytes(b"EXACT-SAME-CONTENT")
    (lib / "课程资料" / "same_size_diff.txt").write_bytes(b"123456")

    (src / "copy_of_existing.pdf").write_bytes(b"EXACT-SAME-CONTENT")
    (src / "different_txt.txt").write_bytes(b"abcdef")

    scan = scan_directory(src)
    profile = scan_library(lib)
    plans = generate_library_plan(scan, profile, detect_library_duplicates=True)
    by_name = {p.source_path.name: p for p in plans}

    # 与图书馆已有文件完全一致 -> 标记为跨库重复隔离，且因无隔离目录默认需请示不批准
    dup_plan = by_name["copy_of_existing.pdf"]
    assert dup_plan.action == "quarantine_duplicate"
    assert dup_plan.requires_new_dir is True
    assert dup_plan.user_approved is False
    assert dup_plan.selected is False
    assert "库中已存在重复" in dup_plan.reason

    # 大小相同但内容不同 -> 绝不误判为重复
    diff_plan = by_name["different_txt.txt"]
    assert diff_plan.action == "move"
    assert diff_plan.category == "课程资料"


def test_app_state_grouped_plans_prioritizes_pending_approval(tmp_path: Path) -> None:
    state = AppState(user_settings=UserSettings(), target_dir=tmp_path)
    state.current_plans = [
        PlanItem(
            source_path=tmp_path / "src" / "a.pdf",
            target_path=tmp_path / "文档" / "a.pdf",
            size_bytes=10,
            category="文档",
            action="move",
            source="rule",
        ),
        PlanItem(
            source_path=tmp_path / "src" / "b.mp3",
            target_path=tmp_path / "音视频" / "b.mp3",
            size_bytes=20,
            category="音视频",
            action="move",
            source="rule",
            selected=False,
            requires_new_dir=True,
            user_approved=False,
        ),
        PlanItem(
            source_path=tmp_path / "src" / "c.pdf",
            target_path=tmp_path / "文档" / "2026-12" / "c.pdf",
            size_bytes=30,
            category="文档",
            action="move",
            source="rule",
        ),
    ]

    groups = state.grouped_plans(out_root=tmp_path)
    assert [g[0] for g in groups] == ["音视频", "文档", "文档/2026-12"]
    assert len(groups[0][1]) == 1


def test_user_settings_persists_recent_dirs_and_handles_legacy_json(tmp_path: Path) -> None:
    cfg = tmp_path / "user_settings.json"
    s = UserSettings(last_source_dir="D:/Downloads", last_target_dir="D:/Library")
    s.save(cfg)

    loaded = UserSettings.load(cfg)
    assert loaded.last_source_dir == "D:/Downloads"
    assert loaded.last_target_dir == "D:/Library"

    # 旧版 JSON 不含 last_source_dir / last_target_dir
    legacy = tmp_path / "legacy.json"
    legacy.write_text(json.dumps({"appearance_mode": "Light"}), encoding="utf-8")
    loaded_legacy = UserSettings.load(legacy)
    assert loaded_legacy.appearance_mode == "Light"
    assert loaded_legacy.last_source_dir == ""
    assert loaded_legacy.last_target_dir == ""


def test_export_batch_csv_outputs_utf8_sig_ascending(tmp_path: Path) -> None:
    out_csv = tmp_path / "batch.csv"
    ops = [
        {"id": 2, "source_path": "b.png", "target_path": "图片/b.png", "action": "move", "status": "success", "message": "ok"},
        {"id": 1, "source_path": "a.pdf", "target_path": "文档/a.pdf", "action": "move", "status": "undone", "message": "已撤销"},
    ]
    export_batch_csv("batch123", ops, out_csv)

    raw_bytes = out_csv.read_bytes()
    assert raw_bytes.startswith(b"\xef\xbb\xbf")  # UTF-8-SIG BOM
    with out_csv.open("r", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.reader(fh))
    assert rows[0] == ["批次ID", "原路径", "目标路径", "动作", "状态", "说明"]
    assert rows[1][1] == "a.pdf"
    assert rows[2][1] == "b.png"
