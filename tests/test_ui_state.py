"""Milestone 3A 单元测试：验证 AppState 无界面状态管理与筛选逻辑。"""

from __future__ import annotations

from pathlib import Path

from core.models import LibraryCategoryProfile, LibraryProfile, PlanItem
from core.settings import UserSettings
from ui.state import AppState, reassign_plan_to_existing_dir


def test_app_state_filtering_counts_and_library_dirs(tmp_path: Path) -> None:
    profile = LibraryProfile(
        root_dir=tmp_path,
        categories=[
            LibraryCategoryProfile(name="课程资料", path=tmp_path / "课程资料"),
            LibraryCategoryProfile(name="生活照片", path=tmp_path / "生活照片"),
        ],
    )
    state = AppState(user_settings=UserSettings(), library_profile=profile)
    state.current_plans = [
        PlanItem(
            source_path=tmp_path / "a.pdf",
            target_path=tmp_path / "课程资料" / "a.pdf",
            size_bytes=10,
            category="课程资料",
            action="move",
            source="rule",
        ),
        PlanItem(
            source_path=tmp_path / "b.mp3",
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
            source_path=tmp_path / "c.png",
            target_path=tmp_path / "_重复文件待处理" / "c.png",
            size_bytes=30,
            category="_重复文件待处理",
            action="quarantine_duplicate",
            source="rule",
        ),
    ]

    assert state.allowed_library_dir_names() == ["课程资料", "生活照片"]
    assert state.pending_new_dir_names() == ["音视频"]
    assert state.filter_counts() == {"all": 3, "move": 1, "approval": 1, "dup": 1}

    state.preview_filter = "approval"
    assert [p.source_path.name for p in state.filtered_plans()] == ["b.mp3"]
    state.preview_filter = "all"
    assert [p.source_path.name for p in state.filtered_plans("课程")] == ["a.pdf"]

    # 测试图书馆模式下的“改派到现有目录”逻辑
    pending_item = state.current_plans[1]
    reassign_plan_to_existing_dir(pending_item, tmp_path, "课程资料")
    assert pending_item.category == "课程资料"
    assert pending_item.target_path == tmp_path / "课程资料" / "b.mp3"
    assert pending_item.requires_new_dir is False
    assert pending_item.user_approved is True
    assert pending_item.selected is True
    assert pending_item.source == "manual"
    assert state.pending_new_dir_names() == []
