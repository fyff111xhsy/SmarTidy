"""页面 1：扫描与目录体检视图（虚拟化详情列表 + Codex 极简工作台风格）。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from PySide6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    QPersistentModelIndex,
    QRectF,
    QSize,
    Qt,
)
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from core.models import ScanResult
from ui.components.widgets import (
    BadgeLabel,
    SegmentedControl,
    SurfaceCard,
    build_page_header,
    format_size,
    mono_font,
    open_in_file_manager,
    set_button_role,
    ui_font,
)
from ui.theme import LIGHT_PALETTE, ThemePalette

ScanRowKind = Literal["ext", "dup_header", "dup_item", "large"]
ROLE_SCAN_ROW = Qt.ItemDataRole.UserRole + 1


@dataclass(slots=True)
class ScanDetailRow:
    kind: ScanRowKind
    label: str = ""
    meta: str = ""
    ratio: float = 0.0
    is_extra: bool = False
    rank: int = 0
    size_text: str = ""


class ScanDetailModel(QAbstractListModel):
    """扫描结果三标签页共享的虚拟化详情模型。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.rows: list[ScanDetailRow] = []

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        if parent is not None and parent.isValid():
            return 0
        return len(self.rows)

    def data(self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self.rows)):
            return None
        row = self.rows[index.row()]
        if role == ROLE_SCAN_ROW:
            return row
        if role == Qt.ItemDataRole.DisplayRole:
            return row.label
        return None

    def set_rows(self, rows: list[ScanDetailRow]) -> None:
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()


