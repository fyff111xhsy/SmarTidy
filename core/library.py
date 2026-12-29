"""图书馆归档模式核心模块（只读分析已有目录，优先复用，缺目录先请示，支持跨库去重）。

文件作用：
- `scan_library()`：只读扫描用户现有的“图书馆”目标目录，构建每个子目录的扩展名画像与文件大小索引。
- `_match_existing_category()`：优先按“目录已有扩展名数量”匹配，其次按跨画像语义同义词组匹配。
- `generate_library_plan()`：生成归档方案；绝不改动图书馆已有文件；
  - 若开启 `detect_library_duplicates=True`，通过“大小索引 + 按需 SHA-256 延迟哈希”识别与图书馆已有内容完全一致的新文件；
  - 若没有合适目录，则将 `requires_new_dir=True` 且默认 `selected=False, user_approved=False`，
    确保在用户明确批准前不会擅自新建任何目录。
"""

from __future__ import annotations

import os
from collections import defaultdict
from pathlib import Path

from core.config import (
    DEFAULT_CATEGORIES,
    DEFAULT_EXCLUDED_DIRS,
    DUPLICATE_QUARANTINE_DIR,
)
from core.models import LibraryCategoryProfile, LibraryProfile, PlanItem, ScanResult
from core.rules import classify_by_extension, validate_target_directory
from core.scanner import compute_sha256

# 跨人群画像语义同义词分组（解决不同画像分类名与现有图书馆目录名脱节的问题）
_SEMANTIC_GROUPS: tuple[tuple[str, ...], ...] = (
    (
        "文档", "技术文档", "作业", "笔记", "文献", "电子书", "资料", "论文",
        "课件", "学习", "课程", "报告", "交付", "需求", "report", "doc", "study",
        "note", "paper", "book", "ebook", "wiki",
    ),
    (
        "表格", "财务", "发票", "报销", "实验数据", "数据表格",
        "excel", "sheet", "finance", "invoice", "csv",
    ),
    (
        "演示", "汇报", "课程演示", "幻灯片", "ppt", "slides", "presentation", "keynote",
    ),
    (
        "图片", "照片", "截图", "相册", "图像", "成品导出", "导出图片",
        "图表", "矢量", "图标", "image", "photo", "pic", "screenshot", "vector", "icon",
    ),
    (
        "设计工程", "设计", "工程源文件", "源文件", "素材", "design", "psd", "figma", "blend",
    ),
    (
        "音视频", "视频", "音频", "录音", "配乐", "音乐", "电影", "网课", "会议",
        "video", "audio", "media", "music", "sound",
    ),
    (
        "压缩包", "压缩", "归档", "备份", "资料包", "素材包",
        "zip", "archive", "backup",
    ),
    (
        "安装包", "安装", "镜像", "软件", "工具", "学习软件",
        "setup", "installer", "software", "app", "iso",
    ),
    (
        "代码与数据", "代码", "源码", "脚本", "笔记本", "配置与数据",
        "前端与标记", "数据库与日志", "数据库", "日志", "项目",
        "code", "src", "script", "data", "dev", "db", "sql", "config",
    ),
    (
        "字体", "字体素材", "font", "typography",
    ),
    (
        "邮件", "email", "mail", "eml",
    ),
)


