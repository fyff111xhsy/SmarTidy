"""图书馆归档模式核心模块（单遍高速扫描、映射记忆、三级简单匹配与两级保守投递）。

文件作用：
- `scan_library()`：基于 `os.scandir` 单遍扫描现有“图书馆”目标目录（一级/二级画像、文件大小索引及既有重复目录），避免双重遍历。
- `_match_existing_category()`：按优先级执行：
  1. 用户已记住的映射（最高优先级）；
  2. 扩展名画像 $O(1)$ 查表；
  3. 剥离编号前缀后的名称包含与严格语义组匹配（视频与音频互不串台）；
  4. 高置信度字符重合兜底（唯一最高分且 >= 0.65，低置信度不瞎猜，留给用户一键绑定或后续 AI）；
  5. 无独立视频/音频目录时，才允许合并“音视频”目录兜底。
- `generate_library_plan()`：生成两级保守归档方案；绝不改动图书馆已有文件，缺失一级目录时暂停请示用户。
"""

from __future__ import annotations

import os
import re
from collections import defaultdict
from difflib import SequenceMatcher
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

# 剥离常见目录编号前缀：如 "01_"、"02-"、"3."、"[1] "、"(01)"、"（2）"
_DIR_PREFIX_RE = re.compile(r"^\s*(?:[\[\(（]\s*\d+\s*[\]\)）]|\d+\s*[_\-\.、\s]+)\s*")

# 字符重合兜底阈值（宁缺毋滥，低置信度不瞎猜）
_OVERLAP_THRESHOLD = 0.65

# 每个一级/二级目录最多采集的代表性样本文件名数量（绝不读文件内容）
_MAX_SAMPLE_FILES = 6

