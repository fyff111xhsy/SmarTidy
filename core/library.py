"""图书馆归档模式核心模块（只读两级画像分析、视频/音频分离匹配、既有重复目录复用、跨库去重）。

文件作用：
- `scan_library()`：只读扫描用户现有的“图书馆”目标目录（一级与二级子目录画像、文件大小索引及既有重复目录）。
- `_match_existing_category()`：优先按一级目录扩展名画像匹配，其次按分离后的跨画像语义组匹配（视频与音频互不串台）。
- `_match_existing_subcategory()`：在命中一级目录后，尝试匹配其下已有的二级子目录（绝不擅自新建二级目录）。
- `generate_library_plan()`：生成归档方案；绝不改动图书馆已有文件；
  - 若图书馆已存在重复目录（如 `10_重复文件`），直接复用，不再另建 `_重复文件待处理`；
  - 若无合适一级目录，默认 `requires_new_dir=True, selected=False, user_approved=False`。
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
from core.models import (
    FileItem,
    LibraryCategoryProfile,
    LibraryProfile,
    PlanItem,
    ScanResult,
)
from core.rules import classify_file, classify_subcategory, validate_target_directory
from core.scanner import compute_sha256

# 既有重复目录识别关键词
_DUPLICATE_DIR_KEYWORDS = ("重复", "duplicate", "冗余")

# 严格分离的跨人群画像语义组（确保“视频”与“音频”绝不串台）
_SEMANTIC_GROUPS: tuple[tuple[str, ...], ...] = (
    (
        "文档", "技术文档", "作业", "笔记", "文献", "电子书", "资料", "论文",
        "课件", "学习", "课程", "报告", "交付", "需求", "report", "doc", "study",
        "note", "paper", "book", "ebook", "wiki",
    ),
    (
        "表格", "财务", "发票", "报销", "excel", "sheet", "finance", "invoice",
    ),
    (
        "演示", "汇报", "课程演示", "幻灯片", "ppt", "slides", "presentation", "keynote",
    ),
    (
        "图片", "照片", "截图", "相册", "图像", "成品导出", "导出图片", "原片",
        "图表", "矢量", "图标", "image", "photo", "pic", "screenshot", "vector", "icon",
    ),
    (
        "平面与ui源文件", "3d与剪辑工程", "设计工程", "设计", "工程源文件",
        "源文件", "design", "psd", "figma", "blend",
    ),
    (
        "视频", "视频影像", "影像", "电影", "网课视频", "视频素材",
        "video", "movie", "clip",
    ),
    (
        "音频", "音乐音频", "音乐", "录音", "配乐", "音频与录音", "听力音频", "音频与配乐",
        "audio", "music", "sound", "voice",
    ),
    (
        "压缩包", "压缩", "归档", "压缩资料包", "压缩素材包",
        "zip", "archive",
    ),
    (
        "安装包", "安装", "镜像", "软件", "工具", "学习软件", "安装与镜像", "软件与插件",
        "setup", "installer", "software", "app", "iso",
    ),
    (
        "代码", "源码", "脚本", "前端与样式", "笔记本", "源码与脚本", "代码与笔记本",
        "code", "src", "script", "dev",
    ),
    (
        "数据与配置", "数据", "数据文件", "实验数据", "数据库", "数据库与数据",
        "配置", "配置文件", "日志", "备份", "日志与备份", "data", "db", "sql", "config", "log", "backup",
    ),
    (
        "字体", "字体素材", "字体与配置", "font", "typography",
    ),
    (
        "邮件", "email", "mail", "eml",
    ),
)

# 音视频合并目录仅作为兜底匹配（在无独立视频/音频目录时使用）
_COMBINED_MEDIA_TERMS = ("音视频", "媒体", "media")

# 二级目录文件名关键词映射（优先级高于泛化分类）
_SUBDIR_FILENAME_KEYWORDS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("截图", "screenshot", "screen", "snip", "捕获"), ("截图", "screenshot")),
    (("发票", "invoice", "报销", "receipt"), ("发票", "报销", "财务")),
    (("简历", "resume", "cv"), ("简历", "resume")),
    (("合同", "协议", "contract"), ("合同", "contract")),
    (("壁纸", "wallpaper"), ("壁纸", "wallpaper")),
    (("电影", "movie", "film"), ("电影", "movie")),
    (("录音", "会议记录", "voice"), ("录音", "语音")),
)

# 二级子类名 -> 图书馆现有二级目录匹配词
_SUBCATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "PDF文档": ("pdf", "ofd"),
    "Word文档": ("word", "doc", "wps", "文档"),
    "表格数据": ("excel", "表格", "sheet", "csv", "数据"),
    "演示PPT": ("ppt", "演示", "幻灯片", "keynote"),
    "文本与笔记": ("文本", "笔记", "txt", "markdown", "md", "note"),
    "电子书与文献": ("电子书", "文献", "书籍", "论文", "epub", "book", "paper"),
    "常规图片": ("照片", "图片", "photo", "image", "常规"),
    "矢量与图标": ("矢量", "图标", "svg", "icon"),
    "设计源文件": ("设计", "源文件", "psd", "ai", "fig"),
    "相机原片": ("原片", "raw", "相机", "单反"),
    "无损音频": ("无损", "flac", "wav", "lossless"),
    "常规音频": ("音乐", "音频", "mp3", "music"),
    "语音与铃声": ("语音", "录音", "铃声", "voice", "ring"),
    "常规视频": ("电影", "视频", "mp4", "movie", "video"),
    "流媒体与旧格式": ("其他视频", "流媒体", "视频", "old"),
    "Python": ("python", "py"),
    "前端网页": ("前端", "网页", "web", "html", "js", "ts"),
    "C与C++": ("c++", "cpp", "c语言"),
    "Java与JVM": ("java", "kotlin", "jvm"),
    "脚本与工程": ("脚本", "shell", "工程", "script", "docker"),
    "数据库与数据": ("数据库", "数据", "sql", "db", "data"),
    "配置文件": ("配置", "config", "conf", "ini"),
    "日志与备份": ("日志", "备份", "log", "backup", "bak"),
}


def _is_duplicate_dir_name(name: str) -> bool:
    lower_name = name.lower()
    return any(kw in lower_name for kw in _DUPLICATE_DIR_KEYWORDS)


def _walk_stats(target: Path) -> tuple[dict[str, int], int, dict[int, list[Path]]]:
    """只读遍历目录，返回 `(扩展名计数, 文件总数, 按大小分组的文件路径)`。"""
    ext_counts: dict[str, int] = defaultdict(int)
    total_files = 0
    size_index: dict[int, list[Path]] = defaultdict(list)

    for current_root, dir_names, file_names in os.walk(target, followlinks=False):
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
                size_index[size].append(fpath)

    return dict(ext_counts), total_files, size_index


def scan_library(library_dir: Path | str) -> LibraryProfile:
    """只读扫描现有“图书馆”目标目录的一级/二级分类文件夹、扩展名画像与重复目录。"""
    root = Path(library_dir).expanduser().resolve()
    if not root.exists():
        raise FileNotFoundError(f"目标图书馆目录不存在：{root}")
    if not root.is_dir():
        raise NotADirectoryError(f"目标图书馆路径不是文件夹：{root}")

    categories: list[LibraryCategoryProfile] = []
    files_by_size: dict[int, list[Path]] = defaultdict(list)
    duplicate_dir: Path | None = None

    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if not entry.is_dir():
            continue
        if entry.name.startswith(".") or entry.is_symlink():
            continue

        # 自动识别图书馆已预设的重复文件目录（如 10_重复文件）
        if entry.name == DUPLICATE_QUARANTINE_DIR or _is_duplicate_dir_name(entry.name):
            if duplicate_dir is None:
                duplicate_dir = entry
            continue

        if entry.name in DEFAULT_EXCLUDED_DIRS:
            continue

        ext_counts, total_files, sub_sizes = _walk_stats(entry)
        for size, paths in sub_sizes.items():
            files_by_size[size].extend(paths)

        # 扫描直接二级子目录（只读画像，绝不往深处递归过拟合）
        subcategories: list[LibraryCategoryProfile] = []
        for sub_entry in sorted(entry.iterdir(), key=lambda p: p.name):
            if not sub_entry.is_dir():
                continue
            if sub_entry.name.startswith(".") or sub_entry.is_symlink():
                continue
            sub_ext_counts, sub_total, _ = _walk_stats(sub_entry)
            subcategories.append(
                LibraryCategoryProfile(
                    name=sub_entry.name,
                    path=sub_entry,
                    extension_counts=sub_ext_counts,
                    total_files=sub_total,
                )
            )

        categories.append(
            LibraryCategoryProfile(
                name=entry.name,
                path=entry,
                extension_counts=ext_counts,
                total_files=total_files,
                subcategories=subcategories,
            )
        )

    return LibraryProfile(
        root_dir=root,
        categories=categories,
        files_by_size=dict(files_by_size),
        duplicate_dir=duplicate_dir,
    )


def _find_semantic_group_index(text: str) -> int | None:
    lower_text = text.lower()
    for idx, group in enumerate(_SEMANTIC_GROUPS):
        if any(term.lower() in lower_text for term in group):
            return idx
    return None


def _expand_semantic_keywords(category_name: str) -> tuple[str, ...]:
    """根据分类名收集所属语义组的全部关键词（严格分离视频/音频）。"""
    lower_cat = category_name.lower()
    collected: list[str] = [category_name]
    seen: set[str] = {lower_cat}
    for group in _SEMANTIC_GROUPS:
        if any(term.lower() == lower_cat or term.lower() in lower_cat for term in group):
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
    """优先按已有目录扩展名画像匹配，其次按分离后的跨画像语义关键词匹配。"""
    ext = extension.lower()

    # 1. 扩展名画像匹配（排除明显跨类误投，比如仅含 0 个文件不会命中）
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

    # 2. 一级目录名直接包含匹配
    lower_suggested = suggested_category.lower()
    for cat in profile.categories:
        lower_name = cat.name.lower()
        if lower_suggested in lower_name or lower_name in lower_suggested:
            return cat, f"匹配现有目录「{cat.name}」（目录名称直接匹配「{suggested_category}」）"

    # 3. 严格语义组匹配（视频 ≠ 音频，代码 ≠ 数据）
    keywords = _expand_semantic_keywords(suggested_category)
    suggested_group_idx = _find_semantic_group_index(suggested_category)
    for cat in profile.categories:
        lower_name = cat.name.lower()
        # 跳过“音视频”合并目录，先找独立“视频”或“音频”目录
        if any(m in lower_name for m in _COMBINED_MEDIA_TERMS):
            continue
        if any(kw.lower() in lower_name for kw in keywords):
            return cat, f"匹配现有目录「{cat.name}」（语义匹配「{suggested_category}」）"

    # 4. 仅当不存在独立视频/音频目录时，才允许音视频合并目录兜底
    if suggested_group_idx is not None and any(
        t in ("视频", "音频") for t in _SEMANTIC_GROUPS[suggested_group_idx]
    ):
        for cat in profile.categories:
            lower_name = cat.name.lower()
            if any(m in lower_name for m in _COMBINED_MEDIA_TERMS):
                return cat, f"匹配现有合并媒体目录「{cat.name}」（无独立「{suggested_category}」目录）"

    return None, ""


def _match_existing_subcategory(
    item: FileItem,
    parent_cat: LibraryCategoryProfile,
) -> tuple[LibraryCategoryProfile | None, str]:
    """在已命中的一级目录下匹配现有二级子目录（绝不擅自新建二级目录）。"""
    if not parent_cat.subcategories:
        return None, ""

    lower_fname = item.name.lower()
    ext = item.extension.lower()

    # 1. 文件名强语义关键词（如 截图 -> 截图目录，简历 -> 简历目录）
    for file_kws, dir_kws in _SUBDIR_FILENAME_KEYWORDS:
        if any(fkw in lower_fname for fkw in file_kws):
            for sub in parent_cat.subcategories:
                sub_lower = sub.name.lower()
                if any(dkw in sub_lower for dkw in dir_kws):
                    return sub, f"命中二级目录「{parent_cat.name}/{sub.name}」（文件名关键词匹配）"

    # 2. 二级目录扩展名画像匹配
    if ext:
        best_sub: LibraryCategoryProfile | None = None
        best_count = 0
        for sub in parent_cat.subcategories:
            cnt = sub.extension_counts.get(ext, 0)
            if cnt > best_count:
                best_count = cnt
                best_sub = sub
        if best_sub is not None:
            return (
                best_sub,
                f"命中二级目录「{parent_cat.name}/{best_sub.name}」（内含 {best_count} 个同类 {ext} 文件）",
            )

    # 3. 客观二级子类语义匹配（如 Python / PDF / Word / 配置 / 日志）
    suggested_sub = classify_subcategory(item.name, item.extension, parent_cat.name)
    if suggested_sub:
        sub_kws = _SUBCATEGORY_KEYWORDS.get(suggested_sub, (suggested_sub.lower(),))
        for sub in parent_cat.subcategories:
            sub_lower = sub.name.lower()
            if any(kw in sub_lower for kw in sub_kws):
                return (
                    sub,
                    f"命中二级目录「{parent_cat.name}/{sub.name}」（子类「{suggested_sub}」匹配）",
                )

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


def _make_duplicate_plan(
    item: FileItem,
    output_root: Path,
    library_profile: LibraryProfile,
    reason_prefix: str,
) -> PlanItem:
    """构造重复文件隔离计划：若图书馆已有重复目录则直接复用，否则请示新建。"""
    if library_profile.duplicate_dir is not None:
        dup_dir = library_profile.duplicate_dir
        dup_name = dup_dir.name
        return PlanItem(
            source_path=item.path,
            target_path=dup_dir / item.name,
            size_bytes=item.size_bytes,
            category=dup_name,
            action="quarantine_duplicate",
            source="rule",
            reason=f"{reason_prefix}，复用现有隔离目录「{dup_name}」",
            selected=True,
            requires_new_dir=False,
            user_approved=True,
        )

    quarantine_dir = output_root / DUPLICATE_QUARANTINE_DIR
    needs_new = not quarantine_dir.exists()
    return PlanItem(
        source_path=item.path,
        target_path=quarantine_dir / item.name,
        size_bytes=item.size_bytes,
        category=DUPLICATE_QUARANTINE_DIR,
        action="quarantine_duplicate",
        source="rule",
        reason=(
            f"{reason_prefix}，图书馆暂无隔离目录，请示新建「{DUPLICATE_QUARANTINE_DIR}」"
            if needs_new
            else f"{reason_prefix}，移入现有隔离目录"
        ),
        selected=not needs_new,
        requires_new_dir=needs_new,
        user_approved=not needs_new,
    )


def generate_library_plan(
    scan_result: ScanResult,
    library_profile: LibraryProfile,
    *,
    categories: dict[str, tuple[str, ...]] = DEFAULT_CATEGORIES,
    detect_library_duplicates: bool = True,
) -> list[PlanItem]:
    """生成“图书馆归档”两级整理方案：绝不改动原有文件，缺失一级目录时暂停请示用户。"""
    output_root = validate_target_directory(scan_result.root_dir, library_profile.root_dir)
    plans: list[PlanItem] = []
    lib_hash_cache: dict[Path, str] = {}

    for item in scan_result.files:
        if item.is_duplicate_extra:
            plans.append(
                _make_duplicate_plan(
                    item,
                    output_root,
                    library_profile,
                    f"重复文件（组 #{item.duplicate_group_id}）",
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
                    _make_duplicate_plan(
                        item,
                        output_root,
                        library_profile,
                        f"库中已存在重复（{rel_dup}）",
                    )
                )
                continue

        suggested_cat = classify_file(item.name, item.extension, categories)
        matched_cat, match_reason = _match_existing_category(
            item.extension, suggested_cat, library_profile
        )
        if matched_cat is not None:
            matched_sub, sub_reason = _match_existing_subcategory(item, matched_cat)
            if matched_sub is not None:
                plans.append(
                    PlanItem(
                        source_path=item.path,
                        target_path=matched_sub.path / item.name,
                        size_bytes=item.size_bytes,
                        category=f"{matched_cat.name}/{matched_sub.name}",
                        action="move",
                        source="rule",
                        reason=sub_reason,
                        selected=True,
                        requires_new_dir=False,
                        user_approved=True,
                    )
                )
            else:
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
