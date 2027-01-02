"""SmarTidy OpenAI Codex 风格视觉主题 Token 与全局 QSS 样式表。

文件作用：
- 遵循项目根目录 `DESIGN.md` 定义 Light / Dark 两套近单色极简 Codex 配色。
- 模块本身为纯 Python（导入时不创建任何 `QApplication`），保持 `ui/state.py`
  及无界面单元测试的零 GUI 依赖兼容性。
- 提供 `build_stylesheet(palette)`、`resolve_theme_mode(setting)` 与 Windows
  DWM 深色标题栏同步工具。
"""

from __future__ import annotations

import contextlib
import ctypes
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

# 兼容旧版 ui.state 引用（虚拟化列表自身不再受 40 条分页截断限制）
PREVIEW_PAGE_SIZE = 40

UI_FONT_FAMILY = "Segoe UI Variable Text"
UI_FONT_FALLBACKS = ("Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", "PingFang SC", "sans-serif")
MONO_FONT_FALLBACKS = ("Cascadia Mono", "Consolas", "Courier New", "monospace")


@dataclass(frozen=True, slots=True)
class ThemePalette:
    """Codex 风格完整主题色板（全部为精确十六进制色值）。"""

    mode: Literal["Light", "Dark"]
    # 结构中性色
    bg_canvas: str
    bg_sidebar: str
    bg_surface: str
    bg_surface_alt: str
    bg_surface_hover: str
    bg_input: str
    border: str
    border_subtle: str
    border_strong: str
    text_primary: str
    text_secondary: str
    text_muted: str
    # 主操作与导航
    accent_bg: str
    accent_hover: str
    accent_fg: str
    nav_active_bg: str
    nav_active_fg: str
    nav_hover_bg: str
    nav_idle_fg: str
    focus_ring: str
    # 语义状态：已有目录（Emerald）
    match_bg: str
    match_fg: str
    match_border: str
    match_card_bg: str
    match_pill_bg: str
    match_pill_fg: str
    # 语义状态：新建目录 / 待确认 / 低把握度（Amber）
    warn_bg: str
    warn_fg: str
    warn_border: str
    warn_pending_border: str
    warn_card_bg: str
    warn_pill_bg: str
    warn_pill_fg: str
    # 语义状态：重复文件隔离（Violet）
    dup_bg: str
    dup_fg: str
    dup_border: str
    dup_card_bg: str
    dup_pill_bg: str
    dup_pill_fg: str
    # 语义状态：AI / 在线模式 / 手动指定（Codex Blue）
    ai_bg: str
    ai_fg: str
    ai_border: str
    # 语义状态：危险 / 错误（Crimson）
    error_bg: str
    error_fg: str
    error_border: str
    # 语义状态：中性
    neutral_bg: str
    neutral_fg: str
    neutral_border: str
    # 滚动条与遮罩
    scrollbar_thumb: str
    scrollbar_thumb_hover: str
    tooltip_bg: str
    tooltip_fg: str
    selection_bg: str
    # 圆角与间距（px）
    radius_card: int = 10
    radius_row: int = 8
    radius_input: int = 8
    radius_pill_btn: int = 16
    radius_compact_btn: int = 8
    radius_badge: int = 6
    radius_dest_pill: int = 10
    radius_checkbox: int = 4