def scan_library(library_dir: Path | str) -> LibraryProfile:
    """只读扫描现有“图书馆”目标目录的一级分类文件夹及其扩展名画像、文件大小索引。"""
    root = Path(library_dir).expanduser().resolve()
    if not root.exists():
        raise FileNotFoundError(f"目标图书馆目录不存在：{root}")
    if not root.is_dir():
        raise NotADirectoryError(f"目标图书馆路径不是文件夹：{root}")

    categories: list[LibraryCategoryProfile] = []
    files_by_size: dict[int, list[Path]] = defaultdict(list)

    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if not entry.is_dir():
            continue
        if entry.name.startswith(".") or entry.name in DEFAULT_EXCLUDED_DIRS:
            continue
        if entry.is_symlink():
            continue

        ext_counts: dict[str, int] = defaultdict(int)
        total_files = 0
        for current_root, dir_names, file_names in os.walk(entry, followlinks=False):
            dir_names[:] = [
                d
                for d in dir_names
                if not d.startswith(".") and not (Path(current_root) / d).is_symlink()
            ]
            for fname in file_names:
                if fname.startswith("."):
                    continue
                fpath = Path(current_root) / fname
                if fpath.is_symlink():
                    continue
                ext = fpath.suffix.lower()
                if ext:
                    ext_counts[ext] += 1
                total_files += 1
                try:
                    size = fpath.stat().st_size
                except OSError:
                    continue
                if size > 0:
                    files_by_size[size].append(fpath)

        categories.append(
            LibraryCategoryProfile(
                name=entry.name,
                path=entry,
                extension_counts=dict(ext_counts),
                total_files=total_files,
            )
        )

    return LibraryProfile(
        root_dir=root,
        categories=categories,
        files_by_size=dict(files_by_size),
    )


def _expand_semantic_keywords(category_name: str) -> tuple[str, ...]:
    """根据分类名收集同语义组的全部关键词，支持跨人群画像匹配。"""
    lower_cat = category_name.lower()
    collected: list[str] = [category_name]
    seen: set[str] = {lower_cat}
    for group in _SEMANTIC_GROUPS:
        if any(term.lower() in lower_cat or lower_cat in term.lower() for term in group):
            for term in group:
                key = term.lower()
                if key not in seen:
                    seen.add(key)
                    collected.append(term)
    return tuple(collected)


def _match_existing_category(
    extension: str,
    suggested_category: str,
    profile: LibraryProfile,
) -> tuple[LibraryCategoryProfile | None, str]:
    """优先按已有目录扩展名画像匹配，其次按跨画像语义关键词匹配。"""
    ext = extension.lower()

    # 1. 扩展名画像匹配（最贴合用户真实存放习惯）
    if ext:
        best_by_ext: LibraryCategoryProfile | None = None
        best_count = 0
        for cat in profile.categories:
            cnt = cat.extension_counts.get(ext, 0)
            if cnt > best_count:
                best_count = cnt
                best_by_ext = cat
        if best_by_ext is not None:
            return (
                best_by_ext,
                f"匹配现有目录「{best_by_ext.name}」（内含 {best_count} 个同类 {ext} 文件）",
            )

    # 2. 跨画像语义关键词双向匹配
    lower_suggested = suggested_category.lower()
    keywords = _expand_semantic_keywords(suggested_category)
    for cat in profile.categories:
        lower_name = cat.name.lower()
        if lower_suggested in lower_name or lower_name in lower_suggested:
            return cat, f"匹配现有目录「{cat.name}」（目录名称直接匹配「{suggested_category}」）"
        if any(kw.lower() in lower_name for kw in keywords):
            return cat, f"匹配现有目录「{cat.name}」（语义匹配「{suggested_category}」）"

    return None, ""


def _find_library_duplicate(
    source_path: Path,
    size_bytes: int,
    source_sha256: str | None,
    profile: LibraryProfile,
    lib_hash_cache: dict[Path, str],
) -> tuple[Path | None, str | None]:
    """在图书馆已有文件中按“大小索引 + 按需 SHA-256”查找完全一致的重复文件。"""
    if size_bytes <= 0:
        return None, source_sha256
    candidates = profile.files_by_size.get(size_bytes)
    if not candidates:
        return None, source_sha256

    src_hash = source_sha256
    if src_hash is None:
        try:
            src_hash = compute_sha256(source_path)
        except OSError:
            return None, None

    for lib_file in candidates:
        if lib_file not in lib_hash_cache:
            try:
                lib_hash_cache[lib_file] = compute_sha256(lib_file)
            except OSError:
                continue
        if lib_hash_cache[lib_file] == src_hash:
            return lib_file, src_hash

    return None, src_hash


