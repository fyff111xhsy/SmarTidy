"""页面 2：预览方案与安全执行视图（Qt 虚拟化列表 + Codex 极简工作台风格）。"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ui.components.widgets import (
    AI_LABEL_TO_SCOPE,
    AI_SCOPE_LABELS,
    ORGANIZE_LABEL_TO_MODE,
    ORGANIZE_MODE_LABELS,
    BadgeLabel,
    SegmentedControl,
    SurfaceCard,
    build_page_header,
    open_in_file_manager,
    set_button_role,
    ui_font,
)
from ui.state import AppState
from ui.theme import LIGHT_PALETTE, ThemePalette
from ui.views.preview_model import PreviewItemDelegate, PreviewListModel


class _PreviewListView(QListView):
    """支持空格键快速勾选/折叠的虚拟化预览列表。"""

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space:
            idx = self.currentIndex()
            model = self.model()
            if idx.isValid() and isinstance(model, PreviewListModel):
                model.toggle_row_check(idx.row())
                return
        super().keyPressEvent(event)


class PreviewView(QWidget):
    """预览列表 / 分组视图、筛选搜索、审批确认与安全执行页。"""

    def __init__(
        self,
        state: AppState,
        *,
        on_generate_plan: Callable[[str, str, bool, str, str], None],
        on_execute_plan: Callable[[], None],
        on_bind_library_mapping: Callable[[str, str], None],
        on_export_preview_plan: Callable[[], None] | None = None,
        initial_target_dir: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.app_state = state
        self._on_generate_plan = on_generate_plan
        self._on_execute_plan = on_execute_plan
        self._on_bind_library_mapping = on_bind_library_mapping
        self._on_export_preview_plan = on_export_preview_plan
        self._palette: ThemePalette = LIGHT_PALETTE

        # 搜索框 120ms 防抖
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(120)
        self._search_timer.timeout.connect(self.render_preview)

        self._model = PreviewListModel(state, self)
        self._model.selection_changed.connect(self._update_summary_chrome)
        self._delegate = PreviewItemDelegate(self._palette, self)

        self._build_ui(initial_target_dir)

    def _build_ui(self, initial_target_dir: str) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        root.addWidget(
            build_page_header(
                "预览与整理",
                "先看清每个文件的去向，确认无误后再整理；支持上万文件流畅滚动，随时一键撤销。",
            )
        )

        # ---- 配置卡片 ----
        cfg_card = SurfaceCard()
        cfg_layout = QVBoxLayout(cfg_card)
        cfg_layout.setContentsMargins(16, 14, 16, 14)
        cfg_layout.setSpacing(10)

        # 目标目录行
        dest_row = QHBoxLayout()
        dest_row.setSpacing(8)
        dest_lbl = QLabel("整理到")
        dest_lbl.setFont(ui_font(9.5, semibold=True))
        dest_lbl.setProperty("textRole", "secondary")
        dest_row.addWidget(dest_lbl)

        self.target_dir_entry = QLineEdit()
        self.target_dir_entry.setPlaceholderText("留空则在当前文件夹内整理；也可选择其他位置或已分类好的文件夹...")
        if initial_target_dir:
            self.target_dir_entry.setText(initial_target_dir)
        dest_row.addWidget(self.target_dir_entry, 1)

        choose_btn = set_button_role(QPushButton("选择位置"), "compact")
        choose_btn.clicked.connect(self._choose_target_dir)
        dest_row.addWidget(choose_btn)

        open_btn = set_button_role(QPushButton("打开位置"), "compact")
        open_btn.clicked.connect(self._open_target_dir)
        dest_row.addWidget(open_btn)

        clear_btn = set_button_role(QPushButton("清空"), "ghost")
        clear_btn.clicked.connect(self.target_dir_entry.clear)
        dest_row.addWidget(clear_btn)
        cfg_layout.addLayout(dest_row)

        # 模式与 AI 策略行
        opt_row = QHBoxLayout()
        opt_row.setSpacing(10)

        self.mode_combo = QComboBox()
        self.mode_combo.addItems(list(ORGANIZE_MODE_LABELS.values()))
        self.mode_combo.setMinimumWidth(156)
        default_mode_label = ORGANIZE_MODE_LABELS.get(
            self.app_state.user_settings.default_organize_mode,
            ORGANIZE_MODE_LABELS["type"],
        )
        self.mode_combo.setCurrentText(default_mode_label)
        opt_row.addWidget(self.mode_combo)

        default_lib = self.app_state.user_settings.default_library_mode
        self.library_mode_cb = QCheckBox("按已有分类归档（不改动已有文件）")
        self.library_mode_cb.setChecked(default_lib)
        self.library_mode_cb.toggled.connect(self._on_library_mode_toggled)
        opt_row.addWidget(self.library_mode_cb)
        if default_lib:
            self.mode_combo.setEnabled(False)

        self.ai_scope_combo = QComboBox()
        self.ai_scope_combo.addItems(list(AI_SCOPE_LABELS.values()))
        self.ai_scope_combo.setMinimumWidth(214)
        default_ai_scope = self.app_state.user_settings.ai_scope
        self.ai_scope_combo.setCurrentText(AI_SCOPE_LABELS.get(default_ai_scope, AI_SCOPE_LABELS["smart"]))
        self.ai_scope_combo.currentTextChanged.connect(self._on_ai_scope_changed)
        opt_row.addWidget(self.ai_scope_combo)
        opt_row.addStretch(1)
        cfg_layout.addLayout(opt_row)

        # 一句话偏好行
        pref_row = QHBoxLayout()
        pref_row.setSpacing(8)
        pref_lbl = QLabel("整理偏好")
        pref_lbl.setFont(ui_font(9.5, semibold=True))
        pref_lbl.setProperty("textRole", "secondary")
        pref_row.addWidget(pref_lbl)

        self.ai_instruction_entry = QLineEdit()
        self.ai_instruction_entry.setPlaceholderText("可选一句话告诉 AI 怎么分，例如：按课程和项目归档、发票与合同单独放...")
        if self.app_state.user_settings.ai_custom_instruction:
            self.ai_instruction_entry.setText(self.app_state.user_settings.ai_custom_instruction)
        self.ai_instruction_entry.setEnabled(default_ai_scope != "off")
        pref_row.addWidget(self.ai_instruction_entry, 1)

        clear_pref_btn = set_button_role(QPushButton("清空"), "ghost")
        clear_pref_btn.clicked.connect(self.ai_instruction_entry.clear)
        pref_row.addWidget(clear_pref_btn)
        cfg_layout.addLayout(pref_row)

        # 操作按钮行
        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        self.cleanup_source_cb = QCheckBox("整理后清理变空的原文件夹")
        self.cleanup_source_cb.setToolTip("仅清理本次移走过文件的空文件夹，不会误删其他空目录")
        self.cleanup_source_cb.setChecked(self.app_state.user_settings.cleanup_empty_source_dirs)
        act_row.addWidget(self.cleanup_source_cb)
        act_row.addStretch(1)

        self.export_plan_btn = set_button_role(QPushButton("导出预览方案"), "secondary")
        self.export_plan_btn.clicked.connect(self._trigger_export_preview_plan)
        act_row.addWidget(self.export_plan_btn)

        self.generate_btn = set_button_role(QPushButton("生成预览方案"), "tonal")
        self.generate_btn.clicked.connect(self.trigger_generate)
        act_row.addWidget(self.generate_btn)

        self.exec_btn = set_button_role(QPushButton("开始安全整理"), "primary")
        self.exec_btn.clicked.connect(self._on_execute_plan)
        act_row.addWidget(self.exec_btn)
        cfg_layout.addLayout(act_row)
        root.addWidget(cfg_card)

        # ---- 状态提示条 ----
        notice_bar = SurfaceCard(role="noticeBar")
        notice_layout = QHBoxLayout(notice_bar)
        notice_layout.setContentsMargins(14, 7, 14, 7)
        self.notice_label = QLabel("提示：生成方案后可筛选查看、切换「按文件夹分组」，并逐个勾选要整理的文件。")
        self.notice_label.setFont(ui_font(9.0))
        self.notice_label.setProperty("textRole", "secondary")
        self.notice_label.setWordWrap(True)
        notice_layout.addWidget(self.notice_label, 1)
        root.addWidget(notice_bar)

        # ---- 待确认新建目录审批栏 ----
        self.approval_bar = SurfaceCard(role="approvalBar")
        approval_layout = QVBoxLayout(self.approval_bar)
        approval_layout.setContentsMargins(14, 10, 14, 10)
        approval_layout.setSpacing(8)

        approval_top = QHBoxLayout()
        approval_top.setSpacing(8)
        self.approval_label = QLabel("")
        self.approval_label.setFont(ui_font(9.2, semibold=True))
        approval_top.addWidget(self.approval_label, 1)

        allow_btn = set_button_role(QPushButton("允许新建缺失文件夹"), "warnSolid")
        allow_btn.clicked.connect(lambda: self._set_new_dir_approval(True))
        approval_top.addWidget(allow_btn)

        skip_btn = set_button_role(QPushButton("跳过未确认项"), "warnOutline")
        skip_btn.clicked.connect(lambda: self._set_new_dir_approval(False))
        approval_top.addWidget(skip_btn)
        approval_layout.addLayout(approval_top)

        self.mapping_row_widget = QWidget()
        mapping_row = QHBoxLayout(self.mapping_row_widget)
        mapping_row.setContentsMargins(0, 0, 0, 0)
        mapping_row.setSpacing(6)
        map_hint = QLabel("以后这类文件都放进（记住选择）：")
        map_hint.setFont(ui_font(8.8, semibold=True))
        mapping_row.addWidget(map_hint)

        self.map_pending_combo = QComboBox()
        self.map_pending_combo.setMinimumWidth(132)
        mapping_row.addWidget(self.map_pending_combo)

        arrow_lbl = QLabel("→")
        arrow_lbl.setFont(ui_font(9.5, bold=True))
        mapping_row.addWidget(arrow_lbl)

        self.map_target_combo = QComboBox()
        self.map_target_combo.setMinimumWidth(160)
        mapping_row.addWidget(self.map_target_combo)

        bind_btn = set_button_role(QPushButton("绑定并记住"), "primary")
        bind_btn.setMinimumHeight(28)
        bind_btn.clicked.connect(self._trigger_bind_mapping)
        mapping_row.addWidget(bind_btn)
        mapping_row.addStretch(1)
        approval_layout.addWidget(self.mapping_row_widget)
        self.approval_bar.hide()
        root.addWidget(self.approval_bar)

        # ---- 筛选、搜索与视图切换栏 ----
        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        self.filter_buttons: dict[str, QPushButton] = {}
        for fkey, label in (("all", "全部"), ("move", "直接整理"), ("approval", "待确认"), ("dup", "重复文件")):
            btn = set_button_role(QPushButton(label), "filter", active=(fkey == "all"))
            btn.clicked.connect(lambda _c=False, k=fkey: self.set_filter(k))
            filter_row.addWidget(btn)
            self.filter_buttons[fkey] = btn

        self.search_entry = QLineEdit()
        self.search_entry.setClearButtonEnabled(True)
        self.search_entry.setPlaceholderText("搜索文件名或分类...")
        self.search_entry.setMinimumHeight(30)
        self.search_entry.setMinimumWidth(140)
        self.search_entry.textChanged.connect(lambda _t: self._search_timer.start())
        filter_row.addWidget(self.search_entry, 1)

        default_view = "grouped" if self.app_state.user_settings.default_preview_view == "grouped" else "list"
        self.app_state.preview_view_mode = default_view  # type: ignore[assignment]
        self.view_mode_switch = SegmentedControl(
            [("list", "列表"), ("grouped", "分组")],
            initial_key=default_view,
        )
        self.view_mode_switch.changed.connect(self._on_view_mode_change)
        filter_row.addWidget(self.view_mode_switch)

        sel_all_btn = set_button_role(QPushButton("全选"), "ghost")
        sel_all_btn.setStyleSheet("padding: 0 6px;")
        sel_all_btn.clicked.connect(lambda: self._toggle_filtered_selection(True))
        filter_row.addWidget(sel_all_btn)

        sel_none_btn = set_button_role(QPushButton("全不选"), "ghost")
        sel_none_btn.setStyleSheet("padding: 0 6px;")
        sel_none_btn.clicked.connect(lambda: self._toggle_filtered_selection(False))
        filter_row.addWidget(sel_none_btn)
        root.addLayout(filter_row)

        # ---- 执行进度条（执行时展示） ----
        self.progress_frame = SurfaceCard()
        prog_layout = QVBoxLayout(self.progress_frame)
        prog_layout.setContentsMargins(14, 10, 14, 12)
        prog_layout.setSpacing(6)
        self.progress_label = QLabel("准备整理...")
        self.progress_label.setFont(ui_font(9.2, semibold=True))
        prog_layout.addWidget(self.progress_label)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        prog_layout.addWidget(self.progress_bar)
        self.progress_frame.hide()
        root.addWidget(self.progress_frame)

        # ---- 主列表卡片 ----
        list_card = SurfaceCard()
        list_layout = QVBoxLayout(list_card)
        list_layout.setContentsMargins(10, 8, 10, 8)
        list_layout.setSpacing(6)

        legend_row = QHBoxLayout()
        legend_row.setContentsMargins(6, 2, 6, 2)
        legend_row.setSpacing(8)
        legend_title = QLabel("配色说明")
        legend_title.setFont(ui_font(8.5, semibold=True))
        legend_title.setProperty("textRole", "muted")
        legend_row.addWidget(legend_title)
        legend_row.addWidget(BadgeLabel("● 放入已有文件夹", "match"))
        legend_row.addWidget(BadgeLabel("● 将新建文件夹", "warn"))
        legend_row.addWidget(BadgeLabel("● 重复文件整理", "dup"))
        legend_row.addStretch(1)
        list_layout.addLayout(legend_row)

        divider = QFrame()
        divider.setObjectName("LegendDivider")
        list_layout.addWidget(divider)

        self.list_stack = QStackedWidget()
        self.empty_label = QLabel("还没有整理方案。请先扫描文件夹，再点击「生成预览方案」。")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setFont(ui_font(10.0))
        self.empty_label.setProperty("textRole", "secondary")
        self.empty_label.setWordWrap(True)
        self.list_stack.addWidget(self.empty_label)

        self.list_view = _PreviewListView()
        self.list_view.setModel(self._model)
        self.list_view.setItemDelegate(self._delegate)
        self.list_view.setMouseTracking(True)
        self.list_view.setUniformItemSizes(False)
        self.list_view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_view.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.list_view.setResizeMode(QListView.ResizeMode.Adjust)
        self.list_view.setSpacing(0)
        self.list_stack.addWidget(self.list_view)

        list_layout.addWidget(self.list_stack, 1)
        root.addWidget(list_card, 1)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._delegate.set_palette(palette)
        self.approval_label.setStyleSheet(f"color: {palette.warn_pill_fg};")
        self.list_view.viewport().update()

    # ---------- 供主窗口/设置页调用的同步接口 ----------
    def set_mode_value(self, mode_key: str) -> None:
        self.mode_combo.setCurrentText(ORGANIZE_MODE_LABELS.get(mode_key, ORGANIZE_MODE_LABELS["type"]))

    def set_cleanup_source_dirs(self, enabled: bool) -> None:
        self.cleanup_source_cb.setChecked(enabled)

    def set_default_preview_view(self, mode: str) -> None:
        normalized = "grouped" if mode == "grouped" else "list"
        self.app_state.preview_view_mode = normalized  # type: ignore[assignment]
        self.view_mode_switch.set_value(normalized)
        if self.app_state.current_plans:
            self.render_preview()

    def set_default_library_mode(self, enabled: bool) -> None:
        self.library_mode_cb.setChecked(enabled)
        self._on_library_mode_toggled(enabled)

    def should_cleanup_source_dirs(self) -> bool:
        return self.cleanup_source_cb.isChecked()

    def set_ai_scope(self, scope: str) -> None:
        normalized = scope if scope in AI_SCOPE_LABELS else "smart"
        self.ai_scope_combo.setCurrentText(AI_SCOPE_LABELS[normalized])
        self._on_ai_scope_changed(AI_SCOPE_LABELS[normalized])

    def set_generating_stage(self, message: str) -> None:
        self.notice_label.setText(message)

    def set_generating(self, running: bool) -> None:
        self.generate_btn.setEnabled(not running)
        self.generate_btn.setText("生成中..." if running else "生成预览方案")
        self.export_plan_btn.setEnabled(not running)
        self.exec_btn.setEnabled(not running)
        if running:
            self.notice_label.setText("正在分析文件并生成整理方案，请稍候...")

    def show_empty(self, message: str) -> None:
        self.approval_bar.hide()
        self._model.clear()
        if not self.app_state.current_plans:
            labels = {"all": "全部", "move": "直接整理", "approval": "待确认", "dup": "重复文件"}
            for key, btn in self.filter_buttons.items():
                btn.setText(labels[key])
            self.notice_label.setText(message)
        self.empty_label.setText(message)
        self.list_stack.setCurrentIndex(0)

    def set_filter(self, key: str) -> None:
        self.app_state.preview_filter = key
        for name, btn in self.filter_buttons.items():
            set_button_role(btn, "filter", active=(name == key))
        self.render_preview()

    def trigger_generate(self) -> None:
        self._on_generate_plan(
            self.target_dir_entry.text().strip(),
            ORGANIZE_LABEL_TO_MODE.get(self.mode_combo.currentText(), "type"),
            self.library_mode_cb.isChecked(),
            AI_LABEL_TO_SCOPE.get(self.ai_scope_combo.currentText(), "smart"),
            self.ai_instruction_entry.text().strip(),
        )

    def render_preview(self, notice: str | None = None) -> None:
        if notice is not None:
            self.app_state.last_notice = notice
        if not self.app_state.last_scan:
            return

        self._update_summary_chrome()
        out_root = self.app_state.target_dir or self.app_state.last_scan.root_dir
        keyword = self.search_entry.text()
        filtered = self.app_state.filtered_plans(keyword)
        if not filtered:
            self._model.clear()
            self.empty_label.setText("当前筛选条件下没有匹配的文件。")
            self.list_stack.setCurrentIndex(0)
            return

        self._model.rebuild(out_root=out_root, keyword=keyword)
        self.list_stack.setCurrentIndex(1)

    def set_executing(self, running: bool, total: int = 0) -> None:
        self.exec_btn.setEnabled(not running)
        self.exec_btn.setText("整理中..." if running else "开始安全整理")
        self.generate_btn.setEnabled(not running)
        self.export_plan_btn.setEnabled(not running)
        if running:
            self.progress_bar.setValue(0)
            self.progress_label.setText(f"正在整理文件：0 / {total}")
            self.progress_frame.show()
        else:
            self.progress_frame.hide()

    def update_progress(self, current: int, total: int, message: str) -> None:
        ratio = current / total if total > 0 else 1.0
        self.progress_bar.setValue(int(min(1.0, max(0.0, ratio)) * 1000))
        self.progress_label.setText(f"已整理 {current}/{total} · {message}")

    # ---------- 内部交互 ----------
    def _on_ai_scope_changed(self, text: str) -> None:
        enabled = AI_LABEL_TO_SCOPE.get(text, "smart") != "off"
        self.ai_instruction_entry.setEnabled(enabled)

    def _on_library_mode_toggled(self, is_lib: bool) -> None:
        self.mode_combo.setEnabled(not is_lib)
        if is_lib:
            self.notice_label.setText("已开启「按已有分类归档」：将按你现有的分类文件夹整理，绝不改动原有文件。")
        else:
            self.notice_label.setText("已切换回普通整理模式：可按文件类型、年月或 AI 智能方式整理。")

    def _on_view_mode_change(self, key: str) -> None:
        self.app_state.preview_view_mode = "grouped" if key == "grouped" else "list"
        self.render_preview()

    def _choose_target_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "选择整理后的存放文件夹")
        if chosen:
            self.target_dir_entry.setText(chosen)

    def _open_target_dir(self) -> None:
        raw = self.target_dir_entry.text().strip()
        target = Path(raw) if raw else (self.app_state.target_dir or self.app_state.selected_dir)
        if target is None:
            QMessageBox.warning(self, "提示", "请先选择整理后的存放文件夹或先完成扫描。")
            return
        if not open_in_file_manager(target):
            QMessageBox.critical(self, "无法打开", f"文件夹不存在或无法打开：{target}")

    def _trigger_export_preview_plan(self) -> None:
        if self._on_export_preview_plan is not None:
            self._on_export_preview_plan()

    def _toggle_filtered_selection(self, selected: bool) -> None:
        for p in self.app_state.filtered_plans(self.search_entry.text()):
            p.selected = selected
            if p.requires_new_dir:
                p.user_approved = selected
        self._model.refresh_all_visuals()
        self._update_summary_chrome()

    def _set_new_dir_approval(self, approved: bool) -> None:
        if not self.app_state.current_plans or not self.app_state.last_scan:
            return
        for p in self.app_state.current_plans:
            if p.requires_new_dir:
                p.user_approved = approved
                p.selected = approved
        notice = "已允许新建缺失文件夹，整理时会自动创建。" if approved else "已跳过所有需要新建文件夹的文件。"
        self.app_state.last_notice = notice
        self._model.refresh_all_visuals()
        self._update_summary_chrome()

    def _trigger_bind_mapping(self) -> None:
        pending_cat = self.map_pending_combo.currentText().strip()
        target_dir = self.map_target_combo.currentText().strip()
        if not pending_cat or not target_dir:
            return
        self._on_bind_library_mapping(pending_cat, target_dir)

    def _update_summary_chrome(self) -> None:
        pending_new_dirs = self.app_state.pending_new_dir_names()
        library_dirs = self.app_state.allowed_library_dir_names()
        if pending_new_dirs:
            self.approval_label.setText(f"待确认：目标位置缺少「{'、'.join(pending_new_dirs)}」文件夹（默认跳过）")
            self.approval_label.setStyleSheet(f"color: {self._palette.warn_pill_fg};")
            if library_dirs:
                prev_pending = self.map_pending_combo.currentText()
                self.map_pending_combo.clear()
                self.map_pending_combo.addItems(pending_new_dirs)
                if prev_pending in pending_new_dirs:
                    self.map_pending_combo.setCurrentText(prev_pending)

                prev_target = self.map_target_combo.currentText()
                self.map_target_combo.clear()
                self.map_target_combo.addItems(library_dirs)
                if prev_target in library_dirs:
                    self.map_target_combo.setCurrentText(prev_target)
                self.mapping_row_widget.show()
            else:
                self.mapping_row_widget.hide()
            self.approval_bar.show()
        else:
            self.mapping_row_widget.hide()
            self.approval_bar.hide()

        selected_count = sum(1 for p in self.app_state.current_plans if p.selected)
        prefix = self.app_state.last_notice or "已生成整理方案"
        self.notice_label.setText(f"{prefix}  ·  共 {len(self.app_state.current_plans)} 项，已勾选 {selected_count} 项")

        counts = self.app_state.filter_counts()
        labels = {"all": "全部", "move": "直接整理", "approval": "待确认", "dup": "重复文件"}
        for key, btn in self.filter_buttons.items():
            btn.setText(f"{labels[key]} {counts[key]}")
