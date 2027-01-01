"""UI 可复用基础组件库与中文显示映射。

文件作用：
- 提供统一的页面标题栏、圆角表面卡片、状态徽章、字节格式化与系统文件管理器打开函数。
- 集中管理英文枚举值与中文显示标签的双向映射，确保各视图文案统一且内部逻辑保持稳定。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import customtkinter as ctk

from ui import theme

ORGANIZE_MODE_LABELS: dict[str, str] = {
    "type": "按文件类型",
    "type_sub": "按文件类型（细分）",
    "month": "按修改年月",
    "hybrid": "类型 + 年月",
}
ORGANIZE_LABEL_TO_MODE: dict[str, str] = {v: k for k, v in ORGANIZE_MODE_LABELS.items()}

APPEARANCE_LABELS: dict[str, str] = {
    "System": "跟随系统",
    "Light": "浅色",
    "Dark": "深色",
}
APPEARANCE_LABEL_TO_MODE: dict[str, str] = {v: k for k, v in APPEARANCE_LABELS.items()}

EXPORT_FORMAT_LABELS: dict[str, str] = {
    "markdown": "Markdown 报告",
    "csv": "表格 (CSV)",
    "both": "报告 + 表格",
    "none": "不自动导出",
}
EXPORT_LABEL_TO_FORMAT: dict[str, str] = {v: k for k, v in EXPORT_FORMAT_LABELS.items()}

DUPLICATE_KEEP_LABELS: dict[str, str] = {
    "oldest": "保留最早版本",
    "newest": "保留最新版本",
    "shortest_name": "保留文件名最短的",
}
DUPLICATE_LABEL_TO_KEEP: dict[str, str] = {v: k for k, v in DUPLICATE_KEEP_LABELS.items()}

CONFLICT_POLICY_LABELS: dict[str, str] = {
    "rename": "自动编号重命名（如 文件 (1)）",
    "skip": "跳过同名文件（不移动）",
}
CONFLICT_LABEL_TO_POLICY: dict[str, str] = {v: k for k, v in CONFLICT_POLICY_LABELS.items()}

PREVIEW_VIEW_LABELS: dict[str, str] = {
    "list": "列表视图",
    "grouped": "按文件夹分组",
}
PREVIEW_LABEL_TO_VIEW: dict[str, str] = {v: k for k, v in PREVIEW_VIEW_LABELS.items()}

AI_SCOPE_LABELS: dict[str, str] = {
    "off": "AI：关闭（仅按规则）",
    "smart": "AI：智能补全（仅处理难分类）",
    "full": "AI：全量智能整理",
}
AI_LABEL_TO_SCOPE: dict[str, str] = {v: k for k, v in AI_SCOPE_LABELS.items()}


def open_in_file_manager(path: Path) -> bool:
    """在系统文件管理器中打开指定目录（路径不存在或失败时返回 False）。"""
    target = path.expanduser()
    if target.is_file():
        target = target.parent
    if not target.exists():
        return False
    try:
        if sys.platform == "win32":
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
        return True
    except OSError:
        return False


def format_size(num_bytes: int) -> str:
    """将字节数格式化为易读的单位字符串。"""
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{num_bytes} B"


def make_badge(
    parent: ctk.CTkBaseClass,
    text: str,
    bg: tuple[str, str],
    fg: tuple[str, str],
) -> ctk.CTkLabel:
    """创建现代圆角状态徽章（Pill Badge）。"""
    return ctk.CTkLabel(
        parent,
        text=f"  {text}  ",
        fg_color=bg,
        text_color=fg,
        corner_radius=theme.RADIUS_BADGE,
        font=ctk.CTkFont(size=11, weight="bold"),
        height=24,
    )


def make_destination_pill(
    parent: ctk.CTkBaseClass,
    text: str,
    bg: tuple[str, str],
    fg: tuple[str, str],
) -> ctk.CTkLabel:
    """创建醒目的圆角目标目录胶囊标签（用于高亮文件将放入哪个目录）。"""
    return ctk.CTkLabel(
        parent,
        text=f"  {text}  ",
        fg_color=bg,
        text_color=fg,
        corner_radius=theme.RADIUS_PILL,
        font=ctk.CTkFont(size=12, weight="bold"),
        height=26,
    )


def build_page_header(
    parent: ctk.CTkBaseClass,
    title: str,
    subtitle: str = "",
) -> ctk.CTkFrame:
    """构建统一样式的页面顶部标题区。"""
    header = ctk.CTkFrame(parent, fg_color="transparent")
    ctk.CTkLabel(
        header,
        text=title,
        font=ctk.CTkFont(size=24, weight="bold"),
        text_color=theme.COLOR_TEXT,
    ).pack(anchor="w")
    if subtitle:
        ctk.CTkLabel(
            header,
            text=subtitle,
            font=ctk.CTkFont(size=13),
            text_color=theme.COLOR_TEXT_SECONDARY,
        ).pack(anchor="w", pady=(2, 0))
    return header


def build_surface_card(parent: ctk.CTkBaseClass) -> ctk.CTkFrame:
    """创建带细边框的现代卡片容器。"""
    return ctk.CTkFrame(
        parent,
        fg_color=theme.COLOR_SURFACE,
        corner_radius=theme.RADIUS_CARD,
        border_width=1,
        border_color=theme.COLOR_BORDER,
    )