LIGHT_PALETTE = ThemePalette(
    mode="Light",
    bg_canvas="#FFFFFF",
    bg_sidebar="#F9F9F9",
    bg_surface="#FFFFFF",
    bg_surface_alt="#F7F7F8",
    bg_surface_hover="#EFEFEF",
    bg_input="#FFFFFF",
    border="#E5E5E5",
    border_subtle="#ECECEC",
    border_strong="#D4D4D8",
    text_primary="#0D0D0D",
    text_secondary="#5D5D5D",
    text_muted="#8E8E93",
    accent_bg="#0D0D0D",
    accent_hover="#262626",
    accent_fg="#FFFFFF",
    nav_active_bg="#EAEAEB",
    nav_active_fg="#0D0D0D",
    nav_hover_bg="#F1F1F2",
    nav_idle_fg="#5D5D5D",
    focus_ring="#2563EB",
    match_bg="#ECFDF5",
    match_fg="#047857",
    match_border="#A7F3D0",
    match_card_bg="#F6FDF9",
    match_pill_bg="#D1FAE5",
    match_pill_fg="#065F46",
    warn_bg="#FFFBEB",
    warn_fg="#B45309",
    warn_border="#FCD34D",
    warn_pending_border="#D97706",
    warn_card_bg="#FFFCF2",
    warn_pill_bg="#FEF3C7",
    warn_pill_fg="#92400E",
    dup_bg="#F5F3FF",
    dup_fg="#6D28D9",
    dup_border="#C4B5FD",
    dup_card_bg="#FAF8FF",
    dup_pill_bg="#EDE9FE",
    dup_pill_fg="#5B21B6",
    ai_bg="#EFF6FF",
    ai_fg="#1D4ED8",
    ai_border="#BFDBFE",
    error_bg="#FEF2F2",
    error_fg="#B91C1C",
    error_border="#FECACA",
    neutral_bg="#F3F4F6",
    neutral_fg="#4B5563",
    neutral_border="#E5E7EB",
    scrollbar_thumb="#D4D4D8",
    scrollbar_thumb_hover="#A1A1AA",
    tooltip_bg="#18181B",
    tooltip_fg="#FAFAFA",
    selection_bg="#ECECEC",
)

DARK_PALETTE = ThemePalette(
    mode="Dark",
    bg_canvas="#0D0D0D",
    bg_sidebar="#141414",
    bg_surface="#171717",
    bg_surface_alt="#1F1F1F",
    bg_surface_hover="#2A2A2A",
    bg_input="#141414",
    border="#262626",
    border_subtle="#1F1F1F",
    border_strong="#3A3A3A",
    text_primary="#F3F3F3",
    text_secondary="#A1A1AA",
    text_muted="#71717A",
    accent_bg="#FFFFFF",
    accent_hover="#E4E4E7",
    accent_fg="#0D0D0D",
    nav_active_bg="#262626",
    nav_active_fg="#FFFFFF",
    nav_hover_bg="#1E1E1E",
    nav_idle_fg="#A1A1AA",
    focus_ring="#60A5FA",
    match_bg="#0D281E",
    match_fg="#34D399",
    match_border="#1F513E",
    match_card_bg="#101D18",
    match_pill_bg="#133A2B",
    match_pill_fg="#6EE7B7",
    warn_bg="#2E210A",
    warn_fg="#FBBF24",
    warn_border="#6B4C18",
    warn_pending_border="#D97706",
    warn_card_bg="#1E1911",
    warn_pill_bg="#3A2B11",
    warn_pill_fg="#FCD34D",
    dup_bg="#21183A",
    dup_fg="#A78BFA",
    dup_border="#4C3B82",
    dup_card_bg="#1A1626",
    dup_pill_bg="#2D224D",
    dup_pill_fg="#C4B5FD",
    ai_bg="#142038",
    ai_fg="#60A5FA",
    ai_border="#243C69",
    error_bg="#331517",
    error_fg="#F87171",
    error_border="#63262A",
    neutral_bg="#232325",
    neutral_fg="#D4D4D8",
    neutral_border="#343438",
    scrollbar_thumb="#3F3F46",
    scrollbar_thumb_hover="#52525B",
    tooltip_bg="#27272A",
    tooltip_fg="#F4F4F5",
    selection_bg="#222224",
)


def get_palette(mode: str) -> ThemePalette:
    """按解析后的亮/暗模式返回对应主题色板。"""
    return DARK_PALETTE if mode == "Dark" else LIGHT_PALETTE


def resolve_theme_mode(setting_mode: str) -> Literal["Light", "Dark"]:
    """将 `System | Light | Dark` 解析为具体的 `Light | Dark` 模式。"""
    if setting_mode == "Dark":
        return "Dark"
    if setting_mode == "Light":
        return "Light"
    with contextlib.suppress(Exception):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication

        app = QGuiApplication.instance()
        if app is not None:
            scheme = app.styleHints().colorScheme()
            if scheme == Qt.ColorScheme.Dark:
                return "Dark"
            if scheme == Qt.ColorScheme.Light:
                return "Light"
    with contextlib.suppress(Exception):
        import darkdetect

        if darkdetect.isDark():
            return "Dark"
    return "Light"


