"""预览列表虚拟化 Model / Delegate（支撑上万文件 60fps 丝滑滚动与零闪烁勾选）。

文件作用：
- `PreviewListModel` 承接 `AppState` 的筛选/分组数据，彻底取代旧版 `CTkScrollableFrame`
  大量销毁重建子控件的做法，且无需 40 条分页截断。
- `PreviewItemDelegate` 使用 `QPainter` 绘制符合 `DESIGN.md` 的 Codex 极简圆角卡片、
  文件夹折叠箭头、复选框、目标目录胶囊与右侧语义徽章，严格按可用宽度省略长文本。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from PySide6.QtCore import (
    QAbstractListModel,
    QEvent,
    QModelIndex,
    QPersistentModelIndex,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QFontMetrics, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem

from core.models import PlanItem
from ui.components.widgets import format_size, mono_font, ui_font
from ui.state import (
    AppState,
    format_target_dir_label,
    humanize_ui_text,
    plan_needs_new_dir,
)
from ui.theme import LIGHT_PALETTE, ThemePalette

RowKind = Literal["group", "item"]
GroupTone = Literal["existing", "new", "pending", "dup"]

ROLE_PREVIEW_ROW = Qt.ItemDataRole.UserRole + 1


@dataclass(slots=True)
class PreviewRow:
    """虚拟化列表单行轻量视图模型。"""

    kind: RowKind
    # Group fields
    group_name: str = ""
    items: list[PlanItem] = field(default_factory=list)
    collapsed: bool = False
    total_bytes: int = 0
    selected_count: int = 0
    all_selected: bool = False
    group_needs_new: bool = False
    all_dup: bool = False
    tone: GroupTone = "existing"
    badge_text: str = ""
    # Item fields
    plan: PlanItem | None = None
    rel_src: str = ""
    rel_dest_dir: str = ""
    will_create: bool = False
    indented: bool = False
    parent_group_name: str = ""


def _compute_group_state(row: PreviewRow) -> None:
    """根据组内 `PlanItem` 当前选中/待确认状态刷新分组头汇总字段。"""
    items = row.items
    row.selected_count = sum(1 for p in items if p.selected)
    row.all_selected = bool(items) and all(p.selected for p in items)
    has_pending = any(p.requires_new_dir and not p.user_approved for p in items)
    if has_pending:
        row.tone = "pending"
        row.badge_text = "待确认新建"
    elif row.group_needs_new:
        row.tone = "new"
        row.badge_text = "将新建文件夹"
    elif row.all_dup:
        row.tone = "dup"
        row.badge_text = "重复文件区"
    else:
        row.tone = "existing"
        row.badge_text = "已有文件夹"


class PreviewListModel(QAbstractListModel):
    """支持「平铺列表」与「可折叠目录分组」的虚拟化列表模型。"""

    selection_changed = Signal()

    def __init__(self, app_state: AppState, parent=None) -> None:
        super().__init__(parent)
        self._app_state = app_state
        self.rows: list[PreviewRow] = []
        self._group_children: dict[str, list[PreviewRow]] = {}
        self._out_root: Path | None = None
        self._keyword: str = ""

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        if parent is not None and parent.isValid():
            return 0
        return len(self.rows)

    def data(self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self.rows)):
            return None
        row = self.rows[index.row()]
        if role == ROLE_PREVIEW_ROW:
            return row
        if role == Qt.ItemDataRole.DisplayRole:
            return row.group_name if row.kind == "group" else (row.plan.source_path.name if row.plan else "")
        return None

    def flags(self, index: QModelIndex | QPersistentModelIndex) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def clear(self) -> None:
        self.beginResetModel()
        self.rows.clear()
        self._group_children.clear()
        self._out_root = None
        self._keyword = ""
        self.endResetModel()

    def rebuild(self, out_root: Path | None = None, keyword: str = "") -> None:
        """按当前筛选词与视图模式重建轻量行索引（一次性缓存 `exists()` 结果）。"""
        self._out_root = out_root
        self._keyword = keyword
        scan = self._app_state.last_scan

        self.beginResetModel()
        self.rows.clear()
        self._group_children.clear()

        if scan is not None:
            resolved_out = out_root or self._app_state.target_dir or scan.root_dir
            dir_exists_cache: dict[Path, bool] = {}

            if self._app_state.preview_view_mode == "grouped":
                groups = self._app_state.grouped_plans(keyword, out_root=resolved_out)
                for group_name, items in groups:
                    is_collapsed = group_name in self._app_state.collapsed_groups
                    total_bytes = sum(p.size_bytes for p in items)
                    group_needs_new = any(plan_needs_new_dir(p, dir_exists_cache) for p in items)
                    all_dup = bool(items) and all(p.action == "quarantine_duplicate" for p in items)
                    g_row = PreviewRow(
                        kind="group",
                        group_name=group_name,
                        items=items,
                        collapsed=is_collapsed,
                        total_bytes=total_bytes,
                        group_needs_new=group_needs_new,
                        all_dup=all_dup,
                    )
                    _compute_group_state(g_row)
                    self.rows.append(g_row)

                    children: list[PreviewRow] = []
                    for plan in items:
                        children.append(
                            self._make_item_row(
                                plan,
                                scan.root_dir,
                                resolved_out,
                                dir_exists_cache,
                                indented=True,
                                parent_group_name=group_name,
                            )
                        )
                    self._group_children[group_name] = children
                    if not is_collapsed:
                        self.rows.extend(children)
            else:
                filtered = self._app_state.filtered_plans(keyword)
                for plan in filtered:
                    self.rows.append(
                        self._make_item_row(
                            plan,
                            scan.root_dir,
                            resolved_out,
                            dir_exists_cache,
                            indented=False,
                            parent_group_name="",
                        )
                    )

        self.endResetModel()

    @staticmethod
    def _make_item_row(
        plan: PlanItem,
        source_root: Path,
        out_root: Path,
        dir_exists_cache: dict[Path, bool],
        *,
        indented: bool,
        parent_group_name: str,
    ) -> PreviewRow:
        try:
            rel_src = str(plan.source_path.relative_to(source_root)).replace("\\", "/")
        except ValueError:
            rel_src = str(plan.source_path).replace("\\", "/")
        return PreviewRow(
            kind="item",
            plan=plan,
            rel_src=rel_src,
            rel_dest_dir=format_target_dir_label(plan, out_root),
            will_create=plan_needs_new_dir(plan, dir_exists_cache),
            indented=indented,
            parent_group_name=parent_group_name,
        )

    def _find_parent_group_index(self, item_index: int, group_name: str) -> int:
        for i in range(item_index - 1, -1, -1):
            candidate = self.rows[i]
            if candidate.kind == "group" and candidate.group_name == group_name:
                return i
        return -1

    def toggle_row_check(self, row_index: int) -> bool:
        """切换单条或整组勾选状态（局部 `dataChanged` 刷新，零闪烁零跳动）。"""
        if not (0 <= row_index < len(self.rows)):
            return False
        row = self.rows[row_index]
        if row.kind == "item" and row.plan is not None:
            new_val = not row.plan.selected
            row.plan.selected = new_val
            if row.plan.requires_new_dir:
                row.plan.user_approved = new_val
            idx = self.index(row_index, 0)
            self.dataChanged.emit(idx, idx)

            if row.parent_group_name:
                g_idx = self._find_parent_group_index(row_index, row.parent_group_name)
                if g_idx >= 0:
                    _compute_group_state(self.rows[g_idx])
                    gm = self.index(g_idx, 0)
                    self.dataChanged.emit(gm, gm)
            self.selection_changed.emit()
            return True

        if row.kind == "group":
            target = not row.all_selected
            for p in row.items:
                p.selected = target
                if p.requires_new_dir:
                    p.user_approved = target
            _compute_group_state(row)
            end_row = row_index
            if not row.collapsed:
                end_row = min(len(self.rows) - 1, row_index + len(self._group_children.get(row.group_name, [])))
            self.dataChanged.emit(self.index(row_index, 0), self.index(end_row, 0))
            self.selection_changed.emit()
            return True

        return False

    def toggle_group_fold(self, row_index: int) -> bool:
        """按行增量插入/移除子项，折叠或展开分组并保持滚动位置稳定。"""
        if not (0 <= row_index < len(self.rows)):
            return False
        row = self.rows[row_index]
        if row.kind != "group":
            return False
        children = self._group_children.get(row.group_name, [])
        if row.collapsed:
            row.collapsed = False
            self._app_state.collapsed_groups.discard(row.group_name)
            if children:
                self.beginInsertRows(QModelIndex(), row_index + 1, row_index + len(children))
                self.rows[row_index + 1 : row_index + 1] = children
                self.endInsertRows()
        else:
            row.collapsed = True
            self._app_state.collapsed_groups.add(row.group_name)
            if children:
                self.beginRemoveRows(QModelIndex(), row_index + 1, row_index + len(children))
                del self.rows[row_index + 1 : row_index + 1 + len(children)]
                self.endRemoveRows()
        idx = self.index(row_index, 0)
        self.dataChanged.emit(idx, idx)
        return True

    def refresh_all_visuals(self) -> None:
        """批量勾选或审批变更后刷新全部可见行状态而不销毁滚动位置。"""
        if not self.rows:
            return
        for row in self.rows:
            if row.kind == "group":
                _compute_group_state(row)
        self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, 0))


def _badge_info_for_plan(plan: PlanItem, will_create: bool, p: ThemePalette) -> tuple[str, str, str, str]:
    """返回 `(文案, bg, fg, border)` 语义徽章配色。"""
    if plan.requires_new_dir and not plan.user_approved:
        return "待确认新建", p.warn_bg, p.warn_fg, p.warn_pending_border
    if plan.requires_new_dir and plan.user_approved:
        return "已允许新建", p.ai_bg, p.ai_fg, p.ai_border
    if plan.action == "quarantine_duplicate":
        return "重复文件", p.dup_bg, p.dup_fg, p.dup_border
    if plan.source == "ai":
        pct = f" · {plan.confidence:.0%}" if plan.confidence is not None else ""
        if plan.ai_low_confidence:
            return f"建议核对{pct}", p.warn_bg, p.warn_fg, p.warn_border
        return f"AI 建议{pct}", p.ai_bg, p.ai_fg, p.ai_border
    if plan.source == "mock_ai":
        pct = f" · {plan.confidence:.0%}" if plan.confidence is not None else ""
        if plan.ai_low_confidence:
            return f"建议核对{pct}", p.warn_bg, p.warn_fg, p.warn_border
        return f"智能识别{pct}", p.ai_bg, p.ai_fg, p.ai_border
    if plan.source == "manual":
        return f"手动指定 · {plan.category}", p.ai_bg, p.ai_fg, p.ai_border
    if will_create:
        return f"将新建 · {plan.category}", p.warn_bg, p.warn_fg, p.warn_border
    return f"已有 · {plan.category}", p.match_bg, p.match_fg, p.match_border


def _card_palette_for_plan(
    plan: PlanItem,
    will_create: bool,
    p: ThemePalette,
) -> tuple[str, str, str, str, str]:
    """返回 `(card_bg, card_border, dest_bg, dest_fg, prefix)`。"""
    is_pending = plan.requires_new_dir and not plan.user_approved
    if will_create:
        card_bg = p.warn_card_bg
        card_border = p.warn_pending_border if is_pending else p.warn_border
        dest_bg = p.warn_pill_bg
        dest_fg = p.warn_pill_fg
        prefix = "新建重复区：" if plan.action == "quarantine_duplicate" else "新建并放入："
    elif plan.action == "quarantine_duplicate":
        card_bg = p.dup_card_bg
        card_border = p.dup_border
        dest_bg = p.dup_pill_bg
        dest_fg = p.dup_pill_fg
        prefix = "重复文件区："
    else:
        card_bg = p.match_card_bg
        card_border = p.match_border
        dest_bg = p.match_pill_bg
        dest_fg = p.match_pill_fg
        prefix = "已有文件夹："

    if plan.ai_low_confidence:
        card_border = p.warn_pending_border
    elif not plan.selected and not is_pending:
        card_border = p.border
    return card_bg, card_border, dest_bg, dest_fg, prefix


class PreviewItemDelegate(QStyledItemDelegate):
    """Codex 风格自定义预览行绘制器（卡片平层细描边、零重叠省略、精准点击命中）。"""

    GROUP_HEIGHT = 46
    ITEM_HEIGHT = 86

    def __init__(self, palette: ThemePalette = LIGHT_PALETTE, parent=None) -> None:
        super().__init__(parent)
        self._p = palette
        self._font_title = ui_font(9.5, semibold=True)
        self._font_group = ui_font(10.0, semibold=True)
        self._font_meta = ui_font(8.5)
        self._font_badge = ui_font(8.2, semibold=True)
        self._font_pill = ui_font(8.5, semibold=True)
        self._font_mono = mono_font(8.5)

    def set_palette(self, palette: ThemePalette) -> None:
        self._p = palette

    def sizeHint(self, _option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex) -> QSize:
        row: PreviewRow | None = index.data(ROLE_PREVIEW_ROW)
        if row is not None and row.kind == "group":
            return QSize(0, self.GROUP_HEIGHT)
        return QSize(0, self.ITEM_HEIGHT)

    @staticmethod
    def _card_rect(option_rect: QRect, row: PreviewRow) -> QRectF:
        left_indent = 22.0 if (row.kind == "item" and row.indented) else 0.0
        top_pad = 5.0 if row.kind == "group" else 3.0
        return QRectF(
            option_rect.left() + 4.0 + left_indent,
            option_rect.top() + top_pad,
            max(120.0, option_rect.width() - 8.0 - left_indent),
            option_rect.height() - top_pad - 3.0,
        )

    @classmethod
    def _checkbox_rect(cls, option_rect: QRect, row: PreviewRow) -> QRectF:
        card = cls._card_rect(option_rect, row)
        size = 16.0
        return QRectF(card.left() + 14.0, card.center().y() - size / 2.0, size, size)

    def _draw_checkbox(self, painter: QPainter, rect: QRectF, checked: bool, hovered: bool) -> None:
        p = self._p
        painter.save()
        if checked:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(p.accent_bg))
            painter.drawRoundedRect(rect, 4.0, 4.0)
            pen = QPen(QColor(p.accent_fg), 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            cx, cy = rect.left(), rect.top()
            painter.drawPolyline([QPointF(cx + 4.0, cy + 8.3), QPointF(cx + 7.0, cy + 11.4), QPointF(cx + 12.2, cy + 5.0)])
        else:
            border_color = p.text_primary if hovered else p.border_strong
            painter.setPen(QPen(QColor(border_color), 1.4))
            painter.setBrush(QColor(p.bg_input))
            painter.drawRoundedRect(rect, 4.0, 4.0)
        painter.restore()

    @staticmethod
    def _draw_pill(
        painter: QPainter,
        x: float,
        y: float,
        h: float,
        text: str,
        font,
        bg: str,
        fg: str,
        border: str | None = None,
        radius: float = 6.0,
        pad_x: float = 8.0,
    ) -> float:
        painter.save()
        painter.setFont(font)
        fm = QFontMetrics(font)
        w = fm.horizontalAdvance(text) + pad_x * 2
        rect = QRectF(x, y, w, h)
        if border:
            painter.setPen(QPen(QColor(border), 1.0))
        else:
            painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(rect, radius, radius)
        painter.setPen(QColor(fg))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()
        return w

    def _draw_chevron(self, painter: QPainter, center_x: float, center_y: float, collapsed: bool, color: str) -> None:
        painter.save()
        pen = QPen(QColor(color), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        if collapsed:
            painter.drawPolyline([
                QPointF(center_x - 2.5, center_y - 4.5),
                QPointF(center_x + 2.5, center_y),
                QPointF(center_x - 2.5, center_y + 4.5),
            ])
        else:
            painter.drawPolyline([
                QPointF(center_x - 4.5, center_y - 2.2),
                QPointF(center_x, center_y + 2.6),
                QPointF(center_x + 4.5, center_y - 2.2),
            ])
        painter.restore()

    def _draw_folder_icon(self, painter: QPainter, x: float, y: float, color: str) -> None:
        painter.save()
        pen = QPen(QColor(color), 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(QRectF(x, y + 3.0, 14.0, 9.5), 2.0, 2.0)
        painter.drawPolyline([QPointF(x + 1.0, y + 3.0), QPointF(x + 2.2, y + 1.0), QPointF(x + 6.0, y + 1.0), QPointF(x + 7.5, y + 3.0)])
        painter.restore()

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex) -> None:
        row: PreviewRow | None = index.data(ROLE_PREVIEW_ROW)
        if row is None:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if row.kind == "group":
            self._paint_group(painter, option.rect, row, hovered)
        else:
            self._paint_item(painter, option.rect, row, hovered)
        painter.restore()

    def _paint_group(self, painter: QPainter, rect: QRect, row: PreviewRow, hovered: bool) -> None:
        p = self._p
        if row.tone == "pending":
            bg, border, fg = p.warn_card_bg, p.warn_pending_border, p.warn_pill_fg
            b_bg, b_fg, b_border = p.warn_bg, p.warn_fg, p.warn_pending_border
        elif row.tone == "new":
            bg, border, fg = p.warn_card_bg, p.warn_border, p.warn_pill_fg
            b_bg, b_fg, b_border = p.warn_pill_bg, p.warn_pill_fg, p.warn_border
        elif row.tone == "dup":
            bg, border, fg = p.dup_card_bg, p.dup_border, p.dup_pill_fg
            b_bg, b_fg, b_border = p.dup_pill_bg, p.dup_pill_fg, p.dup_border
        else:
            bg, border, fg = p.match_card_bg, p.match_border, p.match_pill_fg
            b_bg, b_fg, b_border = p.match_pill_bg, p.match_pill_fg, p.match_border

        card = self._card_rect(rect, row)
        painter.setPen(QPen(QColor(p.border_strong if hovered else border), 1.0))
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(card, float(p.radius_row), float(p.radius_row))

        cb_rect = self._checkbox_rect(rect, row)
        self._draw_checkbox(painter, cb_rect, row.all_selected, hovered)

        cy = card.center().y()
        self._draw_chevron(painter, cb_rect.right() + 16.0, cy, row.collapsed, fg)
        self._draw_folder_icon(painter, cb_rect.right() + 28.0, cy - 6.5, fg)

        # 右侧：计数 + 大小（等宽）
        stats_text = f"{row.selected_count}/{len(row.items)} 项  ·  {format_size(row.total_bytes)}"
        painter.setFont(self._font_mono)
        stats_fm = QFontMetrics(self._font_mono)
        stats_w = stats_fm.horizontalAdvance(stats_text)
        stats_rect = QRectF(card.right() - 14.0 - stats_w, card.top(), stats_w, card.height())
        painter.setPen(QColor(p.text_secondary))
        painter.drawText(stats_rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, stats_text)

        # 徽章
        badge_fm = QFontMetrics(self._font_badge)
        badge_w = badge_fm.horizontalAdvance(row.badge_text) + 16.0
        badge_x = stats_rect.left() - 12.0 - badge_w
        self._draw_pill(painter, badge_x, cy - 11.0, 22.0, row.badge_text, self._font_badge, b_bg, b_fg, b_border, radius=6.0)

        # 分组名（防溢出省略）
        name_x = cb_rect.right() + 50.0
        max_name_w = max(40.0, badge_x - name_x - 10.0)
        painter.setFont(self._font_group)
        name_fm = QFontMetrics(self._font_group)
        elided_name = name_fm.elidedText(row.group_name, Qt.TextElideMode.ElideRight, int(max_name_w))
        painter.setPen(QColor(fg))
        painter.drawText(
            QRectF(name_x, card.top(), max_name_w, card.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            elided_name,
        )

    def _paint_item(self, painter: QPainter, rect: QRect, row: PreviewRow, hovered: bool) -> None:
        plan = row.plan
        if plan is None:
            return
        p = self._p
        card = self._card_rect(rect, row)

        # 树形缩进参考线
        if row.indented:
            guide_x = rect.left() + 14.0
            painter.setPen(QPen(QColor(p.border), 1.0))
            painter.drawLine(QPointF(guide_x, rect.top()), QPointF(guide_x, rect.bottom()))

        card_bg, card_border, dest_bg, dest_fg, dest_prefix = _card_palette_for_plan(plan, row.will_create, p)
        painter.setPen(QPen(QColor(p.border_strong if hovered else card_border), 1.0))
        painter.setBrush(QColor(p.bg_surface_hover if (hovered and not plan.selected) else card_bg))
        painter.drawRoundedRect(card, float(p.radius_row), float(p.radius_row))

        cb_rect = self._checkbox_rect(rect, row)
        self._draw_checkbox(painter, cb_rect, plan.selected, hovered)

        # 右侧语义状态徽章（先算宽度避免重叠）
        b_text, b_bg, b_fg, b_border = _badge_info_for_plan(plan, row.will_create, p)
        badge_fm = QFontMetrics(self._font_badge)
        badge_w = badge_fm.horizontalAdvance(b_text) + 16.0
        badge_x = card.right() - 14.0 - badge_w
        self._draw_pill(
            painter,
            badge_x,
            card.center().y() - 11.5,
            23.0,
            b_text,
            self._font_badge,
            b_bg,
            b_fg,
            b_border,
            radius=6.0,
        )

        text_x = cb_rect.right() + 14.0
        avail_w = max(80.0, badge_x - text_x - 14.0)

        # 第 1 行：文件名 + 等宽大小
        size_text = format_size(plan.size_bytes)
        painter.setFont(self._font_mono)
        size_fm = QFontMetrics(self._font_mono)
        size_w = size_fm.horizontalAdvance(size_text)

        painter.setFont(self._font_title)
        title_fm = QFontMetrics(self._font_title)
        max_name_w = max(40.0, avail_w - size_w - 14.0)
        elided_file = title_fm.elidedText(plan.source_path.name, Qt.TextElideMode.ElideRight, int(max_name_w))
        name_draw_w = title_fm.horizontalAdvance(elided_file)
        name_color = p.text_primary if plan.selected else p.text_secondary
        painter.setPen(QColor(name_color))
        painter.drawText(
            QRectF(text_x, card.top() + 8.0, max_name_w, 20.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            elided_file,
        )
        painter.setFont(self._font_mono)
        painter.setPen(QColor(p.text_muted))
        painter.drawText(
            QRectF(text_x + name_draw_w + 10.0, card.top() + 8.0, size_w + 4.0, 20.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            size_text,
        )

        # 第 2 行：目标目录高亮胶囊 + 可选重命名提示
        renamed = plan.target_path.name != plan.source_path.name
        rename_text = f"  → {plan.target_path.name}" if renamed else ""
        rename_fm = QFontMetrics(self._font_meta)
        rename_w = min(avail_w * 0.42, rename_fm.horizontalAdvance(rename_text)) if renamed else 0.0

        pill_max_w = max(60.0, avail_w - rename_w - 4.0)
        pill_fm = QFontMetrics(self._font_pill)
        raw_pill = f"{dest_prefix}{row.rel_dest_dir}"
        elided_pill = pill_fm.elidedText(raw_pill, Qt.TextElideMode.ElideMiddle, int(pill_max_w - 16.0))
        drawn_pill_w = self._draw_pill(
            painter,
            text_x,
            card.top() + 31.0,
            22.0,
            elided_pill,
            self._font_pill,
            dest_bg,
            dest_fg,
            radius=10.0,
            pad_x=9.0,
        )
        if renamed:
            elided_rename = rename_fm.elidedText(rename_text, Qt.TextElideMode.ElideMiddle, int(rename_w + 2.0))
            painter.setFont(self._font_meta)
            painter.setPen(QColor(dest_fg))
            painter.drawText(
                QRectF(text_x + drawn_pill_w + 2.0, card.top() + 31.0, rename_w + 6.0, 22.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                elided_rename,
            )

        # 第 3 行：来源相对路径 + 归类说明（自然语言转译）
        meta_text = f"来源：{row.rel_src}"
        if plan.reason:
            meta_text = f"{meta_text}  ·  说明：{humanize_ui_text(plan.reason)}"
        painter.setFont(self._font_meta)
        meta_fm = QFontMetrics(self._font_meta)
        elided_meta = meta_fm.elidedText(meta_text, Qt.TextElideMode.ElideRight, int(avail_w))
        painter.setPen(QColor(p.text_secondary))
        painter.drawText(
            QRectF(text_x, card.top() + 56.0, avail_w, 18.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            elided_meta,
        )

    def editorEvent(
        self,
        event: QEvent,
        model: QAbstractListModel,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> bool:
        if not isinstance(model, PreviewListModel):
            return False
        row: PreviewRow | None = index.data(ROLE_PREVIEW_ROW)
        if row is None:
            return False

        if event.type() == QEvent.Type.MouseButtonRelease and isinstance(event, QMouseEvent):
            if event.button() != Qt.MouseButton.LeftButton:
                return False
            pos = event.position()
            cb_hit = self._checkbox_rect(option.rect, row).adjusted(-10.0, -10.0, 10.0, 10.0)
            if cb_hit.contains(pos):
                return model.toggle_row_check(index.row())
            if row.kind == "group":
                return model.toggle_group_fold(index.row())
            return False

        if (
            event.type() == QEvent.Type.MouseButtonDblClick
            and isinstance(event, QMouseEvent)
            and event.button() == Qt.MouseButton.LeftButton
            and row.kind == "item"
        ):
            return model.toggle_row_check(index.row())

        return False
