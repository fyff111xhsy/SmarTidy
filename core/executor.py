"""安全文件执行器与一键撤销（Undo）引擎。

文件作用：
- `resolve_conflict_path()`：目标目录若已存在同名文件，自动追加 ` (1)`、` (2)` 后缀，绝不覆盖。
- `execute_plan()`：逐条执行用户勾选的整理方案，硬拦截“需新建目录但未获批准”的项，捕获权限/占用异常并记录日志。
- `undo_batch()`：按数据库记录逆序把文件还原回原路径，若原位已有新文件则跳过保护，并尝试清理产生的空目录。
"""

from __future__ import annotations

import re
import shutil
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from core.config import DEFAULT_EXCLUDED_DIRS
from core.db import HistoryDB
from core.models import ExecutionReport, OperationRecord, PlanItem
from core.rules import ALL_SUBCATEGORY_NAMES

ConflictPolicy = Literal["rename", "skip"]

_MONTH_FOLDER_RE = re.compile(r"^\d{4}-\d{2}$")


def _cleanup_empty_dirs_under_root(
    seed_dirs: set[Path],
    root_dir: Path,
    excluded_dirs: frozenset[str] = DEFAULT_EXCLUDED_DIRS,
) -> int:
    """安全清理因本次移走文件而变空的源子目录（绝不删除源根、排除目录或无关空目录）。"""
    resolved_root = root_dir.resolve()
    candidates: set[Path] = set()

    for seed in seed_dirs:
        current = seed.resolve()
        while current != resolved_root and current != current.parent:
            try:
                rel = current.relative_to(resolved_root)
            except ValueError:
                break
            if any(part.startswith(".") or part in excluded_dirs for part in rel.parts):
                break
            candidates.add(current)
            current = current.parent

    removed = 0
    for folder in sorted(candidates, key=lambda p: len(p.parts), reverse=True):
        try:
            if folder.exists() and folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
                removed += 1
        except OSError:
            continue
    return removed


def resolve_conflict_path(target_path: Path) -> Path:
    """若目标路径已存在，自动追加 ` (1)`、` (2)` 后缀，绝不覆盖已有文件。"""
    if not target_path.exists():
        return target_path
    stem = target_path.stem
    suffix = target_path.suffix
    parent = target_path.parent
    counter = 1
    while True:
        candidate = parent / f"{stem} ({counter}){suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def execute_plan(
    root_dir: Path,
    plans: list[PlanItem],
    db: HistoryDB | None = None,
    on_progress: Callable[[int, int, str], None] | None = None,
    *,
    cleanup_empty_source_dirs: bool = False,
    conflict_policy: ConflictPolicy = "rename",
) -> ExecutionReport:
    """安全执行用户勾选的整理方案，并将结果写入日志数据库。"""
    selected = [p for p in plans if p.selected and p.action != "skip"]
    batch_id = uuid.uuid4().hex[:12]
    records: list[OperationRecord] = []
    moved_source_dirs: set[Path] = set()
    success_count = 0
    skipped_count = 0
    failed_count = 0

    total = len(selected)
    for idx, plan in enumerate(selected, start=1):
        if on_progress:
            on_progress(idx, total, f"正在处理：{plan.source_path.name}")

        if plan.requires_new_dir and not plan.user_approved:
            skipped_count += 1
            records.append(
                OperationRecord(
                    source_path=str(plan.source_path),
                    target_path=str(plan.target_path),
                    action=plan.action,
                    status="skipped",
                    message="需新建目录，但用户尚未批准，已安全跳过",
                )
            )
            continue

        if not plan.source_path.exists():
            skipped_count += 1
            records.append(
                OperationRecord(
                    source_path=str(plan.source_path),
                    target_path=str(plan.target_path),
                    action=plan.action,
                    status="skipped",
                    message="源文件已不存在",
                )
            )
            continue

        try:
            if conflict_policy == "skip" and plan.target_path.exists():
                skipped_count += 1
                records.append(
                    OperationRecord(
                        source_path=str(plan.source_path),
                        target_path=str(plan.target_path),
                        action=plan.action,
                        status="skipped",
                        message="目标已存在同名文件，按设置跳过保护",
                    )
                )
                continue
            final_target = resolve_conflict_path(plan.target_path)
            final_target.parent.mkdir(parents=True, exist_ok=True)
            source_parent = plan.source_path.parent
            shutil.move(str(plan.source_path), str(final_target))
            moved_source_dirs.add(source_parent)
            success_count += 1
            records.append(
                OperationRecord(
                    source_path=str(plan.source_path),
                    target_path=str(final_target),
                    action=plan.action,
                    status="success",
                    message="已安全移动" if final_target == plan.target_path else "目标重名，已自动重命名移动",
                )
            )
        except OSError as exc:
            failed_count += 1
            records.append(
                OperationRecord(
                    source_path=str(plan.source_path),
                    target_path=str(plan.target_path),
                    action=plan.action,
                    status="failed",
                    message=str(exc),
                )
            )

    if cleanup_empty_source_dirs and moved_source_dirs:
        _cleanup_empty_dirs_under_root(moved_source_dirs, root_dir)

    report = ExecutionReport(
        batch_id=batch_id,
        root_dir=root_dir,
        total_selected=total,
        success_count=success_count,
        skipped_count=skipped_count,
        failed_count=failed_count,
        records=records,
    )
    if db is not None:
        db.save_report(report)
    return report


def undo_batch(batch_id: str, db: HistoryDB) -> dict[str, int]:
    """按逆序撤销指定批次的成功操作，并在安全边界内清理产生的空目录。"""
    batch_info = db.get_batch(batch_id)
    batch_root = Path(batch_info["root_dir"]).resolve() if batch_info else None
    operations = db.get_batch_operations(batch_id)
    restored = 0
    conflicts = 0
    missing = 0
    candidate_dirs: set[Path] = set()

    for op in operations:
        if op["status"] != "success":
            continue
        old_path = Path(op["source_path"])
        moved_path = Path(op["target_path"])
        if not moved_path.exists():
            missing += 1
            continue
        if old_path.exists():
            conflicts += 1
            db.mark_operation_status(op["id"], "undo_conflict", "原路径已存在同名文件，已跳过保护")
            continue
        old_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(moved_path), str(old_path))
        db.mark_operation_status(op["id"], "undone", "已撤销还原")

        parent_dir = moved_path.parent
        candidate_dirs.add(parent_dir)
        # hybrid / type_sub 模式下目标为两层结构，允许同步清理变空的父分类目录
        if _MONTH_FOLDER_RE.match(parent_dir.name) or parent_dir.name in ALL_SUBCATEGORY_NAMES:
            candidate_dirs.add(parent_dir.parent)
        restored += 1

    # 严格限制清理范围：绝不删除批次根目录、盘符根目录或非空目录
    for folder in sorted(candidate_dirs, key=lambda p: len(p.parts), reverse=True):
        try:
            resolved = folder.resolve()
            if resolved == resolved.parent:
                continue
            if batch_root is not None and resolved == batch_root:
                continue
            if resolved.exists() and not any(resolved.iterdir()):
                resolved.rmdir()
        except OSError:
            pass

    if conflicts == 0 and missing == 0:
        db.mark_batch_undone(batch_id)

    return {"restored": restored, "conflicts": conflicts, "missing": missing}