def _ensure_qss_icons(p: ThemePalette) -> tuple[str, str]:
    """用 QPainter 动态生成高清勾选与下拉箭头 PNG（零 QtSvg 依赖，兼容打包）。"""
    try:
        from PySide6.QtCore import QPointF, Qt
        from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen, QPixmap
    except ImportError:
        return "", ""

    if QGuiApplication.instance() is None:
        return "", ""

    icon_dir = Path(tempfile.gettempdir()) / "smartidy_qt_icons"
    tag = p.mode.lower()
    check_path = icon_dir / f"check_{tag}.png"
    arrow_path = icon_dir / f"chevron_down_{tag}.png"

    try:
        icon_dir.mkdir(parents=True, exist_ok=True)
        if not check_path.exists() or check_path.stat().st_size == 0:
            pm = QPixmap(32, 32)
            pm.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pm)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            pen = QPen(QColor(p.accent_fg), 4.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawPolyline([QPointF(7.5, 16.5), QPointF(13.5, 22.5), QPointF(24.5, 10.0)])
            painter.end()
            pm.save(str(check_path), "PNG")

        if not arrow_path.exists() or arrow_path.stat().st_size == 0:
            pm = QPixmap(24, 24)
            pm.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pm)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            pen = QPen(QColor(p.text_secondary), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawPolyline([QPointF(6.5, 9.0), QPointF(12.0, 15.0), QPointF(17.5, 9.0)])
            painter.end()
            pm.save(str(arrow_path), "PNG")
    except OSError:
        return "", ""

    return check_path.as_posix(), arrow_path.as_posix()


def build_stylesheet(p: ThemePalette) -> str:
    """生成完整且克制的 OpenAI Codex 风格全局 Qt QSS 样式表。"""
    check_icon, arrow_icon = _ensure_qss_icons(p)
    check_image_rule = f'image: url("{check_icon}");' if check_icon else ""
    arrow_image_rule = f'image: url("{arrow_icon}");' if arrow_icon else ""
    font_stack = ", ".join(f'"{name}"' for name in UI_FONT_FALLBACKS)

    return f"""
/* ---------- 全局基础 ---------- */
QMainWindow, QDialog {{
    background-color: {p.bg_canvas};
    color: {p.text_primary};
}}
QWidget {{
    font-family: {font_stack};
    font-size: 13px;
    color: {p.text_primary};
}}
QLabel {{
    background-color: transparent;
    border: none;
}}
QLabel[textRole="secondary"] {{
    color: {p.text_secondary};
}}
QLabel[textRole="muted"] {{
    color: {p.text_muted};
}}
QToolTip {{
    background-color: {p.tooltip_bg};
    color: {p.tooltip_fg};
    border: 1px solid {p.border_strong};
    border-radius: 6px;
    padding: 5px 8px;
    font-size: 12px;
}}

/* ---------- 左侧分栏导航 ---------- */
QFrame#Sidebar {{
    background-color: {p.bg_sidebar};
    border: none;
    border-right: 1px solid {p.border};
}}
QFrame#BrandMark {{
    background-color: {p.accent_bg};
    border: none;
    border-radius: 7px;
}}
QLabel#BrandGlyph {{
    color: {p.accent_fg};
    font-size: 12px;
    font-weight: 700;
}}
QLabel#BrandTitle {{
    color: {p.text_primary};
    font-size: 16px;
    font-weight: 600;
}}
QLabel#BrandSubtitle {{
    color: {p.text_muted};
    font-size: 11px;
}}
QFrame#SidebarDivider {{
    background-color: {p.border_subtle};
    max-height: 1px;
    min-height: 1px;
    border: none;
}}
QPushButton[role="nav"] {{
    background-color: transparent;
    color: {p.nav_idle_fg};
    border: none;
    border-radius: 8px;
    padding: 0 12px;
    min-height: 36px;
    text-align: left;
    font-size: 13px;
    font-weight: 500;
}}
QPushButton[role="nav"]:hover {{
    background-color: {p.nav_hover_bg};
    color: {p.text_primary};
}}
QPushButton[role="nav"][active="true"] {{
    background-color: {p.nav_active_bg};
    color: {p.nav_active_fg};
    font-weight: 600;
}}

/* ---------- 卡片与通知条 ---------- */
QFrame[role="card"] {{
    background-color: {p.bg_surface};
    border: 1px solid {p.border};
    border-radius: {p.radius_card}px;
}}
QFrame[role="cardAlt"] {{
    background-color: {p.bg_surface_alt};
    border: 1px solid {p.border_subtle};
    border-radius: {p.radius_row}px;
}}
QFrame[role="batchCard"] {{
    background-color: {p.bg_surface};
    border: 1px solid {p.border};
    border-radius: {p.radius_row}px;
}}
QFrame[role="batchCard"]:hover {{
    border-color: {p.border_strong};
}}
QFrame[role="noticeBar"] {{
    background-color: {p.bg_surface_alt};
    border: 1px solid {p.border_subtle};
    border-radius: {p.radius_row}px;
}}
QFrame[role="approvalBar"] {{
    background-color: {p.warn_card_bg};
    border: 1px solid {p.warn_pending_border};
    border-radius: {p.radius_row}px;
}}
QFrame#LegendDivider {{
    background-color: {p.border_subtle};
    max-height: 1px;
    min-height: 1px;
    border: none;
}}

/* ---------- 徽章（BadgeLabel 动态属性） ---------- */
QLabel[badgeTone="neutral"] {{
    background-color: {p.neutral_bg};
    color: {p.neutral_fg};
    border: 1px solid {p.neutral_border};
    border-radius: {p.radius_badge}px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}
QLabel[badgeTone="match"] {{
    background-color: {p.match_bg};
    color: {p.match_fg};
    border: 1px solid {p.match_border};
    border-radius: {p.radius_badge}px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}
QLabel[badgeTone="warn"] {{
    background-color: {p.warn_bg};
    color: {p.warn_fg};
    border: 1px solid {p.warn_border};
    border-radius: {p.radius_badge}px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}
QLabel[badgeTone="dup"] {{
    background-color: {p.dup_bg};
    color: {p.dup_fg};
    border: 1px solid {p.dup_border};
    border-radius: {p.radius_badge}px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}
QLabel[badgeTone="ai"] {{
    background-color: {p.ai_bg};
    color: {p.ai_fg};
    border: 1px solid {p.ai_border};
    border-radius: {p.radius_badge}px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}
QLabel[badgeTone="error"] {{
    background-color: {p.error_bg};
    color: {p.error_fg};
    border: 1px solid {p.error_border};
    border-radius: {p.radius_badge}px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
}}

/* ---------- 按钮层级 ---------- */
QPushButton {{
    border-radius: {p.radius_compact_btn}px;
    padding: 0 12px;
    min-height: 30px;
    font-size: 12.5px;
    font-weight: 500;
    background-color: {p.bg_surface_alt};
    color: {p.text_primary};
    border: 1px solid {p.border};
}}
QPushButton:hover {{
    background-color: {p.bg_surface_hover};
}}
QPushButton:disabled {{
    color: {p.text_muted};
    background-color: {p.bg_surface_alt};
    border-color: {p.border_subtle};
}}

QPushButton[role="primary"] {{
    background-color: {p.accent_bg};
    color: {p.accent_fg};
    border: 1px solid {p.accent_bg};
    border-radius: {p.radius_pill_btn}px;
    padding: 0 18px;
    min-height: 32px;
    font-weight: 600;
}}
QPushButton[role="primary"]:hover {{
    background-color: {p.accent_hover};
    border-color: {p.accent_hover};
}}
QPushButton[role="primary"]:disabled {{
    background-color: {p.border};
    border-color: {p.border};
    color: {p.text_muted};
}}

QPushButton[role="secondary"] {{
    background-color: {p.bg_surface};
    color: {p.text_primary};
    border: 1px solid {p.border};
    border-radius: {p.radius_pill_btn}px;
    padding: 0 14px;
    min-height: 32px;
    font-weight: 500;
}}
QPushButton[role="secondary"]:hover {{
    background-color: {p.bg_surface_alt};
    border-color: {p.border_strong};
}}

QPushButton[role="tonal"] {{
    background-color: {p.bg_surface_alt};
    color: {p.text_primary};
    border: 1px solid {p.border};
    border-radius: {p.radius_pill_btn}px;
    padding: 0 14px;
    min-height: 32px;
    font-weight: 600;
}}
QPushButton[role="tonal"]:hover {{
    background-color: {p.bg_surface_hover};
    border-color: {p.border_strong};
}}

QPushButton[role="ghost"] {{
    background-color: transparent;
    color: {p.text_secondary};
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 0 10px;
    min-height: 28px;
}}
QPushButton[role="ghost"]:hover {{
    background-color: {p.bg_surface_hover};
    color: {p.text_primary};
}}

QPushButton[role="compact"] {{
    background-color: {p.bg_surface};
    color: {p.text_primary};
    border: 1px solid {p.border};
    border-radius: 7px;
    padding: 0 10px;
    min-height: 28px;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton[role="compact"]:hover {{
    background-color: {p.bg_surface_alt};
    border-color: {p.border_strong};
}}

QPushButton[role="danger"] {{
    background-color: {p.error_bg};
    color: {p.error_fg};
    border: 1px solid {p.error_border};
    border-radius: 7px;
    padding: 0 12px;
    min-height: 28px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton[role="danger"]:hover {{
    border-color: {p.error_fg};
}}
QPushButton[role="danger"]:disabled {{
    background-color: {p.bg_surface_alt};
    color: {p.text_muted};
    border-color: {p.border};
}}

QPushButton[role="dangerGhost"] {{
    background-color: transparent;
    color: {p.text_secondary};
    border: 1px solid {p.border};
    border-radius: 7px;
    padding: 0 10px;
    min-height: 28px;
    font-size: 12px;
}}
QPushButton[role="dangerGhost"]:hover {{
    background-color: {p.error_bg};
    color: {p.error_fg};
    border-color: {p.error_border};
}}

QPushButton[role="warnSolid"] {{
    background-color: {p.warn_fg};
    color: #FFFFFF;
    border: 1px solid {p.warn_fg};
    border-radius: 7px;
    padding: 0 12px;
    min-height: 28px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton[role="warnSolid"]:hover {{
    background-color: #92400E;
    border-color: #92400E;
}}

QPushButton[role="warnOutline"] {{
    background-color: transparent;
    color: {p.warn_pill_fg};
    border: 1px solid {p.warn_border};
    border-radius: 7px;
    padding: 0 10px;
    min-height: 28px;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton[role="warnOutline"]:hover {{
    background-color: {p.warn_pill_bg};
}}

/* ---------- 筛选胶囊与预设卡片 ---------- */
QPushButton[role="filter"] {{
    background-color: {p.bg_surface};
    color: {p.text_secondary};
    border: 1px solid {p.border};
    border-radius: 14px;
    padding: 0 10px;
    min-height: 28px;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton[role="filter"]:hover {{
    background-color: {p.bg_surface_alt};
    color: {p.text_primary};
}}
QPushButton[role="filter"][active="true"] {{
    background-color: {p.accent_bg};
    color: {p.accent_fg};
    border-color: {p.accent_bg};
    font-weight: 600;
}}

QPushButton[role="profileTile"] {{
    background-color: {p.bg_surface_alt};
    color: {p.text_secondary};
    border: 1px solid {p.border};
    border-radius: 8px;
    padding: 0 12px;
    min-height: 36px;
    font-size: 12.5px;
    font-weight: 500;
}}
QPushButton[role="profileTile"]:hover {{
    background-color: {p.bg_surface_hover};
    color: {p.text_primary};
}}
QPushButton[role="profileTile"][active="true"] {{
    background-color: {p.accent_bg};
    color: {p.accent_fg};
    border-color: {p.accent_bg};
    font-weight: 600;
}}

/* ---------- 分段选择器 ---------- */
QFrame#SegmentGroup {{
    background-color: {p.bg_surface_alt};
    border: 1px solid {p.border_subtle};
    border-radius: 9px;
}}
QPushButton[role="segment"] {{
    background-color: transparent;
    color: {p.text_secondary};
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 0 12px;
    min-height: 26px;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton[role="segment"]:hover {{
    color: {p.text_primary};
}}
QPushButton[role="segment"][active="true"] {{
    background-color: {p.bg_surface};
    color: {p.text_primary};
    border: 1px solid {p.border};
    font-weight: 600;
}}

/* ---------- 输入框与下拉框 ---------- */
QLineEdit {{
    background-color: {p.bg_input};
    color: {p.text_primary};
    border: 1px solid {p.border};
    border-radius: {p.radius_input}px;
    padding: 0 10px;
    min-height: 32px;
    font-size: 12.5px;
    selection-background-color: {p.focus_ring};
    selection-color: #FFFFFF;
}}
QLineEdit:hover {{
    border-color: {p.border_strong};
}}
QLineEdit:focus {{
    border: 1.5px solid {p.focus_ring};
}}
QLineEdit:disabled {{
    background-color: {p.bg_surface_alt};
    color: {p.text_muted};
}}

QComboBox {{
    background-color: {p.bg_input};
    color: {p.text_primary};
    border: 1px solid {p.border};
    border-radius: {p.radius_input}px;
    padding: 0 28px 0 10px;
    min-height: 32px;
    font-size: 12.5px;
}}
QComboBox:hover {{
    border-color: {p.border_strong};
}}
QComboBox:focus {{
    border: 1.5px solid {p.focus_ring};
}}
QComboBox:disabled {{
    background-color: {p.bg_surface_alt};
    color: {p.text_muted};
}}
QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 24px;
    border: none;
    background: transparent;
}}
QComboBox::down-arrow {{
    {arrow_image_rule}
    width: 12px;
    height: 12px;
}}
QComboBox QAbstractItemView {{
    background-color: {p.bg_surface};
    color: {p.text_primary};
    border: 1px solid {p.border_strong};
    border-radius: 8px;
    padding: 4px;
    outline: none;
    selection-background-color: {p.bg_surface_hover};
    selection-color: {p.text_primary};
}}
QComboBox QAbstractItemView::item {{
    min-height: 28px;
    padding: 2px 8px;
    border-radius: 5px;
}}

/* ---------- 复选框 ---------- */
QCheckBox {{
    spacing: 8px;
    font-size: 12.5px;
    color: {p.text_primary};
}}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: {p.radius_checkbox}px;
    border: 1.5px solid {p.border_strong};
    background-color: {p.bg_input};
}}
QCheckBox::indicator:hover {{
    border-color: {p.text_primary};
}}
QCheckBox::indicator:checked {{
    background-color: {p.accent_bg};
    border-color: {p.accent_bg};
    {check_image_rule}
}}
QCheckBox:disabled {{
    color: {p.text_muted};
}}

/* ---------- 进度条 ---------- */
QProgressBar {{
    background-color: {p.bg_surface_alt};
    border: none;
    border-radius: 3px;
    min-height: 6px;
    max-height: 6px;
    text-align: center;
}}
QProgressBar::chunk {{
    background-color: {p.accent_bg};
    border-radius: 3px;
}}

/* ---------- 滚动区与列表 ---------- */
QScrollArea, QListView, QWidget#ScrollViewport, QWidget#ScrollContent {{
    background-color: transparent;
    border: none;
    outline: none;
}}
QListView::item {{
    border: none;
    padding: 0;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px 0;
}}
QScrollBar::handle:vertical {{
    background-color: {p.scrollbar_thumb};
    border-radius: 4px;
    min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{
    background-color: {p.scrollbar_thumb_hover};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
    background: transparent;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 8px;
    margin: 0 2px;
}}
QScrollBar::handle:horizontal {{
    background-color: {p.scrollbar_thumb};
    border-radius: 4px;
    min-width: 28px;
}}
QScrollBar::handle:horizontal:hover {{
    background-color: {p.scrollbar_thumb_hover};
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0;
    background: transparent;
}}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: transparent;
}}

/* ---------- 弹窗消息框 ---------- */
QMessageBox {{
    background-color: {p.bg_surface};
}}
QMessageBox QLabel {{
    color: {p.text_primary};
    font-size: 13px;
}}
"""


def apply_windows_titlebar_theme(hwnd: int, dark: bool) -> None:
    """在 Windows 10/11 上同步原生窗口标题栏为深色或浅色模式（安全失败）。"""
    if sys.platform != "win32" or not hwnd:
        return
    with contextlib.suppress(Exception):
        dwmapi = ctypes.windll.dwmapi
        value = ctypes.c_int(1 if dark else 0)
        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20（老版本 Win10 兼容 19）
        hr = dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd),
            20,
            ctypes.byref(value),
            ctypes.sizeof(value),
        )
        if hr != 0:
            dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                19,
                ctypes.byref(value),
                ctypes.sizeof(value),
            )