def generate_library_plan(
    scan_result: ScanResult,
    library_profile: LibraryProfile,
    *,
    categories: dict[str, tuple[str, ...]] = DEFAULT_CATEGORIES,
    detect_library_duplicates: bool = True,
) -> list[PlanItem]:
    """生成“图书馆归档”整理方案：绝不改动原有文件，缺失目录时默认暂停并请示用户。"""
    output_root = validate_target_directory(scan_result.root_dir, library_profile.root_dir)
    plans: list[PlanItem] = []
    lib_hash_cache: dict[Path, str] = {}
    quarantine_dir = output_root / DUPLICATE_QUARANTINE_DIR
    quarantine_needs_new = not quarantine_dir.exists()

    for item in scan_result.files:
        if item.is_duplicate_extra:
            plans.append(
                PlanItem(
                    source_path=item.path,
                    target_path=quarantine_dir / item.name,
                    size_bytes=item.size_bytes,
                    category=DUPLICATE_QUARANTINE_DIR,
                    action="quarantine_duplicate",
                    source="rule",
                    reason=(
                        f"重复文件（组 #{item.duplicate_group_id}），图书馆暂无隔离目录，请示新建「{DUPLICATE_QUARANTINE_DIR}」"
                        if quarantine_needs_new
                        else f"重复文件（组 #{item.duplicate_group_id}），移入现有隔离目录"
                    ),
                    selected=not quarantine_needs_new,
                    requires_new_dir=quarantine_needs_new,
                    user_approved=not quarantine_needs_new,
                )
            )
            continue

        # 跨库重复检测（仅在目标大小命中图书馆索引时按需计算 SHA-256）
        if detect_library_duplicates:
            matched_dup, computed_hash = _find_library_duplicate(
                item.path,
                item.size_bytes,
                item.sha256,
                library_profile,
                lib_hash_cache,
            )
            if computed_hash is not None:
                item.sha256 = computed_hash
            if matched_dup is not None:
                try:
                    rel_dup = matched_dup.relative_to(output_root)
                except ValueError:
                    rel_dup = matched_dup
                plans.append(
                    PlanItem(
                        source_path=item.path,
                        target_path=quarantine_dir / item.name,
                        size_bytes=item.size_bytes,
                        category=DUPLICATE_QUARANTINE_DIR,
                        action="quarantine_duplicate",
                        source="rule",
                        reason=(
                            f"库中已存在重复（{rel_dup}），图书馆暂无隔离目录，请示新建「{DUPLICATE_QUARANTINE_DIR}」"
                            if quarantine_needs_new
                            else f"库中已存在重复（{rel_dup}），移入现有隔离目录"
                        ),
                        selected=not quarantine_needs_new,
                        requires_new_dir=quarantine_needs_new,
                        user_approved=not quarantine_needs_new,
                    )
                )
                continue

        suggested_cat = classify_by_extension(item.extension, categories)
        matched_cat, match_reason = _match_existing_category(
            item.extension, suggested_cat, library_profile
        )
        if matched_cat is not None:
            plans.append(
                PlanItem(
                    source_path=item.path,
                    target_path=matched_cat.path / item.name,
                    size_bytes=item.size_bytes,
                    category=matched_cat.name,
                    action="move",
                    source="rule",
                    reason=match_reason,
                    selected=True,
                    requires_new_dir=False,
                    user_approved=True,
                )
            )
        else:
            plans.append(
                PlanItem(
                    source_path=item.path,
                    target_path=output_root / suggested_cat / item.name,
                    size_bytes=item.size_bytes,
                    category=suggested_cat,
                    action="move",
                    source="rule",
                    reason=f"图书馆暂无合适目录，请示是否新建「{suggested_cat}」",
                    selected=False,
                    requires_new_dir=True,
                    user_approved=False,
                )
            )

    return plans
