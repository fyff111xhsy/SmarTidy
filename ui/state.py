"""UI 会话状态模型（纯 Python，不依赖任何 GUI 框架或数据库驱动）。

文件作用：
- 集中管理扫描结果、目标目录、图书馆目录画像、预览筛选与分页状态。
- 方便视图组件与主窗口共享状态，同时支持在无界面环境下进行单元测试。
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from core.models import ExecutionReport, LibraryProfile, PlanItem, ScanResult
from core.settings import UserSettings
from ui.theme import PREVIEW_PAGE_SIZE


@dataclass(slots=True)
class AppState:
    """桌面端全局会话状态快照。"""

    user_settings: UserSettings
    selected_dir: Path | None = None
    target_dir: Path | None = None
    last_scan: ScanResult | None = None
    library_profile: LibraryProfile | None = None
    current_plans: list[PlanItem] = field(default_factory=list)
    last_report: ExecutionReport | None = None
    preview_filter: str = "all"
    preview_limit: int = PREVIEW_PAGE_SIZE
    preview_view_mode: Literal["list", "grouped"] = "list"
    collapsed_groups: set[str] = field(default_factory=set)
    last_notice: str = ""
    active_page: str = "scan"

    def filtered_plans(self, keyword: str = "") -> list[PlanItem]:
        """按当前状态筛选标签与搜索关键词过滤整理方案。"""
        kw = keyword.strip().lower()
        items: list[PlanItem] = []
        for p in self.current_plans:
            if self.preview_filter == "move" and (p.action != "move" or p.requires_new_dir):
                continue
            if self.preview_filter == "approval" and not p.requires_new_dir:
                continue
            if self.preview_filter == "dup" and p.action != "quarantine_duplicate":
                continue
            if kw:
                haystack = f"{p.source_path.name} {p.category} {p.reason}".lower()
                if kw not in haystack:
                    continue
            items.append(p)
        return items

    def filter_counts(self) -> dict[str, int]:
        """统计各筛选标签对应的条目数量。"""
        return {
            "all": len(self.current_plans),
            "move": sum(1 for p in self.current_plans if p.action == "move" and not p.requires_new_dir),
            "approval": sum(1 for p in self.current_plans if p.requires_new_dir),
            "dup": sum(1 for p in self.current_plans if p.action == "quarantine_duplicate"),
        }

    def pending_new_dir_names(self) -> list[str]:
        """返回当前待请示新建但尚未获批准的目录名称列表。"""
        return sorted({p.category for p in self.current_plans if p.requires_new_dir and not p.user_approved})

    def allowed_library_dir_names(self) -> list[str]:
        """返回图书馆现有目录名列表，供 AI 白名单或下拉改派使用。"""
        if self.library_profile is None:
            return []
        return [cat.name for cat in self.library_profile.categories]

    def grouped_plans(
        self,
        keyword: str = "",
        out_root: Path | None = None,
    ) -> list[tuple[str, list[PlanItem]]]:
        """按目标相对父目录分组，含待请示项的分组排在前面，其余按名称排序。"""
        base = out_root or self.target_dir or (self.last_scan.root_dir if self.last_scan else None)
        groups: dict[str, list[PlanItem]] = defaultdict(list)

        for plan in self.filtered_plans(keyword):
            parent = plan.target_path.parent
            if base is not None:
                try:
                    rel_parent = parent.relative_to(base)
                    key = str(rel_parent) if str(rel_parent) != "." else plan.category
                except ValueError:
                    key = plan.category
            else:
                key = plan.category
            # 统一使用正斜杠展示
            key = key.replace("\\", "/")
            groups[key].append(plan)

        def sort_key(entry: tuple[str, list[PlanItem]]) -> tuple[int, str]:
            name, items = entry
            has_pending = any(p.requires_new_dir and not p.user_approved for p in items)
            return (0 if has_pending else 1, name.lower())

        return sorted(groups.items(), key=sort_key)


def reassign_plan_to_existing_dir(
    plan: PlanItem,
    library_root: Path,
    existing_dir_name: str,
) -> None:
    """将图书馆模式下“需请示新建目录”的条目改派到用户指定的现有目录。"""
    clean_name = existing_dir_name.strip()
    if not clean_name:
        return
    plan.category = clean_name
    plan.target_path = library_root / clean_name / plan.source_path.name
    plan.requires_new_dir = False
    plan.user_approved = True
    plan.selected = True
    plan.source = "manual"
    plan.reason = f"手动改派到现有目录「{clean_name}」"


def batch_reassign_category_to_existing_dir(
    plans: list[PlanItem],
    library_root: Path,
    pending_category: str,
    existing_dir_name: str,
) -> int:
    """按缺失分类批量将所有待请示项绑定到图书馆现有目录，返回改派条目数。"""
    clean_pending = pending_category.strip()
    clean_target = existing_dir_name.strip()
    if not clean_pending or not clean_target:
        return 0
    count = 0
    for plan in plans:
        if plan.requires_new_dir and plan.category == clean_pending:
            reassign_plan_to_existing_dir(plan, library_root, clean_target)
            plan.reason = f"按映射「{clean_pending} → {clean_target}」归档"
            count += 1
    return count


def plan_needs_new_dir(
    plan: PlanItem,
    dir_exists_cache: dict[Path, bool] | None = None,
) -> bool:
    """判断预览条目是否需要新建目标父目录（纯只读判断，不影响执行器审批语义）。"""
    if plan.requires_new_dir:
        return True
    parent = plan.target_path.parent
    if dir_exists_cache is not None:
        cached = dir_exists_cache.get(parent)
        if cached is not None:
            return not cached
        exists = parent.exists()
        dir_exists_cache[parent] = exists
        return not exists
    return not parent.exists()


def format_target_dir_label(plan: PlanItem, out_root: Path) -> str:
    """格式化目标父目录的简洁相对路径标签（统一使用正斜杠）。"""
    parent = plan.target_path.parent
    try:
        rel_parent = parent.relative_to(out_root)
        text = str(rel_parent).replace("\\", "/")
    except ValueError:
        return str(parent).replace("\\", "/")
    if not text or text == ".":
        return plan.category or out_root.name
    return text
