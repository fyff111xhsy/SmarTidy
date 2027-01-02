"""UI 可复用 Codex 风格 Qt 组件库与中文显示映射。

文件作用：
- 保留全部英文枚举值与中文显示标签的双向映射，确保各视图文案统一。
- 提供 `open_in_file_manager`、`format_size`、`SurfaceCard`、`BadgeLabel`、
  `SegmentedControl`、`ThemeToggleSwitch`、`build_page_header`、`make_scroll_area`
  以及统一的 UI / 等宽字体构造函数。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ui.theme import MONO_FONT_FALLBACKS, UI_FONT_FALLBACKS, ThemePalette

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


def ui_font(point_size: float = 10.0, *, bold: bool = False, semibold: bool = False) -> QFont:
    """构造跨中英文清晰锐利的界面无衬线字体。"""
    font = QFont()
    font.setFamilies(list(UI_FONT_FALLBACKS))
    font.setPointSizeF(point_size)
    if bold:
        font.setWeight(QFont.Weight.Bold)
    elif semibold:
        font.setWeight(QFont.Weight.DemiBold)
    else:
        font.setWeight(QFont.Weight.Normal)
    return font


def mono_font(point_size: float = 9.5, *, bold: bool = False) -> QFont:
    """构造用于路径、扩展名、文件大小与计数数字的等宽字体。"""
    font = QFont()
    font.setFamilies(list(MONO_FONT_FALLBACKS))
    font.setPointSizeF(point_size)
    font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    return font


def repolish(widget: QWidget) -> None:
    """动态属性变更后刷新控件的 QSS 匹配样式。"""
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


def set_button_role(btn: QPushButton, role: str, *, active: bool | None = None) -> QPushButton:
    """设置按钮的 Codex 语义角色属性并按需切换 active 状态。"""
    btn.setProperty("role", role)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    if active is not None:
        btn.setProperty("active", "true" if active else "false")
    repolish(btn)
    return btn


class SurfaceCard(QFrame):
    """平层细描边的 Codex 卡片容器。"""

    def __init__(self, parent: QWidget | None = None, *, alt: bool = False, role: str | None = None) -> None:
        super().__init__(parent)
        self.setProperty("role", role or ("cardAlt" if alt else "card"))


class BadgeLabel(QLabel):
    """随主题动态属性自动刷新的圆角状态徽章。"""

    def __init__(self, text: str, tone: str = "neutral", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.set_tone(text, tone)

    def set_tone(self, text: str, tone: str = "neutral") -> None:
        self.setText(text)
        self.setProperty("badgeTone", tone)
        repolish(self)


class SegmentedControl(QFrame):
    """Codex 风格胶囊分段选择器。"""

    changed = Signal(str)

    def __init__(
        self,
        options: list[tuple[str, str]],
        initial_key: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("SegmentGroup")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._buttons: dict[str, QPushButton] = {}
        self._value = initial_key if initial_key is not None else (options[0][0] if options else "")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(2)

        for key, label in options:
            btn = QPushButton(label, self)
            btn.setProperty("role", "segment")
            btn.setProperty("active", "true" if key == self._value else "false")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(lambda _checked=False, k=key: self._on_clicked(k))
            layout.addWidget(btn)
            self._buttons[key] = btn

    def _on_clicked(self, key: str) -> None:
        if key == self._value:
            return
        self.set_value(key)
        self.changed.emit(key)

    def value(self) -> str:
        return self._value

    def set_value(self, key: str) -> None:
        if key not in self._buttons:
            return
        self._value = key
        for name, btn in self._buttons.items():
            btn.setProperty("active", "true" if name == key else "false")
            repolish(btn)


class ThemeToggleSwitch(QWidget):
    """侧栏底部极简胶囊切换开关（用于切换深/浅色外观）。"""

    toggled = Signal(bool)

    def __init__(self, label: str = "深色模式", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._checked = False
        self._palette: ThemePalette | None = None
        self._label = QLabel(label, self)
        self._label.setFont(ui_font(9.5))
        self._switch = _PillSwitch(self)
        self._switch.toggled.connect(self._on_inner_toggled)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 0, 2, 0)
        layout.setSpacing(8)
        layout.addWidget(self._label)
        layout.addStretch(1)
        layout.addWidget(self._switch)

    def _on_inner_toggled(self, checked: bool) -> None:
        self._checked = checked
        self.toggled.emit(checked)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool) -> None:
        self._checked = checked
        self._switch.set_checked(checked)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._label.setStyleSheet(f"color: {palette.text_secondary};")
        self._switch.apply_theme(palette)


class _PillSwitch(QWidget):
    toggled = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._checked = False
        self._track_off = "#D4D4D8"
        self._track_on = "#0D0D0D"
        self._knob_off = "#FFFFFF"
        self._knob_on = "#FFFFFF"
        self.setFixedSize(36, 20)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def sizeHint(self) -> QSize:
        return QSize(36, 20)

    def set_checked(self, checked: bool) -> None:
        if self._checked != checked:
            self._checked = checked
            self.update()

    def apply_theme(self, palette: ThemePalette) -> None:
        self._track_off = palette.border_strong
        self._track_on = palette.accent_bg
        self._knob_off = palette.bg_surface
        self._knob_on = palette.accent_fg
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._checked = not self._checked
            self.update()
            self.toggled.emit(self._checked)
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track_color = QColor(self._track_on if self._checked else self._track_off)
        knob_color = QColor(self._knob_on if self._checked else self._knob_off)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track_color)
        painter.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 10, 10)
        knob_x = self.width() - 17 if self._checked else 3
        painter.setBrush(knob_color)
        painter.drawEllipse(QRectF(knob_x, 3, 14, 14))
        painter.end()


def build_page_header(
    title: str,
    subtitle: str = "",
    *,
    right_widget: QWidget | None = None,
    parent: QWidget | None = None,
) -> QWidget:
    """构建简洁现代的 Codex 页面标题栏。"""
    container = QWidget(parent)
    row = QHBoxLayout(container)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(12)

    text_col = QVBoxLayout()
    text_col.setContentsMargins(0, 0, 0, 0)
    text_col.setSpacing(3)

    title_lbl = QLabel(title, container)
    title_lbl.setFont(ui_font(16, semibold=True))
    text_col.addWidget(title_lbl)

    if subtitle:
        sub_lbl = QLabel(subtitle, container)
        sub_lbl.setFont(ui_font(9.5))
        sub_lbl.setProperty("textRole", "secondary")
        sub_lbl.setWordWrap(True)
        text_col.addWidget(sub_lbl)

    row.addLayout(text_col, 1)
    if right_widget is not None:
        row.addWidget(right_widget, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    return container


class ElidedLabel(QLabel):
    """自动按可用宽度省略长路径/长文案的单行标签，避免撑宽父卡片或遮挡按钮。"""

    def __init__(
        self,
        text: str = "",
        *,
        mode: Qt.TextElideMode = Qt.TextElideMode.ElideMiddle,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._full_text = text
        self._elide_mode = mode
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(40)
        self.setToolTip(text)
        self._apply_elide()

    def full_text(self) -> str:
        return self._full_text

    def setText(self, text: str) -> None:
        self._full_text = text
        self.setToolTip(text)
        self._apply_elide()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._apply_elide()

    def _apply_elide(self) -> None:
        avail = max(16, self.width())
        fm = QFontMetrics(self.font())
        super().setText(fm.elidedText(self._full_text, self._elide_mode, avail))


def make_scroll_area(content: QWidget, parent: QWidget | None = None) -> QScrollArea:
    """创建无边框、透明底色的自适应平滑滚动容器（使用 objectName 避免子控件样式被覆盖）。"""
    scroll = QScrollArea(parent)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.viewport().setObjectName("ScrollViewport")
    content.setObjectName("ScrollContent")
    scroll.setWidget(content)
    return scroll