class _ScanItemDelegate(QStyledItemDelegate):
    """使用 QPainter 绘制类型分布条、重复文件组与大文件 Top 5。"""

    def __init__(self, palette: ThemePalette = LIGHT_PALETTE, parent=None) -> None:
        super().__init__(parent)
        self._p = palette
        self._font_label = ui_font(9.2, semibold=True)
        self._font_text = ui_font(9.0)
        self._font_badge = ui_font(8.0, semibold=True)
        self._font_mono = mono_font(8.8, bold=True)
        self._font_mono_dim = mono_font(8.5)

    def set_palette(self, palette: ThemePalette) -> None:
        self._p = palette

    def sizeHint(self, _option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex) -> QSize:
        row: ScanDetailRow | None = index.data(ROLE_SCAN_ROW)
        if row is None:
            return QSize(0, 38)
        if row.kind == "ext":
            return QSize(0, 38)
        if row.kind == "dup_header":
            return QSize(0, 36)
        if row.kind == "dup_item":
            return QSize(0, 34)
        return QSize(0, 56)

    @staticmethod
    def _draw_badge(painter: QPainter, x: float, y: float, h: float, text: str, font, bg: str, fg: str, border: str) -> float:
        painter.save()
        painter.setFont(font)
        fm = QFontMetrics(font)
        w = fm.horizontalAdvance(text) + 14.0
        rect = QRectF(x, y, w, h)
        painter.setPen(QPen(QColor(border), 1.0))
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(rect, 5.0, 5.0)
        painter.setPen(QColor(fg))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()
        return w

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex) -> None:
        row: ScanDetailRow | None = index.data(ROLE_SCAN_ROW)
        if row is None:
            return
        p = self._p
        rect = QRectF(option.rect)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        if row.kind == "ext":
            cy = rect.center().y()
            painter.setFont(self._font_mono)
            painter.setPen(QColor(p.text_primary))
            painter.drawText(QRectF(rect.left() + 8, rect.top(), 88, rect.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, row.label)

            painter.setFont(self._font_mono_dim)
            painter.setPen(QColor(p.text_secondary))
            count_w = 72.0
            painter.drawText(QRectF(rect.right() - count_w - 8, rect.top(), count_w, rect.height()), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, row.meta)

            bar_x = rect.left() + 104.0
            bar_w = max(40.0, rect.right() - count_w - 22.0 - bar_x)
            bar_rect = QRectF(bar_x, cy - 3.5, bar_w, 7.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(p.bg_surface_alt))
            painter.drawRoundedRect(bar_rect, 3.5, 3.5)
            fill_w = max(4.0, bar_w * max(0.0, min(1.0, row.ratio)))
            painter.setBrush(QColor(p.accent_bg))
            painter.drawRoundedRect(QRectF(bar_x, cy - 3.5, fill_w, 7.0), 3.5, 3.5)

        elif row.kind == "dup_header":
            card = QRectF(rect.left() + 4, rect.top() + 6, rect.width() - 8, rect.height() - 8)
            painter.setPen(QPen(QColor(p.dup_border), 1.0))
            painter.setBrush(QColor(p.dup_card_bg))
            painter.drawRoundedRect(card, 7.0, 7.0)
            bw = self._draw_badge(painter, card.left() + 10, card.center().y() - 10, 20, row.label, self._font_badge, p.dup_bg, p.dup_fg, p.dup_border)
            painter.setFont(self._font_text)
            painter.setPen(QColor(p.text_secondary))
            painter.drawText(QRectF(card.left() + 18 + bw, card.top(), card.width() - bw - 28, card.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, row.meta)

        elif row.kind == "dup_item":
            card = QRectF(rect.left() + 16, rect.top() + 2, rect.width() - 20, rect.height() - 4)
            painter.setPen(QPen(QColor(p.border_subtle), 1.0))
            painter.setBrush(QColor(p.bg_surface_alt))
            painter.drawRoundedRect(card, 6.0, 6.0)
            if row.is_extra:
                bw = self._draw_badge(painter, card.left() + 10, card.center().y() - 9.5, 19, "重复待整理", self._font_badge, p.warn_bg, p.warn_fg, p.warn_border)
            else:
                bw = self._draw_badge(painter, card.left() + 10, card.center().y() - 9.5, 19, "保留原件", self._font_badge, p.match_bg, p.match_fg, p.match_border)

            painter.setFont(self._font_mono_dim)
            size_w = QFontMetrics(self._font_mono_dim).horizontalAdvance(row.size_text) + 4
            painter.setPen(QColor(p.text_secondary))
            painter.drawText(QRectF(card.right() - size_w - 12, card.top(), size_w, card.height()), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, row.size_text)

            path_x = card.left() + 18 + bw
            max_path_w = max(40.0, card.right() - size_w - 22 - path_x)
            painter.setFont(self._font_text)
            elided = QFontMetrics(self._font_text).elidedText(row.label, Qt.TextElideMode.ElideMiddle, int(max_path_w))
            painter.setPen(QColor(p.text_primary))
            painter.drawText(QRectF(path_x, card.top(), max_path_w, card.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided)

        else:  # large
            card = QRectF(rect.left() + 4, rect.top() + 3, rect.width() - 8, rect.height() - 6)
            painter.setPen(QPen(QColor(p.border), 1.0))
            painter.setBrush(QColor(p.bg_surface_alt))
            painter.drawRoundedRect(card, 8.0, 8.0)

            bw = self._draw_badge(painter, card.left() + 12, card.center().y() - 10.5, 21, f"#{row.rank}", self._font_mono, p.ai_bg, p.ai_fg, p.ai_border)
            painter.setFont(self._font_mono)
            size_w = QFontMetrics(self._font_mono).horizontalAdvance(row.size_text) + 6
            painter.setPen(QColor(p.text_primary))
            painter.drawText(QRectF(card.right() - size_w - 14, card.top(), size_w, card.height()), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, row.size_text)

            text_x = card.left() + 22 + bw
            avail_w = max(40.0, card.right() - size_w - 28 - text_x)
            painter.setFont(self._font_label)
            elided = QFontMetrics(self._font_label).elidedText(row.label, Qt.TextElideMode.ElideMiddle, int(avail_w))
            painter.setPen(QColor(p.text_primary))
            painter.drawText(QRectF(text_x, card.top() + 8, avail_w, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided)

            bar_rect = QRectF(text_x, card.top() + 31, avail_w, 6.5)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(p.border))
            painter.drawRoundedRect(bar_rect, 3.2, 3.2)
            fill_w = max(4.0, avail_w * max(0.0, min(1.0, row.ratio)))
            painter.setBrush(QColor(p.accent_bg))
            painter.drawRoundedRect(QRectF(text_x, card.top() + 31, fill_w, 6.5), 3.2, 3.2)

        painter.restore()


class ScanView(QWidget):
    """扫描与目录体检看板页。"""

    def __init__(
        self,
        *,
        on_start_scan: Callable[[Path], None],
        on_goto_preview: Callable[[], None],
        initial_dir: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._on_start_scan = on_start_scan
        self._on_goto_preview = on_goto_preview
        self._last_result: ScanResult | None = None
        self._active_tab = "ext"
        self._palette: ThemePalette = LIGHT_PALETTE

        self._model = ScanDetailModel(self)
        self._delegate = _ScanItemDelegate(self._palette, self)
        self._build_ui(initial_dir)

    def _build_ui(self, initial_dir: str) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)

        root.addWidget(
            build_page_header(
                "扫描与体检",
                "先快速分析文件夹里的文件类型、重复文件和大文件，不会改动任何文件。",
            )
        )

        # 路径选择卡片
        picker_card = SurfaceCard()
        picker_row = QHBoxLayout(picker_card)
        picker_row.setContentsMargins(14, 12, 14, 12)
        picker_row.setSpacing(8)

        self.dir_entry = QLineEdit()
        self.dir_entry.setMinimumHeight(34)
        self.dir_entry.setPlaceholderText("选择要整理的文件夹（例如：下载、桌面或任意资料夹）...")
        if initial_dir:
            self.dir_entry.setText(initial_dir)
        picker_row.addWidget(self.dir_entry, 1)

        choose_btn = set_button_role(QPushButton("选择文件夹"), "secondary")
        choose_btn.clicked.connect(self._choose_dir)
        picker_row.addWidget(choose_btn)

        open_btn = set_button_role(QPushButton("打开文件夹"), "compact")
        open_btn.setMinimumHeight(32)
        open_btn.clicked.connect(self._open_current_dir)
        picker_row.addWidget(open_btn)

        self.scan_btn = set_button_role(QPushButton("开始扫描"), "primary")
        self.scan_btn.clicked.connect(self._trigger_scan)
        picker_row.addWidget(self.scan_btn)
        root.addWidget(picker_card)

        # 4 张扁平 KPI 指标卡
        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(10)
        self.kpi_labels: dict[str, QLabel] = {}
        for key, title in (
            ("files", "文件总数"),
            ("size", "总占用空间"),
            ("dup_groups", "重复文件组"),
            ("reclaim", "重复可省空间"),
        ):
            card = SurfaceCard()
            col = QVBoxLayout(card)
            col.setContentsMargins(16, 14, 16, 14)
            col.setSpacing(4)
            t_lbl = QLabel(title)
            t_lbl.setFont(ui_font(9.0))
            t_lbl.setProperty("textRole", "secondary")
            col.addWidget(t_lbl)
            val_lbl = QLabel("—")
            val_lbl.setFont(mono_font(16.5, bold=True))
            col.addWidget(val_lbl)
            self.kpi_labels[key] = val_lbl
            kpi_row.addWidget(card, 1)
        root.addLayout(kpi_row)

        # 详情卡片
        detail_card = SurfaceCard()
        detail_layout = QVBoxLayout(detail_card)
        detail_layout.setContentsMargins(14, 12, 14, 12)
        detail_layout.setSpacing(10)

        head_row = QHBoxLayout()
        head_row.setSpacing(10)
        self.tab_selector = SegmentedControl(
            [("ext", "类型分布"), ("dup", "重复文件组"), ("large", "大文件 Top 5")],
            initial_key="ext",
        )
        self.tab_selector.changed.connect(self._on_tab_change)
        head_row.addWidget(self.tab_selector)
        head_row.addStretch(1)

        self.error_badge = BadgeLabel("", "error")
        self.error_badge.hide()
        head_row.addWidget(self.error_badge)

        goto_btn = set_button_role(QPushButton("去生成整理方案 →"), "tonal")
        goto_btn.clicked.connect(self._on_goto_preview)
        head_row.addWidget(goto_btn)
        detail_layout.addLayout(head_row)

        divider = QFrame()
        divider.setObjectName("LegendDivider")
        detail_layout.addWidget(divider)

        self.detail_stack = QStackedWidget()
        self.empty_label = QLabel("还没有扫描文件夹。点击上方「选择文件夹」开始分析。")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setFont(ui_font(10.0))
        self.empty_label.setProperty("textRole", "secondary")
        self.empty_label.setWordWrap(True)
        self.detail_stack.addWidget(self.empty_label)

        self.detail_list = QListView()
        self.detail_list.setModel(self._model)
        self.detail_list.setItemDelegate(self._delegate)
        self.detail_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.detail_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.detail_list.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.detail_list.setResizeMode(QListView.ResizeMode.Adjust)
        self.detail_stack.addWidget(self.detail_list)

        detail_layout.addWidget(self.detail_stack, 1)
        root.addWidget(detail_card, 1)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._delegate.set_palette(palette)
        self.detail_list.viewport().update()

    def _choose_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "选择要整理的文件夹")
        if chosen:
            self.dir_entry.setText(chosen)

    def _open_current_dir(self) -> None:
        raw_path = self.dir_entry.text().strip()
        if not raw_path:
            QMessageBox.warning(self, "提示", "请先选择一个文件夹。")
            return
        if not open_in_file_manager(Path(raw_path)):
            QMessageBox.critical(self, "无法打开", f"文件夹不存在或无法打开：{raw_path}")

    def _trigger_scan(self) -> None:
        raw_path = self.dir_entry.text().strip()
        if not raw_path:
            QMessageBox.warning(self, "提示", "请先选择一个文件夹。")
            return
        self._on_start_scan(Path(raw_path))

    def _on_tab_change(self, key: str) -> None:
        self._active_tab = key
        if self._last_result is not None:
            self._render_active_tab(self._last_result)

    def set_scanning(self, target: Path) -> None:
        self.scan_btn.setEnabled(False)
        self.scan_btn.setText("扫描中...")
        self.error_badge.hide()
        self.show_empty(f"正在扫描：{target} ...")

    def show_empty(self, message: str) -> None:
        self._model.set_rows([])
        self.empty_label.setText(message)
        self.detail_stack.setCurrentIndex(0)

    def show_scan_result(self, result: ScanResult) -> None:
        self._last_result = result
        self.scan_btn.setEnabled(True)
        self.scan_btn.setText("开始扫描")
        self.kpi_labels["files"].setText(f"{result.total_files:,}")
        self.kpi_labels["size"].setText(format_size(result.total_size_bytes))
        self.kpi_labels["dup_groups"].setText(f"{len(result.duplicate_groups):,}")
        self.kpi_labels["reclaim"].setText(format_size(result.reclaimable_bytes))
        if result.errors:
            self.error_badge.set_tone(f"跳过 {len(result.errors)} 个无法读取的文件", "error")
            self.error_badge.show()
        else:
            self.error_badge.hide()
        self._render_active_tab(result)

    def show_scan_error(self, message: str) -> None:
        self.scan_btn.setEnabled(True)
        self.scan_btn.setText("开始扫描")
        self.error_badge.hide()
        self.show_empty(f"扫描失败：{message}")
        QMessageBox.critical(self, "扫描失败", message)

    def _render_active_tab(self, result: ScanResult) -> None:
        rows: list[ScanDetailRow] = []
        if self._active_tab == "dup":
            if not result.duplicate_groups:
                self.show_empty("未发现内容完全相同的重复文件。")
                return
            for group_id, items in result.duplicate_groups.items():
                group_size = items[0].size_bytes if items else 0
                rows.append(
                    ScanDetailRow(
                        kind="dup_header",
                        label=f"重复组 #{group_id}",
                        meta=f"共 {len(items)} 份  ·  单份 {format_size(group_size)}",
                    )
                )
                for item in items:
                    try:
                        rel_path = str(item.path.relative_to(result.root_dir)).replace("\\", "/")
                    except ValueError:
                        rel_path = str(item.path).replace("\\", "/")
                    rows.append(
                        ScanDetailRow(
                            kind="dup_item",
                            label=rel_path,
                            is_extra=bool(item.is_duplicate_extra),
                            size_text=format_size(item.size_bytes),
                        )
                    )
        elif self._active_tab == "large":
            if not result.files:
                self.show_empty("这个文件夹是空的，或没有发现可整理的文件。")
                return
            top_files = sorted(result.files, key=lambda f: f.size_bytes, reverse=True)[:5]
            max_size = max(top_files[0].size_bytes, 1)
            for idx, item in enumerate(top_files, start=1):
                try:
                    rel_path = str(item.path.relative_to(result.root_dir)).replace("\\", "/")
                except ValueError:
                    rel_path = str(item.path).replace("\\", "/")
                rows.append(
                    ScanDetailRow(
                        kind="large",
                        label=rel_path,
                        rank=idx,
                        ratio=item.size_bytes / max_size,
                        size_text=format_size(item.size_bytes),
                    )
                )
        else:
            if not result.extension_counts:
                self.show_empty("这个文件夹是空的，或没有发现可整理的文件。")
                return
            max_count = max(result.extension_counts.values())
            for ext, count in result.extension_counts.items():
                rows.append(
                    ScanDetailRow(
                        kind="ext",
                        label=ext,
                        meta=f"{count:,} 个",
                        ratio=count / max_count,
                    )
                )

        self._model.set_rows(rows)
        self.detail_stack.setCurrentIndex(1)
