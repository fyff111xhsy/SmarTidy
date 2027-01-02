"""页面 3：历史批次与一键撤销视图（Codex 极简卡片 + 虚拟化明细弹窗）。"""

from __future__ import annotations

from collections.abc import Callable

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
    QDialog,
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

from ui.components.widgets import (
    BadgeLabel,
    ElidedLabel,
    SurfaceCard,
    build_page_header,
    make_scroll_area,
    mono_font,
    set_button_role,
    ui_font,
)
from ui.state import humanize_ui_text
from ui.theme import LIGHT_PALETTE, ThemePalette

_ACTION_LABELS = {
    "move": "整理归档",
    "quarantine_duplicate": "归入重复文件区",
}

ROLE_OPERATION = Qt.ItemDataRole.UserRole + 1


class OperationListModel(QAbstractListModel):
    """历史批次明细弹窗的虚拟化操作日志模型。"""

    def __init__(self, operations: list[dict], parent=None) -> None:
        super().__init__(parent)
        self._all = sorted(operations, key=lambda op: op.get("id", 0))
        self.rows: list[dict] = list(self._all)

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        if parent is not None and parent.isValid():
            return 0
        return len(self.rows)

    def data(self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self.rows)):
            return None
        if role == ROLE_OPERATION:
            return self.rows[index.row()]
        return None

    def set_filter(self, keyword: str) -> None:
        kw = keyword.strip().lower()
        self.beginResetModel()
        if not kw:
            self.rows = list(self._all)
        else:
            self.rows = [
                op
                for op in self._all
                if kw in f"{op.get('source_path', '')} {op.get('target_path', '')} {op.get('message', '')}".lower()
            ]
        self.endResetModel()


