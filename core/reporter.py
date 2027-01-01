"""整理报告导出模块。

文件作用：
- 将 `ExecutionReport` 导出为便于归档与验收的 CSV（UTF-8-SIG，Excel 打开不乱码）或 Markdown 报告。
- 在每次整理执行结束后由 UI 层自动调用生成批次报告到 `data/` 目录。
"""

from __future__ import annotations

import csv
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from core.models import ExecutionReport, PlanItem

_PREVIEW_SOURCE_LABELS: dict[str, str] = {
    "rule": "本地规则",
    "ai": "AI 建议",
    "mock_ai": "离线模拟",
    "manual": "手动改派",
    "mock_fallback": "降级回退",
}


def _rel_path_str(path: Path, root: Path) -> str:
    """安全计算相对于根目录的路径并统一为 `/`；跨盘符时回退完整路径。"""
    try:
        text = str(path.relative_to(root)).replace("\\", "/")
    except ValueError:
        text = str(path).replace("\\", "/")
    return text or "."


def _format_size_human(num_bytes: int) -> str:
    """将字节数格式化为易读单位字符串（零 UI 依赖）。"""
    value = float(max(0, num_bytes))
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{num_bytes} B"


def _escape_md_cell(text: str) -> str:
    """转义 Markdown 表格单元格中的管道符与换行符。"""
    return text.replace("\r", " ").replace("\n", " ").replace("|", "\\|").strip()


def _preview_source_label(source: str) -> str:
    return _PREVIEW_SOURCE_LABELS.get(source, source)


def _plan_will_create_dir(plan: PlanItem, dir_exists_cache: dict[Path, bool]) -> bool:
    if plan.requires_new_dir:
        return True
    parent = plan.target_path.parent
    cached = dir_exists_cache.get(parent)
    if cached is not None:
        return not cached
    exists = parent.exists()
    dir_exists_cache[parent] = exists
    return not exists


def _preview_status_label(plan: PlanItem, will_create: bool) -> str:
    if plan.requires_new_dir and not plan.user_approved:
        return "需请示新建"
    if plan.requires_new_dir and plan.user_approved:
        return "已批准新建"
    if plan.action == "quarantine_duplicate":
        return "重复隔离"
    if plan.ai_low_confidence:
        return "AI 存疑"
    if will_create:
        return "将新建目录"
    return "已有目录"


def export_csv_report(report: ExecutionReport, output_path: Path) -> Path:
    """将执行结果导出为 UTF-8-SIG 编码的 CSV（Excel 双击不乱码）。"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        writer.writerow(["原路径", "目标路径", "动作", "状态", "说明"])
        for rec in report.records:
            writer.writerow([rec.source_path, rec.target_path, rec.action, rec.status, rec.message])
    return output_path


def export_batch_csv(batch_id: str, operations: list[dict], output_path: Path) -> Path:
    """将历史批次操作记录（来自数据库）按正序导出为 UTF-8-SIG CSV。"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(operations, key=lambda op: op.get("id", 0))
    with output_path.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        writer.writerow(["批次ID", "原路径", "目标路径", "动作", "状态", "说明"])
        for op in ordered:
            writer.writerow(
                [
                    batch_id,
                    op.get("source_path", ""),
                    op.get("target_path", ""),
                    op.get("action", ""),
                    op.get("status", ""),
                    op.get("message", ""),
                ]
            )
    return output_path


