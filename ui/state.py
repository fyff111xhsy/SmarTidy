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


_UI_TEXT_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("当前为离线 Mock 模式，已启用图书馆文件名语义模拟", "纯离线模式：已按文件名智能匹配现有文件夹"),
    ("当前为离线 Mock 模式，已启用文件名语义模拟", "纯离线模式：已按文件名智能归类"),
    ("当前为离线 Mock 模式（图书馆暂无可用现有目录），已保留本地规则与请示状态。", "纯离线模式：目标文件夹内还没有现成的分类子文件夹，新建文件夹需你确认。"),
    ("当前为离线 Mock 模式，已使用本地规则引擎生成方案。", "纯离线模式：已按文件类型规则生成整理方案。"),
    ("图书馆暂无可用现有目录，已保留本地规则与请示状态。", "目标文件夹内还没有现成的分类子文件夹，新建文件夹需你确认。"),
    ("图书馆智能补全模式下，现有条目均已由本地规则精准匹配。", "现有文件都已准确匹配到对应文件夹，无需再调用 AI。"),
    ("智能补全模式下没有需要 AI 语义优化的模糊文件（可切换「全量语义整理」处理全部文件）。", "所有文件都已按规则分好类（如需按文件名进一步细化，可切换为「AI：全量智能整理」）。"),
    ("未检测到有效的 AI_API_KEY，已自动降级为本地规则引擎。", "尚未填写 AI 密钥，已自动改用本地规则整理（可在「规则与设置 → AI 与高级设置」中配置）。"),
    ("AI 响应被长度截断，已自动降级为本地规则引擎。", "AI 返回内容不完整，已自动改用本地规则整理。"),
    ("AI 返回空响应，已自动降级为本地规则引擎。", "AI 暂未返回有效结果，已自动改用本地规则整理。"),
    ("AI 返回结构不符合约定，已自动降级为本地规则引擎。", "AI 返回格式异常，已自动改用本地规则整理。"),
    ("AI 调用失败，已自动降级为本地规则", "AI 暂时不可用，已自动改用本地规则"),
    ("正在匹配图书馆目录", "正在匹配现有分类文件夹"),
    ("正在归纳全局目录结构", "AI 正在分析整体分类结构"),
    ("正在分批语义归位", "AI 正在逐批归类文件"),
    ("正在进行 AI 语义分类", "AI 正在智能归类文件"),
    ("已完成 AI 智能分类优化", "已完成 AI 智能整理"),
    ("零 API 消耗；其余保留本地规则", "不联网、无费用；其余按文件类型归类"),
    ("AI 语义分类建议", "AI 根据文件名判断"),
    ("（低置信度 ", "（把握度 "),
    ("低置信度 ", "把握度 "),
    ("低置信度", "建议核对"),
    ("[离线模拟] ", "智能识别："),
    ("[离线模拟]", "智能识别"),
    ("图书馆暂无合适目录，请示是否新建", "目标位置缺少对应文件夹，需确认是否新建"),
    ("图书馆暂无隔离目录，请示新建", "目标位置缺少重复文件区，需确认是否新建"),
    ("库中已存在重复（", "目标文件夹中已有相同文件（"),
    ("复用现有隔离目录", "放入已有重复文件区"),
    ("移入现有隔离目录", "放入已有重复文件区"),
    ("移入隔离区待确认", "归入重复文件区（安全保留原件）"),
    ("已记住的映射", "已记住的归档对应"),
    ("离线 Mock 模式", "纯离线模式"),
    ("全量语义整理", "全量智能整理"),
    ("本地规则引擎", "本地分类规则"),
    ("图书馆", "目标归档文件夹"),
)


def humanize_ui_text(text: str) -> str:
    """将后端内部状态/原因文案转译为面向普通用户的自然语言（仅作展示层使用）。"""
    if not text:
        return text
    result = text
    for old, new in _UI_TEXT_REPLACEMENTS:
        if old in result:
            result = result.replace(old, new)
    return result