class _OperationItemDelegate(QStyledItemDelegate):
    def __init__(self, palette: ThemePalette = LIGHT_PALETTE, parent=None) -> None:
        super().__init__(parent)
        self._p = palette
        self._font_path = mono_font(8.5, bold=True)
        self._font_meta = ui_font(8.5)
        self._font_badge = ui_font(8.0, semibold=True)

    def sizeHint(self, _option: QStyleOptionViewItem, _index: QModelIndex | QPersistentModelIndex) -> QSize:
        return QSize(0, 58)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex) -> None:
        op: dict | None = index.data(ROLE_OPERATION)
        if op is None:
            return
        p = self._p
        rect = QRectF(option.rect)
        card = QRectF(rect.left() + 4, rect.top() + 3, rect.width() - 8, rect.height() - 6)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setPen(QPen(QColor(p.border), 1.0))
        painter.setBrush(QColor(p.bg_surface_alt))
        painter.drawRoundedRect(card, 7.0, 7.0)

        status_map = {
            "success": ("成功", p.match_bg, p.match_fg, p.match_border),
            "undone": ("已撤销", p.neutral_bg, p.neutral_fg, p.neutral_border),
            "undo_conflict": ("撤销冲突", p.warn_bg, p.warn_fg, p.warn_border),
            "skipped": ("跳过", p.warn_bg, p.warn_fg, p.warn_border),
            "failed": ("失败", p.error_bg, p.error_fg, p.error_border),
        }
        raw_st = str(op.get("status", ""))
        st_text, st_bg, st_fg, st_border = status_map.get(raw_st, (raw_st or "未知", p.neutral_bg, p.neutral_fg, p.neutral_border))

        painter.setFont(self._font_badge)
        bw = QFontMetrics(self._font_badge).horizontalAdvance(st_text) + 14.0
        b_rect = QRectF(card.left() + 12, card.center().y() - 10, bw, 20)
        painter.setPen(QPen(QColor(st_border), 1.0))
        painter.setBrush(QColor(st_bg))
        painter.drawRoundedRect(b_rect, 5.0, 5.0)
        painter.setPen(QColor(st_fg))
        painter.drawText(b_rect, Qt.AlignmentFlag.AlignCenter, st_text)

        text_x = b_rect.right() + 12
        avail_w = max(60.0, card.right() - 12 - text_x)

        path_text = f"{op.get('source_path', '')}  →  {op.get('target_path', '')}"
        painter.setFont(self._font_path)
        elided_path = QFontMetrics(self._font_path).elidedText(path_text, Qt.TextElideMode.ElideMiddle, int(avail_w))
        painter.setPen(QColor(p.text_primary))
        painter.drawText(QRectF(text_x, card.top() + 8, avail_w, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided_path)

        raw_action = str(op.get("action", ""))
        action_text = _ACTION_LABELS.get(raw_action, raw_action)
        msg_text = humanize_ui_text(str(op.get("message", "")))
        meta_text = f"动作：{action_text}  ·  说明：{msg_text}"
        painter.setFont(self._font_meta)
        elided_meta = QFontMetrics(self._font_meta).elidedText(meta_text, Qt.TextElideMode.ElideRight, int(avail_w))
        painter.setPen(QColor(p.text_secondary))
        painter.drawText(QRectF(text_x, card.top() + 28, avail_w, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided_meta)
        painter.restore()


class BatchDetailsDialog(QDialog):
    """Codex 风格历史批次明细弹窗（支持搜索与上万记录虚拟化滚动）。"""

    def __init__(self, batch_id: str, operations: list[dict], palette: ThemePalette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"整理明细 · {batch_id}")
        self.resize(880, 540)
        self.setMinimumSize(680, 400)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        top = QHBoxLayout()
        title = QLabel(f"本次整理明细（共 {len(operations)} 个文件）")
        title.setFont(ui_font(12.5, semibold=True))
        top.addWidget(title)
        top.addStretch(1)

        search = QLineEdit()
        search.setClearButtonEnabled(True)
        search.setPlaceholderText("搜索路径或说明...")
        search.setMinimumWidth(240)
        top.addWidget(search)
        layout.addLayout(top)

        card = SurfaceCard()
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(8, 8, 8, 8)

        self.model = OperationListModel(operations, self)
        self._delegate = _OperationItemDelegate(palette, self)
        search.textChanged.connect(self.model.set_filter)

        if not operations:
            empty = QLabel("该批次无操作记录。")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setProperty("textRole", "secondary")
            card_layout.addWidget(empty, 1)
        else:
            list_view = QListView()
            list_view.setModel(self.model)
            list_view.setItemDelegate(self._delegate)
            list_view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
            list_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            list_view.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
            list_view.setResizeMode(QListView.ResizeMode.Adjust)
            card_layout.addWidget(list_view, 1)

        layout.addWidget(card, 1)


class HistoryView(QWidget):
    """历史批次卡片列表与一键撤销页。"""

    def __init__(
        self,
        *,
        on_undo_batch: Callable[[str], None],
        on_view_details: Callable[[str], None],
        on_open_dir: Callable[[str], None],
        on_export_csv: Callable[[str], None],
        on_delete_batch: Callable[[str], None],
        on_clear_undone: Callable[[], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._on_undo_batch = on_undo_batch
        self._on_view_details = on_view_details
        self._on_open_dir = on_open_dir
        self._on_export_csv = on_export_csv
        self._on_delete_batch = on_delete_batch
        self._on_clear_undone = on_clear_undone
        self._undo_buttons: list[QPushButton] = []
        self._is_undoing = False
        self._palette: ThemePalette = LIGHT_PALETTE

        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)

        self.clear_undone_btn = set_button_role(QPushButton("清空已撤销记录"), "dangerGhost")
        self.clear_undone_btn.setMinimumHeight(32)
        self.clear_undone_btn.clicked.connect(self._confirm_clear_undone)

        root.addWidget(
            build_page_header(
                "历史记录与一键撤销",
                "每次整理都会保留记录，随时可一键恢复原状；删除记录不会影响你的任何文件。",
                right_widget=self.clear_undone_btn,
            )
        )

        shell = SurfaceCard()
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(10, 10, 10, 10)

        self._stack = QStackedWidget()
        self.empty_label = QLabel("还没有整理记录。完成一次整理后，这里会显示可随时撤销的历史卡片。")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setFont(ui_font(10.0))
        self.empty_label.setProperty("textRole", "secondary")
        self.empty_label.setWordWrap(True)
        self._stack.addWidget(self.empty_label)

        self._list_container = QWidget()
        self._list_layout = QVBoxLayout(self._list_container)
        self._list_layout.setContentsMargins(4, 4, 4, 4)
        self._list_layout.setSpacing(8)
        self._list_layout.addStretch(1)
        self._stack.addWidget(make_scroll_area(self._list_container))

        shell_layout.addWidget(self._stack, 1)
        root.addWidget(shell, 1)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette

    def set_undoing(self, running: bool) -> None:
        self._is_undoing = running
        for btn in self._undo_buttons:
            btn.setEnabled(not running)
            btn.setText("撤销中..." if running else "一键撤销")

    def render_batches(self, batches: list[dict]) -> None:
        self._undo_buttons.clear()
        while self._list_layout.count() > 1:
            item = self._list_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        if not batches:
            self._stack.setCurrentIndex(0)
            return

        for idx, batch in enumerate(batches):
            card = SurfaceCard(role="batchCard")
            row = QHBoxLayout(card)
            row.setContentsMargins(14, 12, 14, 12)
            row.setSpacing(12)

            is_undone = bool(batch["is_undone"])
            badge = BadgeLabel("已撤销", "neutral") if is_undone else BadgeLabel("可撤销", "match")
            row.addWidget(badge, 0, Qt.AlignmentFlag.AlignVCenter)

            info_col = QVBoxLayout()
            info_col.setSpacing(3)
            bid = str(batch["batch_id"])
            title_lbl = ElidedLabel(
                f"{bid}   ·   成功 {batch['success_count']}  跳过 {batch['skipped_count']}  失败 {batch['failed_count']}",
                mode=Qt.TextElideMode.ElideRight,
            )
            title_lbl.setFont(mono_font(9.2, bold=True))
            info_col.addWidget(title_lbl)

            sub_lbl = ElidedLabel(
                f"{batch['root_dir']}   ({batch['created_at']})",
                mode=Qt.TextElideMode.ElideMiddle,
            )
            sub_lbl.setFont(ui_font(8.6))
            sub_lbl.setProperty("textRole", "secondary")
            info_col.addWidget(sub_lbl)
            row.addLayout(info_col, 1)

            actions = QHBoxLayout()
            actions.setSpacing(5)

            detail_btn = set_button_role(QPushButton("明细"), "compact")
            detail_btn.clicked.connect(lambda _c=False, b=bid: self._on_view_details(b))
            actions.addWidget(detail_btn)

            open_btn = set_button_role(QPushButton("打开目录"), "compact")
            open_btn.clicked.connect(lambda _c=False, d=str(batch["root_dir"]): self._on_open_dir(d))
            actions.addWidget(open_btn)

            csv_btn = set_button_role(QPushButton("导出"), "compact")
            csv_btn.clicked.connect(lambda _c=False, b=bid: self._on_export_csv(b))
            actions.addWidget(csv_btn)

            if not is_undone:
                undo_btn = set_button_role(QPushButton("撤销中..." if self._is_undoing else "一键撤销"), "danger")
                undo_btn.setEnabled(not self._is_undoing)
                undo_btn.clicked.connect(lambda _c=False, b=bid: self._confirm_undo(b))
                actions.addWidget(undo_btn)
                self._undo_buttons.append(undo_btn)

            del_btn = set_button_role(QPushButton("删除"), "dangerGhost")
            del_btn.clicked.connect(lambda _c=False, b=bid, u=is_undone: self._confirm_delete(b, u))
            actions.addWidget(del_btn)

            row.addLayout(actions)
            self._list_layout.insertWidget(idx, card)

        self._stack.setCurrentIndex(1)

    def _confirm_undo(self, batch_id: str) -> None:
        res = QMessageBox.question(
            self,
            "确认撤销",
            f"确定将这次整理（{batch_id}）的所有文件恢复回原来的位置吗？",
        )
        if res == QMessageBox.StandardButton.Yes:
            self._on_undo_batch(batch_id)

    def _confirm_delete(self, batch_id: str, is_undone: bool) -> None:
        if is_undone:
            res = QMessageBox.question(
                self,
                "删除历史记录",
                f"确定删除这条已撤销的记录（{batch_id}）及对应报告吗？\n（不会删除你的任何文件）",
            )
        else:
            res = QMessageBox.warning(
                self,
                "重要提醒：尚未撤销",
                f"这条整理记录（{batch_id}）尚未撤销！\n"
                "删除记录后将无法再一键恢复（你已整理好的文件不受任何影响）。\n\n确定要删除吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
        if res == QMessageBox.StandardButton.Yes:
            self._on_delete_batch(batch_id)

    def _confirm_clear_undone(self) -> None:
        res = QMessageBox.question(
            self,
            "清空已撤销记录",
            "确定清空所有「已撤销」状态的历史记录及对应报告吗？\n（未撤销的记录和你的文件均不受影响）",
        )
        if res == QMessageBox.StandardButton.Yes:
            self._on_clear_undone()

    def show_batch_details_modal(self, batch_id: str, operations: list[dict]) -> None:
        dlg = BatchDetailsDialog(batch_id, operations, self._palette, self)
        dlg.exec()