def export_markdown_report(report: ExecutionReport, output_path: Path) -> Path:
    """将执行结果导出为简洁的 Markdown 报告。"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f"# SmarTidy 整理报告（批次 `{report.batch_id}`）",
        "",
        f"- **目标目录**：`{report.root_dir}`",
        f"- **计划执行**：{report.total_selected} 项",
        f"- **成功**：{report.success_count} 项 | **跳过**：{report.skipped_count} 项 | **失败**：{report.failed_count} 项",
        "",
        "## 明细记录",
        "",
        "| 状态 | 动作 | 原路径 | 目标路径 | 说明 |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ]
    for rec in report.records:
        lines.append(
            f"| {rec.status} | {rec.action} | `{rec.source_path}` | `{rec.target_path}` | {rec.message} |"
        )
    output_path.write_text("\n".join(lines), encoding="utf-8")
    return output_path


def export_preview_plan_markdown(
    plans: list[PlanItem],
    output_path: Path,
    *,
    source_root: Path,
    target_root: Path,
    notice: str = "",
) -> Path:
    """将执行前的完整预览方案导出为 Markdown 报告（零磁盘移动副作用）。"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    exported_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    dir_exists_cache: dict[Path, bool] = {}

    selected_count = sum(1 for p in plans if p.selected)
    new_dir_count = sum(1 for p in plans if _plan_will_create_dir(p, dir_exists_cache))
    dup_count = sum(1 for p in plans if p.action == "quarantine_duplicate")
    low_conf_count = sum(1 for p in plans if p.ai_low_confidence)
    source_counts = Counter(_preview_source_label(p.source) for p in plans)
    source_summary = (
        "、".join(f"{label} {cnt} 项" for label, cnt in source_counts.most_common())
        if source_counts
        else "无"
    )

    group_items: dict[str, list[PlanItem]] = defaultdict(list)
    for plan in plans:
        rel_dir = _rel_path_str(plan.target_path.parent, target_root)
        group_items[rel_dir].append(plan)

    lines = [
        "# SmarTidy 预览整理方案",
        "",
        f"- **导出时间**：{exported_at}",
        f"- **源目录**：`{source_root}`",
        f"- **目标存放位置**：`{target_root}`",
    ]
    if notice.strip():
        lines.append(f"- **生成说明**：{notice.strip()}")
    lines.extend(
        [
            "",
            "## 汇总统计",
            "",
            f"- **总条目**：{len(plans)} 项 | **已勾选**：{selected_count} 项",
            f"- **来源分布**：{source_summary}",
            f"- **需新建目录**：{new_dir_count} 项 | **重复隔离**：{dup_count} 项 | **低置信度提醒**：{low_conf_count} 项",
            "",
            "## 目标目录聚合概览",
            "",
            "| 目标目录 | 目录状态 | 文件数 | 总大小 |",
            "| :--- | :--- | ---: | ---: |",
        ]
    )

    if not group_items:
        lines.append("| （无） | — | 0 | 0 B |")
    else:
        for rel_dir in sorted(group_items.keys()):
            items = group_items[rel_dir]
            total_size = sum(p.size_bytes for p in items)
            has_pending = any(p.requires_new_dir and not p.user_approved for p in items)
            needs_new = any(_plan_will_create_dir(p, dir_exists_cache) for p in items)
            all_dup = all(p.action == "quarantine_duplicate" for p in items)
            if has_pending:
                dir_state = "需请示新建"
            elif needs_new:
                dir_state = "将新建目录"
            elif all_dup:
                dir_state = "已有隔离目录"
            else:
                dir_state = "已有目录"
            lines.append(
                f"| `{_escape_md_cell(rel_dir)}` | {dir_state} | {len(items)} | {_format_size_human(total_size)} |"
            )

    lines.extend(
        [
            "",
            "## 完整文件映射明细",
            "",
            "| 序号 | 勾选 | 文件名 | 大小 | 来源 | 置信度 | 原相对路径 | 目标相对目录 | 状态 | 依据 |",
            "| ---: | :---: | :--- | ---: | :--- | ---: | :--- | :--- | :--- | :--- |",
        ]
    )

    if not plans:
        lines.append("| — | — | （当前无待整理项） | — | — | — | — | — | — | — |")
    else:
        for idx, plan in enumerate(plans, start=1):
            will_create = _plan_will_create_dir(plan, dir_exists_cache)
            checked = "✓" if plan.selected else "✗"
            conf_text = f"{plan.confidence:.0%}" if plan.confidence is not None else "—"
            rel_src = _rel_path_str(plan.source_path, source_root)
            rel_dst_dir = _rel_path_str(plan.target_path.parent, target_root)
            status_text = _preview_status_label(plan, will_create)
            lines.append(
                f"| {idx} | {checked} | `{_escape_md_cell(plan.source_path.name)}` "
                f"| {_format_size_human(plan.size_bytes)} "
                f"| {_preview_source_label(plan.source)} "
                f"| {conf_text} "
                f"| `{_escape_md_cell(rel_src)}` "
                f"| `{_escape_md_cell(rel_dst_dir)}` "
                f"| {status_text} "
                f"| {_escape_md_cell(plan.reason)} |"
            )

    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output_path


def export_preview_plan_csv(
    plans: list[PlanItem],
    output_path: Path,
    *,
    source_root: Path,
    target_root: Path,
) -> Path:
    """将执行前的完整预览方案导出为 UTF-8-SIG CSV（Excel 双击不乱码）。"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    dir_exists_cache: dict[Path, bool] = {}

    with output_path.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "序号",
                "已勾选",
                "文件名",
                "大小(字节)",
                "来源",
                "置信度",
                "低置信度提醒",
                "动作",
                "目标状态",
                "需请示新建",
                "已批准",
                "原相对路径",
                "目标相对目录",
                "目标完整路径",
                "分类依据",
            ]
        )
        for idx, plan in enumerate(plans, start=1):
            will_create = _plan_will_create_dir(plan, dir_exists_cache)
            conf_text = f"{plan.confidence:.2f}" if plan.confidence is not None else ""
            writer.writerow(
                [
                    idx,
                    "是" if plan.selected else "否",
                    plan.source_path.name,
                    plan.size_bytes,
                    _preview_source_label(plan.source),
                    conf_text,
                    "是" if plan.ai_low_confidence else "否",
                    plan.action,
                    _preview_status_label(plan, will_create),
                    "是" if plan.requires_new_dir else "否",
                    "是" if plan.user_approved else "否",
                    _rel_path_str(plan.source_path, source_root),
                    _rel_path_str(plan.target_path.parent, target_root),
                    str(plan.target_path),
                    plan.reason,
                ]
            )
    return output_path
