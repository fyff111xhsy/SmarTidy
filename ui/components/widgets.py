"""UI 可复用基础组件库。

文件作用：
- 提供统一的页面标题栏、圆角表面卡片、状态徽章与字节格式化辅助函数。
- 仅依赖 `customtkinter` 与 `ui/theme.py`，不掺杂任何业务逻辑。
"""

from __future__ import annotations

import customtkinter as ctk

from ui import theme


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
        text=f" {text} ",
        fg_color=bg,
        text_color=fg,
        corner_radius=theme.RADIUS_BADGE,
        font=ctk.CTkFont(size=11, weight="bold"),
        height=22,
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
