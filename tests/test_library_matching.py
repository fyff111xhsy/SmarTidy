"""图书馆本地简单匹配、映射记忆与单遍高速扫描单元测试。"""

from __future__ import annotations

import json
from pathlib import Path

from core.library import _strip_dir_prefix, generate_library_plan, scan_library
from core.models import PlanItem
from core.scanner import scan_directory
from core.settings import UserSettings
from ui.state import batch_reassign_category_to_existing_dir


def test_strip_dir_prefix_and_custom_code_dir_matching(tmp_path: Path) -> None:
    assert _strip_dir_prefix("05_代码库") == "代码库"
    assert _strip_dir_prefix("02-图片") == "图片"
    assert _strip_dir_prefix("[1] 文档") == "文档"
    assert _strip_dir_prefix("（3）资料") == "资料"

    for dir_name in ("代码库", "05_代码库", "编程开发"):
        case_dir = tmp_path / dir_name.replace(" ", "_")
        src = case_dir / "inbox"
        lib = case_dir / "library"
        src.mkdir(parents=True)
        (lib / dir_name).mkdir(parents=True)
        (src / "app.py").write_bytes(b"print('hi')")

        scan = scan_directory(src)
        profile = scan_library(lib)
        plans = generate_library_plan(scan, profile)

        assert len(plans) == 1
        assert plans[0].target_path == (lib / dir_name / "app.py").resolve()
        assert plans[0].requires_new_dir is False
        assert plans[0].user_approved is True


def test_low_confidence_unrelated_dir_is_not_guessed(tmp_path: Path) -> None:
    src = tmp_path / "inbox"
    lib = tmp_path / "library"
    src.mkdir()
    (lib / "我的杂项仓").mkdir(parents=True)
    (src / "app.db").write_bytes(b"sqlite-data")

    scan = scan_directory(src)
    profile = scan_library(lib)
    plans = generate_library_plan(scan, profile)

    # 无字面或语义关联时宁缺毋滥，不瞎猜，等待用户一键绑定或后续 AI
    assert plans[0].requires_new_dir is True
    assert plans[0].user_approved is False
    assert plans[0].selected is False


def test_library_mapping_memory_roundtrip_and_priority(tmp_path: Path) -> None:
    cfg_path = tmp_path / "user_settings.json"
    src = tmp_path / "inbox"
    lib = tmp_path / "library"
    src.mkdir()
    (lib / "我的杂项仓").mkdir(parents=True)
    (src / "app.db").write_bytes(b"sqlite-data")

    settings = UserSettings()
    settings.set_library_mapping(lib, "数据与配置", "我的杂项仓")
    settings.save(cfg_path)

    loaded = UserSettings.load(cfg_path)
    mapping = loaded.get_library_mapping(lib)
    assert mapping == {"数据与配置": "我的杂项仓"}

    scan = scan_directory(src)
    profile = scan_library(lib)
    plans = generate_library_plan(scan, profile, category_mappings=mapping)
    assert plans[0].target_path == (lib / "我的杂项仓" / "app.db").resolve()
    assert plans[0].requires_new_dir is False
    assert "已记住的映射" in plans[0].reason

    # 旧版 JSON 缺少 library_mappings 字段时平滑回退为空 dict
    legacy_path = tmp_path / "legacy.json"
    legacy_path.write_text(json.dumps({"appearance_mode": "Dark"}), encoding="utf-8")
    assert UserSettings.load(legacy_path).library_mappings == {}


def test_batch_reassign_category_to_existing_dir(tmp_path: Path) -> None:
    lib = tmp_path / "lib"
    plans = [
        PlanItem(
            source_path=tmp_path / "a.py",
            target_path=lib / "代码" / "a.py",
            size_bytes=10,
            category="代码",
            action="move",
            source="rule",
            selected=False,
            requires_new_dir=True,
            user_approved=False,
        ),
        PlanItem(
            source_path=tmp_path / "b.js",
            target_path=lib / "代码" / "b.js",
            size_bytes=20,
            category="代码",
            action="move",
            source="rule",
            selected=False,
            requires_new_dir=True,
            user_approved=False,
        ),
        PlanItem(
            source_path=tmp_path / "c.mp3",
            target_path=lib / "音频" / "c.mp3",
            size_bytes=30,
            category="音频",
            action="move",
            source="rule",
            selected=False,
            requires_new_dir=True,
            user_approved=False,
        ),
    ]

    count = batch_reassign_category_to_existing_dir(plans, lib, "代码", "代码库")
    assert count == 2
    assert plans[0].target_path == lib / "代码库" / "a.py"
    assert plans[1].target_path == lib / "代码库" / "b.js"
    assert plans[0].requires_new_dir is False and plans[0].user_approved is True and plans[0].selected is True
    assert plans[0].source == "manual"
    # 其他未绑定分类不受影响
    assert plans[2].requires_new_dir is True and plans[2].selected is False


def test_single_pass_scan_library_no_double_counting(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    (lib / "01_文档" / "PDF").mkdir(parents=True)
    (lib / "10_重复文件").mkdir(parents=True)

    f_top = lib / "01_文档" / "readme.txt"
    f_sub = lib / "01_文档" / "PDF" / "guide.pdf"
    f_dup = lib / "10_重复文件" / "old.pdf"
    f_top.write_bytes(b"12345")
    f_sub.write_bytes(b"1234567890")
    f_dup.write_bytes(b"1234567890")

    profile = scan_library(lib)
    assert profile.duplicate_dir == (lib / "10_重复文件").resolve()
    assert len(profile.categories) == 1

    doc_cat = profile.categories[0]
    assert doc_cat.name == "01_文档"
    assert doc_cat.total_files == 2
    assert doc_cat.extension_counts == {".txt": 1, ".pdf": 1}
    assert len(doc_cat.subcategories) == 1
    assert doc_cat.subcategories[0].name == "PDF"
    assert doc_cat.subcategories[0].total_files == 1
    assert doc_cat.subcategories[0].extension_counts == {".pdf": 1}

    # files_by_size 不应重复收录二级文件，且不应收录 duplicate_dir 内文件
    assert profile.files_by_size == {
        5: [f_top.resolve()],
        10: [f_sub.resolve()],
    }
