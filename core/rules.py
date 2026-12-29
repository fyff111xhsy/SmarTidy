"""本地规则分类引擎与目标目录安全校验模块（支持一级、二级细分与特例文件名）。

文件作用：
- 完全离线地根据文件扩展名、特例文件名（如 Dockerfile、Makefile、.gitignore）与修改月份生成整理建议。
- 支持 `type`（一级分类）/ `type_sub`（最多二级细分）/ `month`（年月）/ `hybrid`（类型+年月）四种模式。
- 提供 `validate_target_directory()` 防止用户把输出目录选在源目录内部导致递归循环移动。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Literal

from core.config import (
    DEFAULT_CATEGORIES,
    DUPLICATE_QUARANTINE_DIR,
    OTHER_CATEGORY,
    SPECIAL_FILENAMES,
)
from core.models import FileItem, PlanItem, ScanResult

OrganizeMode = Literal["type", "type_sub", "month", "hybrid"]

# 二级客观格式细分表（防三四级过拟合；压缩包/安装包/字体/其他保持一级）
_SUBCATEGORY_BY_EXT: dict[str, str] = {
    # 文档
    ".pdf": "PDF文档",
    ".doc": "Word文档",
    ".docx": "Word文档",
    ".wps": "Word文档",
    ".odt": "Word文档",
    ".pages": "Word文档",
    ".rtf": "Word文档",
    ".xls": "表格数据",
    ".xlsx": "表格数据",
    ".et": "表格数据",
    ".ods": "表格数据",
    ".csv": "表格数据",
    ".tsv": "表格数据",
    ".numbers": "表格数据",
    ".ppt": "演示PPT",
    ".pptx": "演示PPT",
    ".dps": "演示PPT",
    ".key": "演示PPT",
    ".odp": "演示PPT",
    ".txt": "文本与笔记",
    ".md": "文本与笔记",
    ".rst": "文本与笔记",
    ".xmind": "文本与笔记",
    ".ofd": "PDF文档",
    ".epub": "电子书与文献",
    ".mobi": "电子书与文献",
    ".azw3": "电子书与文献",
    ".caj": "电子书与文献",
    ".nh": "电子书与文献",
    ".kdh": "电子书与文献",
    ".tex": "电子书与文献",
    ".bib": "电子书与文献",
    ".ris": "电子书与文献",
    # 图片
    ".jpg": "常规图片",
    ".jpeg": "常规图片",
    ".png": "常规图片",
    ".gif": "常规图片",
    ".bmp": "常规图片",
    ".webp": "常规图片",
    ".heic": "常规图片",
    ".heif": "常规图片",
    ".tif": "常规图片",
    ".tiff": "常规图片",
    ".svg": "矢量与图标",
    ".eps": "矢量与图标",
    ".ico": "矢量与图标",
    ".icns": "矢量与图标",
    ".psd": "设计源文件",
    ".psb": "设计源文件",
    ".ai": "设计源文件",
    ".indd": "设计源文件",
    ".cdr": "设计源文件",
    ".fig": "设计源文件",
    ".sketch": "设计源文件",
    ".xd": "设计源文件",
    ".kra": "设计源文件",
    ".clip": "设计源文件",
    ".raw": "相机原片",
    ".cr2": "相机原片",
    ".nef": "相机原片",
    ".arw": "相机原片",
    ".dng": "相机原片",
    # 音频
    ".flac": "无损音频",
    ".wav": "无损音频",
    ".ape": "无损音频",
    ".aiff": "无损音频",
    ".mp3": "常规音频",
    ".m4a": "常规音频",
    ".aac": "常规音频",
    ".ogg": "常规音频",
    ".wma": "常规音频",
    ".opus": "常规音频",
    ".amr": "语音与铃声",
    ".m4r": "语音与铃声",
    ".mid": "语音与铃声",
    ".midi": "语音与铃声",
    # 视频
    ".mp4": "常规视频",
    ".mkv": "常规视频",
    ".mov": "常规视频",
    ".avi": "常规视频",
    ".webm": "常规视频",
    ".m4v": "常规视频",
    ".wmv": "流媒体与旧格式",
    ".rmvb": "流媒体与旧格式",
    ".rm": "流媒体与旧格式",
    ".flv": "流媒体与旧格式",
    ".f4v": "流媒体与旧格式",
    ".mpg": "流媒体与旧格式",
    ".mpeg": "流媒体与旧格式",
    ".m2ts": "流媒体与旧格式",
    ".3gp": "流媒体与旧格式",
    # 代码
    ".py": "Python",
    ".pyw": "Python",
    ".ipynb": "Python",
    ".html": "前端网页",
    ".htm": "前端网页",
    ".css": "前端网页",
    ".scss": "前端网页",
    ".sass": "前端网页",
    ".less": "前端网页",
    ".js": "前端网页",
    ".ts": "前端网页",
    ".jsx": "前端网页",
    ".tsx": "前端网页",
    ".mjs": "前端网页",
    ".cjs": "前端网页",
    ".vue": "前端网页",
    ".svelte": "前端网页",
    ".c": "C与C++",
    ".cpp": "C与C++",
    ".cc": "C与C++",
    ".h": "C与C++",
    ".hpp": "C与C++",
    ".java": "Java与JVM",
    ".kt": "Java与JVM",
    ".scala": "Java与JVM",
    ".sh": "脚本与工程",
    ".bash": "脚本与工程",
    ".zsh": "脚本与工程",
    ".ps1": "脚本与工程",
    ".bat": "脚本与工程",
    ".cmd": "脚本与工程",
    ".go": "其他代码",
    ".rs": "其他代码",
    ".cs": "其他代码",
    ".php": "其他代码",
    ".rb": "其他代码",
    ".swift": "其他代码",
    ".r": "其他代码",
    ".m": "其他代码",
    # 数据与配置
    ".sql": "数据库与数据",
    ".db": "数据库与数据",
    ".sqlite": "数据库与数据",
    ".sqlite3": "数据库与数据",
    ".mdb": "数据库与数据",
    ".accdb": "数据库与数据",
    ".parquet": "数据库与数据",
    ".feather": "数据库与数据",
    ".arrow": "数据库与数据",
    ".dat": "数据库与数据",
    ".sav": "数据库与数据",
    ".mat": "数据库与数据",
    ".json": "配置文件",
    ".yaml": "配置文件",
    ".yml": "配置文件",
    ".toml": "配置文件",
    ".xml": "配置文件",
    ".ini": "配置文件",
    ".cfg": "配置文件",
    ".conf": "配置文件",
    ".reg": "配置文件",
    ".env": "配置文件",
    ".log": "日志与备份",
    ".tmp": "日志与备份",
    ".bak": "日志与备份",
    ".old": "日志与备份",
    ".dmp": "日志与备份",
    ".swp": "日志与备份",
}

ALL_SUBCATEGORY_NAMES: frozenset[str] = frozenset(
    set(_SUBCATEGORY_BY_EXT.values()) | {sub for _, sub in SPECIAL_FILENAMES.values()}
)

_SPECIAL_FALLBACK_HINTS: dict[str, tuple[str, ...]] = {
    "代码": ("代码", "源码", "脚本", "笔记本"),
    "数据与配置": ("数据", "配置", "日志", "数据库"),
    "文档": ("文档", "技术文档", "笔记", "作业"),
}


def classify_by_extension(
    extension: str,
    categories: dict[str, tuple[str, ...]] = DEFAULT_CATEGORIES,
) -> str:
    """根据文件扩展名返回所属分类名称。"""
    ext = extension.lower()
    for category, extensions in categories.items():
        if ext in {e.lower() for e in extensions}:
            return category
    return OTHER_CATEGORY


def classify_file(
    name: str,
    extension: str,
    categories: dict[str, tuple[str, ...]] = DEFAULT_CATEGORIES,
) -> str:
    """结合文件名特例（如 Dockerfile、.gitignore）与扩展名返回所属一级分类。"""
    lower_name = name.lower()
    ext = extension.lower()

    # 1. 优先匹配用户在画像/自定义规则中显式写出的特例文件名或扩展名
    for category, patterns in categories.items():
        lowered = {p.lower() for p in patterns}
        if lower_name in lowered or (ext and ext in lowered):
            return category

    # 2. 回退到内置特例文件名表（无扩展名或点开头配置文件）
    if lower_name in SPECIAL_FILENAMES:
        default_cat, _ = SPECIAL_FILENAMES[lower_name]
        if default_cat in categories:
            return default_cat
        for hint in _SPECIAL_FALLBACK_HINTS.get(default_cat, ()):
            for category in categories:
                if hint in category:
                    return category
        return default_cat

    return OTHER_CATEGORY


def classify_subcategory(
    name: str,
    extension: str,
    parent_category: str | None = None,
) -> str | None:
    """返回文件对应的客观二级子类名；压缩包/安装包/字体等保持一级返回 None。"""
    lower_name = name.lower()
    if lower_name in SPECIAL_FILENAMES:
        return SPECIAL_FILENAMES[lower_name][1]
    ext = extension.lower()
    if ext == ".ts" and parent_category and "视频" in parent_category:
        return "流媒体与旧格式"
    return _SUBCATEGORY_BY_EXT.get(ext)


def _build_target_path(
    root_dir: Path,
    item: FileItem,
    category: str,
    mode: OrganizeMode,
) -> Path:
    if item.is_duplicate_extra:
        return root_dir / DUPLICATE_QUARANTINE_DIR / item.name

    if mode == "type":
        return root_dir / category / item.name
    if mode == "type_sub":
        sub = classify_subcategory(item.name, item.extension, category)
        if sub:
            return root_dir / category / sub / item.name
        return root_dir / category / item.name

    month_folder = datetime.fromtimestamp(item.modified_ts).strftime("%Y-%m")
    if mode == "month":
        return root_dir / month_folder / item.name
    return root_dir / category / month_folder / item.name


def validate_target_directory(source_root: Path, target_root: Path | None) -> Path:
    """校验整理目标目录是否安全（防止目标目录嵌套在源目录内部造成循环）。"""
    src = source_root.expanduser().resolve()
    if target_root is None:
        return src
    dst = target_root.expanduser().resolve()
    if dst == src:
        return src
    try:
        dst.relative_to(src)
    except ValueError:
        return dst
    raise ValueError(f"目标存放目录不能位于源目录内部：{dst}")


def generate_rule_plan(
    scan_result: ScanResult,
    *,
    mode: OrganizeMode = "type",
    categories: dict[str, tuple[str, ...]] = DEFAULT_CATEGORIES,
    target_root: Path | None = None,
) -> list[PlanItem]:
    """根据本地规则生成待预览的整理方案（支持指定外部目标目录与二级细分）。"""
    output_root = validate_target_directory(scan_result.root_dir, target_root)
    plans: list[PlanItem] = []
    for item in scan_result.files:
        if item.is_duplicate_extra:
            target = _build_target_path(output_root, item, DUPLICATE_QUARANTINE_DIR, mode)
            plans.append(
                PlanItem(
                    source_path=item.path,
                    target_path=target,
                    size_bytes=item.size_bytes,
                    category=DUPLICATE_QUARANTINE_DIR,
                    action="quarantine_duplicate",
                    source="rule",
                    reason=f"重复文件（组 #{item.duplicate_group_id}），移入隔离区待确认",
                )
            )
            continue

        category = classify_file(item.name, item.extension, categories)
        target = _build_target_path(output_root, item, category, mode)
        if target.resolve() == item.path.resolve():
            continue

        sub = classify_subcategory(item.name, item.extension, category) if mode == "type_sub" else None
        display_cat = f"{category}/{sub}" if sub else category
        reason = (
            f"按二级细分规则归类到「{display_cat}」"
            if sub
            else f"按{mode}规则归类到「{category}」"
        )
        plans.append(
            PlanItem(
                source_path=item.path,
                target_path=target,
                size_bytes=item.size_bytes,
                category=display_cat,
                action="move",
                source="rule",
                reason=reason,
            )
        )
    return plans
