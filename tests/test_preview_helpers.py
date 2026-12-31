"""预览视图纯 Python 辅助函数单元测试（无 GUI 依赖）。"""

from __future__ import annotations

from pathlib import Path

from core.models import PlanItem
from ui.state import format_target_dir_label, plan_needs_new_dir


def _make_plan(
    src: Path,
    dst: Path,
    *,
    category: str = "文档资料",
    requires_new_dir: bool = False,
    user_approved: bool = True,
) -> PlanItem:
    return PlanItem(
        source_path=src,
        target_path=dst,
        category=category,
        action="move",
        source="rule",
        size_bytes=128,
        requires_new_dir=requires_new_dir,
        user_approved=user_approved,
    )


def test_plan_needs_new_dir_when_requires_new_dir_flag_is_true(tmp_path: Path) -> None:
    existing_dir = tmp_path / "existing"
    existing_dir.mkdir()
    pending_plan = _make_plan(
        tmp_path / "a.txt",
        existing_dir / "a.txt",
        requires_new_dir=True,
        user_approved=False,
    )
    approved_plan = _make_plan(
        tmp_path / "b.txt",
        existing_dir / "b.txt",
        requires_new_dir=True,
        user_approved=True,
    )
    assert plan_needs_new_dir(pending_plan) is True
    assert plan_needs_new_dir(approved_plan) is True


def test_plan_needs_new_dir_regular_mode_checks_disk_existence(tmp_path: Path) -> None:
    existing_dir = tmp_path / "01_文档资料"
    existing_dir.mkdir()
    missing_dir = tmp_path / "02_图片图像"

    plan_existing = _make_plan(tmp_path / "a.pdf", existing_dir / "a.pdf")
    plan_missing = _make_plan(tmp_path / "b.png", missing_dir / "b.png")

    assert plan_needs_new_dir(plan_existing) is False
    assert plan_needs_new_dir(plan_missing) is True


def test_plan_needs_new_dir_uses_cache(tmp_path: Path) -> None:
    target_dir = tmp_path / "docs"
    target_dir.mkdir()
    plan = _make_plan(tmp_path / "a.txt", target_dir / "a.txt")

    cache: dict[Path, bool] = {}
    assert plan_needs_new_dir(plan, cache) is False
    assert cache[target_dir] is True

    # 即使人为篡改缓存值为 False，也应优先读取缓存（避免重复 stat）
    cache[target_dir] = False
    assert plan_needs_new_dir(plan, cache) is True


def test_format_target_dir_label_variants(tmp_path: Path) -> None:
    out_root = tmp_path / "library"
    p_l1 = _make_plan(tmp_path / "a.pdf", out_root / "01_文档资料" / "a.pdf", category="文档资料")
    p_l2 = _make_plan(tmp_path / "b.py", out_root / "05_代码库" / "Python" / "b.py", category="代码")
    p_root = _make_plan(tmp_path / "c.txt", out_root / "c.txt", category="其他")
    p_outside = _make_plan(tmp_path / "d.log", tmp_path / "other_root" / "logs" / "d.log", category="日志")

    assert format_target_dir_label(p_l1, out_root) == "01_文档资料"
    assert format_target_dir_label(p_l2, out_root) == "05_代码库/Python"
    assert format_target_dir_label(p_root, out_root) == "其他"
    expected_outside = str(tmp_path / "other_root" / "logs").replace("\\", "/")
    assert format_target_dir_label(p_outside, out_root) == expected_outside