# 严格分离的跨人群画像语义组（确保“视频”与“音频”绝不串台）
_SEMANTIC_GROUPS: tuple[tuple[str, ...], ...] = (
    (
        "文档", "文库", "文档库", "档案", "技术文档", "作业", "笔记", "文献", "电子书", "资料", "论文",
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
        "图片", "图库", "图片库", "美图", "照片", "截图", "相册", "图像", "成品导出", "导出图片", "原片",
        "图表", "矢量", "图标", "image", "photo", "pic", "screenshot", "vector", "icon",
    ),
    (
        "平面与ui源文件", "3d与剪辑工程", "设计工程", "设计", "工程源文件",
        "源文件", "design", "psd", "figma", "blend",
    ),
    (
        "视频", "视频库", "视频影像", "影像", "影片", "电影", "网课视频", "视频素材",
        "video", "movie", "clip",
    ),
    (
        "音频", "音频库", "音乐库", "音乐音频", "音乐", "歌单", "录音", "配乐", "音频与录音", "听力音频", "音频与配乐",
        "audio", "music", "sound", "voice",
    ),
    (
        "压缩包", "压缩库", "归档库", "压缩", "归档", "压缩资料包", "压缩素材包",
        "zip", "archive",
    ),
    (
        "安装包", "安装包库", "软件库", "应用", "安装", "镜像", "软件", "工具", "学习软件", "安装与镜像", "软件与插件",
        "setup", "installer", "software", "app", "iso",
    ),
    (
        "代码", "代码库", "代码仓", "编程", "开发", "工程", "程序", "源码", "脚本", "前端与样式", "笔记本",
        "源码与脚本", "代码与笔记本", "code", "src", "script", "dev",
    ),
    (
        "数据与配置", "数据", "数据文件", "数据仓", "资料库", "实验数据", "数据库", "数据库库", "数据库与数据",
        "配置", "配置文件", "日志", "备份", "日志与备份", "data", "db", "sql", "config", "log", "backup",
    ),
    (
        "字体", "字体库", "字体素材", "字体与配置", "font", "typography",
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


def _strip_dir_prefix(name: str) -> str:
    """剥离目录名常见编号前缀并小写化（如 `05_代码库` → `代码库`）。"""
    stripped = _DIR_PREFIX_RE.sub("", name).strip()
    return (stripped or name.strip()).lower()


def _is_duplicate_dir_name(name: str) -> bool:
    lower_name = name.lower()
    return any(kw in lower_name for kw in _DUPLICATE_DIR_KEYWORDS)


def _record_sample(samples: list[str], name: str, limit: int = _MAX_SAMPLE_FILES) -> None:
    """按稳定顺序记录少量代表性文件名（去重且不超过 limit，零文件内容读取）。"""
    clean = name.strip()
    if not clean or any(existing.casefold() == clean.casefold() for existing in samples):
        return
    samples.append(clean)
    samples.sort(key=lambda s: (s.casefold(), s))
    if len(samples) > limit:
        del samples[limit:]


def _scan_subtree_fast(target: Path) -> tuple[dict[str, int], int, dict[int, list[Path]], list[str]]:
    """基于 `os.scandir` 的单遍非递归栈遍历（不跟符号链接，减少 Windows 系统调用）。"""
    ext_counts: dict[str, int] = defaultdict(int)
    total_files = 0
    size_index: dict[int, list[Path]] = defaultdict(list)
    sample_files: list[str] = []

    stack: list[Path] = [target]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    name = entry.name
                    if name.startswith("."):
                        continue
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            ext = os.path.splitext(name)[1].lower()
                            if ext:
                                ext_counts[ext] += 1
                            total_files += 1
                            _record_sample(sample_files, name)
                            try:
                                size = entry.stat(follow_symlinks=False).st_size
                            except OSError:
                                continue
                            if size > 0:
                                size_index[size].append(Path(entry.path))
                    except OSError:
                        continue
        except OSError:
            continue

    return dict(ext_counts), total_files, size_index, sample_files


def _merge_counts(target: dict[str, int], source: dict[str, int]) -> None:
    for ext, count in source.items():
        target[ext] += count


def scan_library(library_dir: Path | str) -> LibraryProfile:
    """单遍只读扫描现有“图书馆”目标目录的一级/二级分类文件夹、扩展名画像与重复目录。"""
    root = Path(library_dir).expanduser().resolve()
    if not root.exists():
        raise FileNotFoundError(f"目标图书馆目录不存在：{root}")
    if not root.is_dir():
        raise NotADirectoryError(f"目标图书馆路径不是文件夹：{root}")

    categories: list[LibraryCategoryProfile] = []
    files_by_size: dict[int, list[Path]] = defaultdict(list)
    duplicate_dir: Path | None = None

    top_dirs: list[Path] = []
    with os.scandir(root) as it:
        for entry in it:
            if entry.name.startswith("."):
                continue
            try:
                if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            top_dirs.append(Path(entry.path))

    for top_path in sorted(top_dirs, key=lambda p: p.name):
        # 自动识别图书馆已预设的重复文件目录（如 10_重复文件）
        if top_path.name == DUPLICATE_QUARANTINE_DIR or _is_duplicate_dir_name(top_path.name):
            if duplicate_dir is None:
                duplicate_dir = top_path
            continue
        if top_path.name in DEFAULT_EXCLUDED_DIRS:
            continue

        ext_counts: dict[str, int] = defaultdict(int)
        total_files = 0
        sub_dirs: list[Path] = []
        top_samples: list[str] = []

        try:
            with os.scandir(top_path) as it:
                for entry in it:
                    name = entry.name
                    if name.startswith("."):
                        continue
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            sub_dirs.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            ext = os.path.splitext(name)[1].lower()
                            if ext:
                                ext_counts[ext] += 1
                            total_files += 1
                            _record_sample(top_samples, name)
                            try:
                                size = entry.stat(follow_symlinks=False).st_size
                            except OSError:
                                continue
                            if size > 0:
                                files_by_size[size].append(Path(entry.path))
                    except OSError:
                        continue
        except OSError:
            continue

        # 每个二级子目录仅扫描一次，同时合并统计到一级画像与全局大小索引
        subcategories: list[LibraryCategoryProfile] = []
        for sub_path in sorted(sub_dirs, key=lambda p: p.name):
            sub_ext_counts, sub_total, sub_sizes, sub_samples = _scan_subtree_fast(sub_path)
            _merge_counts(ext_counts, sub_ext_counts)
            total_files += sub_total
            for size, paths in sub_sizes.items():
                files_by_size[size].extend(paths)
            subcategories.append(
                LibraryCategoryProfile(
                    name=sub_path.name,
                    path=sub_path,
                    extension_counts=sub_ext_counts,
                    total_files=sub_total,
                    sample_files=sub_samples,
                )
            )

        # 若一级目录直接文件不足 3 个，按二级目录遍历顺序用子目录样本补齐
        if len(top_samples) < _MAX_SAMPLE_FILES:
            for sub_profile in subcategories:
                for sample_name in sub_profile.sample_files:
                    if len(top_samples) >= _MAX_SAMPLE_FILES:
                        break
                    _record_sample(top_samples, sample_name)
                if len(top_samples) >= _MAX_SAMPLE_FILES:
                    break

        categories.append(
            LibraryCategoryProfile(
                name=top_path.name,
                path=top_path,
                extension_counts=dict(ext_counts),
                total_files=total_files,
                subcategories=subcategories,
                sample_files=top_samples,
            )
        )

    return LibraryProfile(
        root_dir=root,
        categories=categories,
        files_by_size=dict(files_by_size),
        duplicate_dir=duplicate_dir,
    )


def _top_extensions(ext_counts: dict[str, int], limit: int = 8) -> list[str]:
    ranked = sorted(ext_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return [ext for ext, _ in ranked[:limit]]


def build_library_ai_catalog(
    profile: LibraryProfile,
) -> tuple[list[str], list[dict[str, object]]]:
    """构建图书馆真实 1~2 级路径白名单及紧凑 AI 语义摘要（含扩展名、样本文件名与子目录提示）。"""
    allowed_set: set[str] = set()
    catalog: list[dict[str, object]] = []

    for cat in profile.categories:
        allowed_set.add(cat.name)
        top_entry: dict[str, object] = {
            "path": cat.name,
            "top_exts": _top_extensions(cat.extension_counts),
            "samples": list(cat.sample_files[:_MAX_SAMPLE_FILES]),
            "total_files": cat.total_files,
        }
        if cat.subcategories:
            top_entry["has_subdirs"] = True
        catalog.append(top_entry)
        for sub in cat.subcategories:
            rel_path = f"{cat.name}/{sub.name}"
            allowed_set.add(rel_path)
            catalog.append(
                {
                    "path": rel_path,
                    "top_exts": _top_extensions(sub.extension_counts),
                    "samples": list(sub.sample_files[:_MAX_SAMPLE_FILES]),
                    "total_files": sub.total_files,
                }
            )

    catalog.sort(key=lambda item: str(item["path"]))
    return sorted(allowed_set), catalog


def _build_ext_index(profile: LibraryProfile) -> dict[str, LibraryCategoryProfile]:
    """预构建 `ext -> 拥有最多同类文件的一级目录` 索引，支持 O(1) 查询。"""
    best_counts: dict[str, int] = {}
    ext_index: dict[str, LibraryCategoryProfile] = {}
    for cat in profile.categories:
        for ext, count in cat.extension_counts.items():
            if count > best_counts.get(ext, 0):
                best_counts[ext] = count
                ext_index[ext] = cat
    return ext_index


def _find_semantic_group_index(text: str) -> int | None:
    lower_text = _strip_dir_prefix(text)
    for idx, group in enumerate(_SEMANTIC_GROUPS):
        if any(term.lower() in lower_text for term in group):
            return idx
    return None


def _expand_semantic_keywords(category_name: str) -> tuple[str, ...]:
    """根据分类名收集所属语义组的全部关键词（严格分离视频/音频）。"""
    lower_cat = _strip_dir_prefix(category_name)
    collected: list[str] = [lower_cat]
    seen: set[str] = {lower_cat}
    for group in _SEMANTIC_GROUPS:
        if any(term.lower() == lower_cat or term.lower() in lower_cat for term in group):
            for term in group:
                key = term.lower()
                if key not in seen:
                    seen.add(key)
                    collected.append(term)
    return tuple(collected)


def _best_overlap_match(
    suggested_category: str,
    profile: LibraryProfile,
) -> tuple[LibraryCategoryProfile | None, float]:
    """高置信度字符重合兜底：需唯一最高分且 >= _OVERLAP_THRESHOLD，避免低置信度瞎猜。"""
    clean_suggested = _strip_dir_prefix(suggested_category)
    if len(clean_suggested) < 2:
        return None, 0.0

    best_cat: LibraryCategoryProfile | None = None
    best_score = 0.0
    is_tie = False

    for cat in profile.categories:
        clean_dir = _strip_dir_prefix(cat.name)
        if not clean_dir or any(m in clean_dir for m in _COMBINED_MEDIA_TERMS):
            continue
        score = SequenceMatcher(None, clean_suggested, clean_dir).ratio()
        if score > best_score:
            best_score = score
            best_cat = cat
            is_tie = False
        elif best_cat is not None and abs(score - best_score) < 1e-6:
            is_tie = True

    if best_cat is not None and not is_tie and best_score >= _OVERLAP_THRESHOLD:
        return best_cat, best_score
    return None, 0.0


def _match_existing_category(
    extension: str,
    suggested_category: str,
    profile: LibraryProfile,
    *,
    category_mappings: dict[str, str] | None = None,
    ext_index: dict[str, LibraryCategoryProfile] | None = None,
    name_index: dict[str, LibraryCategoryProfile] | None = None,
) -> tuple[LibraryCategoryProfile | None, str]:
    """按优先级匹配图书馆已有目录：记忆映射 → 扩展名画像 → 名称/语义组 → 高置信度重合 → 合并媒体兜底。"""
    # 1. 用户已记住的映射（最高优先级）
    if category_mappings and suggested_category in category_mappings:
        target_name = category_mappings[suggested_category]
        lookup = name_index or {cat.name: cat for cat in profile.categories}
        mapped_cat = lookup.get(target_name)
        if mapped_cat is not None:
            return (
                mapped_cat,
                f"按已记住的映射「{suggested_category} → {mapped_cat.name}」归档",
            )

    # 2. 扩展名画像匹配（O(1) 查表）
    ext = extension.lower()
    if ext:
        best_by_ext = (ext_index if ext_index is not None else _build_ext_index(profile)).get(ext)
        if best_by_ext is not None:
            cnt = best_by_ext.extension_counts.get(ext, 0)
            return (
                best_by_ext,
                f"匹配现有目录「{best_by_ext.name}」（内含 {cnt} 个同类 {ext} 文件）",
            )

    # 3. 剥离编号前缀后名称直接包含匹配
    clean_suggested = _strip_dir_prefix(suggested_category)
    for cat in profile.categories:
        clean_name = _strip_dir_prefix(cat.name)
        if any(m in clean_name for m in _COMBINED_MEDIA_TERMS):
            continue
        if clean_suggested in clean_name or clean_name in clean_suggested:
            return cat, f"匹配现有目录「{cat.name}」（目录名称匹配「{suggested_category}」）"

    # 4. 严格语义组匹配（视频 ≠ 音频，代码 ≠ 数据）
    keywords = _expand_semantic_keywords(suggested_category)
    suggested_group_idx = _find_semantic_group_index(suggested_category)
    for cat in profile.categories:
        clean_name = _strip_dir_prefix(cat.name)
        if any(m in clean_name for m in _COMBINED_MEDIA_TERMS):
            continue
        if any(kw.lower() in clean_name for kw in keywords):
            return cat, f"匹配现有目录「{cat.name}」（语义匹配「{suggested_category}」）"

    # 5. 高置信度字符重合兜底（宁缺毋滥）
    overlap_cat, overlap_score = _best_overlap_match(suggested_category, profile)
    if overlap_cat is not None:
        return (
            overlap_cat,
            f"匹配现有目录「{overlap_cat.name}」（名称相似度 {overlap_score:.0%}）",
        )

    # 6. 仅当不存在独立视频/音频目录时，才允许音视频合并目录兜底
    if suggested_group_idx is not None and any(
        t in ("视频", "音频") for t in _SEMANTIC_GROUPS[suggested_group_idx]
    ):
        for cat in profile.categories:
            clean_name = _strip_dir_prefix(cat.name)
            if any(m in clean_name for m in _COMBINED_MEDIA_TERMS):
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
                sub_clean = _strip_dir_prefix(sub.name)
                if any(dkw in sub_clean for dkw in dir_kws):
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
            sub_clean = _strip_dir_prefix(sub.name)
            if any(kw in sub_clean for kw in sub_kws):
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
    category_mappings: dict[str, str] | None = None,
) -> list[PlanItem]:
    """生成“图书馆归档”两级整理方案：绝不改动原有文件，缺失一级目录时暂停请示用户。"""
    output_root = validate_target_directory(scan_result.root_dir, library_profile.root_dir)
    plans: list[PlanItem] = []
    lib_hash_cache: dict[Path, str] = {}
    ext_index = _build_ext_index(library_profile)
    name_index = {cat.name: cat for cat in library_profile.categories}
    match_cache: dict[tuple[str, str], tuple[LibraryCategoryProfile | None, str]] = {}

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
        cache_key = (item.extension.lower(), suggested_cat)
        if cache_key not in match_cache:
            match_cache[cache_key] = _match_existing_category(
                item.extension,
                suggested_cat,
                library_profile,
                category_mappings=category_mappings,
                ext_index=ext_index,
                name_index=name_index,
            )
        matched_cat, match_reason = match_cache[cache_key]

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
