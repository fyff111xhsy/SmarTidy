"""页面 2：预览方案与安全执行视图（支持列表/目录分组切换、局部无闪烁勾选与理由展示）。"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from core.models import PlanItem
from ui import theme
from ui.components.widgets import (
    AI_LABEL_TO_SCOPE,
    AI_SCOPE_LABELS,
    ORGANIZE_LABEL_TO_MODE,
    ORGANIZE_MODE_LABELS,
    build_page_header,
    build_surface_card,
    format_size,
    make_badge,
    make_destination_pill,
    open_in_file_manager,
)
from ui.state import (
    AppState,
    format_target_dir_label,
    humanize_ui_text,
    plan_needs_new_dir,
)


class PreviewView(ctk.CTkFrame):
    """预览卡片列表、目录分组视图、筛选搜索、审批与执行页。"""

    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        state: AppState,
        *,
        on_generate_plan: Callable[[str, str, bool, str, str], None],
        on_execute_plan: Callable[[], None],
        on_bind_library_mapping: Callable[[str, str], None],
        on_export_preview_plan: Callable[[], None] | None = None,
        initial_target_dir: str = "",
    ) -> None:
        super().__init__(parent, fg_color="transparent")
        self.app_state = state
        self._on_generate_plan = on_generate_plan
        self._on_execute_plan = on_execute_plan
        self._on_bind_library_mapping = on_bind_library_mapping
        self._on_export_preview_plan = on_export_preview_plan
        # 保存已渲染单行的控件引用，用于单条勾选时的局部无闪烁更新（B4）
        self._row_refs: dict[int, tuple[ctk.CTkFrame, ctk.CTkLabel, ctk.BooleanVar, bool]] = {}

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(6, weight=1)
        self._build_ui(initial_target_dir)

    def _build_ui(self, initial_target_dir: str) -> None:
        build_page_header(
            self,
            "预览与整理",
            "先看清每个文件的去向，确认无误后再整理；随时可一键撤销。",
        ).grid(row=0, column=0, sticky="ew", pady=(0, 12))

        cfg_card = build_surface_card(self)
        cfg_card.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        cfg_card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            cfg_card,
            text="整理到",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=theme.COLOR_TEXT_SECONDARY,
        ).grid(row=0, column=0, padx=(14, 8), pady=(12, 6), sticky="w")
        self.target_dir_entry = ctk.CTkEntry(
            cfg_card,
            height=34,
            corner_radius=theme.RADIUS_INPUT,
            border_color=theme.COLOR_BORDER,
            placeholder_text="留空则在当前文件夹内整理；也可选择整理到其他位置或已分类好的文件夹...",
        )
        self.target_dir_entry.grid(row=0, column=1, padx=4, pady=(12, 6), sticky="ew")
        if initial_target_dir:
            self.target_dir_entry.insert(0, initial_target_dir)

        ctk.CTkButton(
            cfg_card,
            text="选择位置",
            width=80,
            height=34,
            corner_radius=theme.RADIUS_BTN,
            fg_color=theme.COLOR_SURFACE_MUTED,
            hover_color=theme.COLOR_BORDER,
            text_color=theme.COLOR_TEXT,
            command=self._choose_target_dir,
        ).grid(row=0, column=2, padx=(6, 4), pady=(12, 6))
        ctk.CTkButton(
            cfg_card,
            text="打开位置",
            width=76,
            height=34,
            corner_radius=theme.RADIUS_BTN,
            fg_color="transparent",
            hover_color=theme.COLOR_SURFACE_MUTED,
            text_color=theme.COLOR_TEXT_SECONDARY,
            border_width=1,
            border_color=theme.COLOR_BORDER,
            command=self._open_target_dir,
        ).grid(row=0, column=3, padx=(0, 4), pady=(12, 6))
        ctk.CTkButton(
            cfg_card,
            text="清空",
            width=50,
            height=34,
            corner_radius=theme.RADIUS_BTN,
            fg_color="transparent",
            hover_color=theme.COLOR_SURFACE_MUTED,
            text_color=theme.COLOR_TEXT_SECONDARY,
            command=lambda: self.target_dir_entry.delete(0, "end"),
        ).grid(row=0, column=4, padx=(0, 12), pady=(12, 6))

        opt_row = ctk.CTkFrame(cfg_card, fg_color="transparent")
        opt_row.grid(row=1, column=0, columnspan=5, sticky="ew", padx=14, pady=(4, 4))

        default_mode_label = ORGANIZE_MODE_LABELS.get(
            self.app_state.user_settings.default_organize_mode,
            ORGANIZE_MODE_LABELS["type"],
        )
        self.mode_var = ctk.StringVar(value=default_mode_label)
        self.mode_menu = ctk.CTkOptionMenu(
            opt_row,
            variable=self.mode_var,
            values=list(ORGANIZE_MODE_LABELS.values()),
            width=156,
            height=32,
            corner_radius=theme.RADIUS_BTN,
        )
        self.mode_menu.pack(side="left", padx=(0, 12))

        default_lib = self.app_state.user_settings.default_library_mode
        self.library_mode_var = ctk.BooleanVar(value=default_lib)
        ctk.CTkCheckBox(
            opt_row,
            text="按已有分类归档（不改动已有文件）",
            variable=self.library_mode_var,
            font=ctk.CTkFont(size=12),
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=theme.RADIUS_CHECKBOX,
            command=self._on_library_mode_toggled,
        ).pack(side="left", padx=(0, 14))
        if default_lib:
            self.mode_menu.configure(state="disabled")

        default_ai_scope = self.app_state.user_settings.ai_scope
        default_ai_label = AI_SCOPE_LABELS.get(default_ai_scope, AI_SCOPE_LABELS["smart"])
        self.ai_scope_var = ctk.StringVar(value=default_ai_label)
        self.ai_scope_menu = ctk.CTkOptionMenu(
            opt_row,
            variable=self.ai_scope_var,
            values=list(AI_SCOPE_LABELS.values()),
            width=216,
            height=32,
            corner_radius=theme.RADIUS_BTN,
            command=self._on_ai_scope_changed,
        )
        self.ai_scope_menu.pack(side="left", padx=(0, 8))

        ai_pref_row = ctk.CTkFrame(cfg_card, fg_color="transparent")
        ai_pref_row.grid(row=2, column=0, columnspan=5, sticky="ew", padx=14, pady=(2, 4))
        ai_pref_row.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            ai_pref_row,
            text="整理偏好",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=theme.COLOR_TEXT_SECONDARY,
        ).grid(row=0, column=0, padx=(0, 8), sticky="w")
        self.ai_instruction_entry = ctk.CTkEntry(
            ai_pref_row,
            height=30,
            corner_radius=theme.RADIUS_INPUT,
            border_color=theme.COLOR_BORDER,
            placeholder_text="可选一句话告诉 AI 怎么分，例如：按课程和项目归档、发票与合同单独放...",
        )
        self.ai_instruction_entry.grid(row=0, column=1, padx=(0, 6), sticky="ew")
        if self.app_state.user_settings.ai_custom_instruction:
            self.ai_instruction_entry.insert(0, self.app_state.user_settings.ai_custom_instruction)
        if default_ai_scope == "off":
            self.ai_instruction_entry.configure(state="disabled")
        ctk.CTkButton(
            ai_pref_row,
            text="清空",
            width=48,
            height=30,
            corner_radius=theme.RADIUS_BADGE,
            fg_color="transparent",
            hover_color=theme.COLOR_SURFACE_MUTED,
            text_color=theme.COLOR_TEXT_SECONDARY,
            command=lambda: self.ai_instruction_entry.delete(0, "end"),
        ).grid(row=0, column=2)

        action_row = ctk.CTkFrame(cfg_card, fg_color="transparent")
        action_row.grid(row=3, column=0, columnspan=5, sticky="ew", padx=14, pady=(2, 12))

        self.cleanup_source_var = ctk.BooleanVar(
            value=self.app_state.user_settings.cleanup_empty_source_dirs
        )
        ctk.CTkCheckBox(
            action_row,
            text="整理后自动删除变空的原文件夹（仅清理本次移走过文件的空文件夹）",
            variable=self.cleanup_source_var,
            font=ctk.CTkFont(size=12),
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=theme.RADIUS_CHECKBOX,
        ).pack(side="left")

        self.exec_btn = ctk.CTkButton(
            action_row,
            text="开始安全整理",
            width=116,
            height=34,
            corner_radius=theme.RADIUS_BTN,
            fg_color=theme.COLOR_PRIMARY,
            hover_color=theme.COLOR_PRIMARY_HOVER,
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._on_execute_plan,
        )
        self.exec_btn.pack(side="right")

        self.generate_btn = ctk.CTkButton(
            action_row,
            text="生成预览方案",
            width=112,
            height=34,
            corner_radius=theme.RADIUS_BTN,
            fg_color=theme.NAV_ACTIVE_BG,
            hover_color=theme.COLOR_BORDER,
            text_color=theme.NAV_ACTIVE_FG,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.trigger_generate,
        )
        self.generate_btn.pack(side="right", padx=(0, 8))

        self.export_plan_btn = ctk.CTkButton(
            action_row,
            text="导出预览方案",
            width=108,
            height=34,
            corner_radius=theme.RADIUS_BTN,
            fg_color=theme.COLOR_SURFACE_MUTED,
            hover_color=theme.COLOR_BORDER,
            text_color=theme.COLOR_TEXT,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._trigger_export_preview_plan,
        )
        self.export_plan_btn.pack(side="right", padx=(0, 8))

        self.notice_bar = ctk.CTkLabel(
            self,
            text="提示：生成方案后可以筛选查看、切换「按文件夹分组」，并逐个勾选要整理的文件。",
            anchor="w",
            fg_color=theme.COLOR_SURFACE_MUTED,
            text_color=theme.COLOR_TEXT_SECONDARY,
            corner_radius=theme.RADIUS_ROW,
            font=ctk.CTkFont(size=12),
            height=34,
            padx=14,
        )
        self.notice_bar.grid(row=2, column=0, sticky="ew", pady=(0, 8))

        # “确认新建文件夹”审批栏（顶部批量确认 + 按分类快速记住对应文件夹）
        self.approval_bar = ctk.CTkFrame(
            self,
            fg_color=theme.CARD_NEW_DIR_BG,
            corner_radius=theme.RADIUS_ROW,
            border_width=1,
            border_color=theme.CARD_PENDING_BORDER,
        )
        self.approval_bar.grid_columnconfigure(0, weight=1)

        approval_top = ctk.CTkFrame(self.approval_bar, fg_color="transparent")
        approval_top.grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 4))
        approval_top.grid_columnconfigure(0, weight=1)

        self.approval_label = ctk.CTkLabel(
            approval_top,
            text="",
            anchor="w",
            text_color=theme.DEST_NEW_FG,
            font=ctk.CTkFont(size=12, weight="bold"),
        )
        self.approval_label.grid(row=0, column=0, sticky="ew")
        ctk.CTkButton(
            approval_top,
            text="跳过未确认项",
            width=100,
            height=28,
            corner_radius=theme.RADIUS_BADGE,
            fg_color="transparent",
            hover_color=theme.COLOR_BORDER,
            text_color=theme.DEST_NEW_FG,
            border_width=1,
            border_color=theme.CARD_PENDING_BORDER,
            command=lambda: self._set_new_dir_approval(False),
        ).grid(row=0, column=2, padx=(6, 0))
        ctk.CTkButton(
            approval_top,
            text="允许新建缺失文件夹",
            width=136,
            height=28,
            corner_radius=theme.RADIUS_BADGE,
            fg_color=theme.BADGE_WARN_FG,
            hover_color="#92400E",
            text_color="#FFFFFF",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda: self._set_new_dir_approval(True),
        ).grid(row=0, column=1, padx=(8, 0))

        self.mapping_row = ctk.CTkFrame(self.approval_bar, fg_color="transparent")
        ctk.CTkLabel(
            self.mapping_row,
            text="以后这类文件都放进（记住选择）：",
            text_color=theme.DEST_NEW_FG,
            font=ctk.CTkFont(size=11, weight="bold"),
        ).pack(side="left", padx=(0, 6))
        self.map_pending_var = ctk.StringVar(value="")
        self.map_pending_menu = ctk.CTkOptionMenu(
            self.mapping_row,
            variable=self.map_pending_var,
            values=[""],
            width=128,
            height=28,
            corner_radius=theme.RADIUS_BADGE,
            font=ctk.CTkFont(size=11),
        )
        self.map_pending_menu.pack(side="left")
        ctk.CTkLabel(
            self.mapping_row,
            text="→",
            text_color=theme.DEST_NEW_FG,
            font=ctk.CTkFont(size=12, weight="bold"),
        ).pack(side="left", padx=6)
        self.map_target_var = ctk.StringVar(value="")
        self.map_target_menu = ctk.CTkOptionMenu(
            self.mapping_row,
            variable=self.map_target_var,
            values=[""],
            width=158,
            height=28,
            corner_radius=theme.RADIUS_BADGE,
            font=ctk.CTkFont(size=11),
        )
        self.map_target_menu.pack(side="left")
        ctk.CTkButton(
            self.mapping_row,
            text="绑定并记住",
            width=88,
            height=28,
            corner_radius=theme.RADIUS_BADGE,
            fg_color=theme.COLOR_PRIMARY,
            hover_color=theme.COLOR_PRIMARY_HOVER,
            text_color="#FFFFFF",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._trigger_bind_mapping,
        ).pack(side="left", padx=(8, 0))

        # 搜索 + 状态筛选 + 视图模式切换工具栏
        filter_bar = ctk.CTkFrame(self, fg_color="transparent")
        filter_bar.grid(row=4, column=0, sticky="ew", pady=(0, 8))
        filter_bar.grid_columnconfigure(4, weight=1)

        self.filter_buttons: dict[str, ctk.CTkButton] = {}
        filters = [
            ("all", "全部"),
            ("move", "直接整理"),
            ("approval", "待确认"),
            ("dup", "重复文件"),
        ]
        for col, (fkey, label) in enumerate(filters):
            btn = ctk.CTkButton(
                filter_bar,
                text=label,
                width=78,
                height=30,
                corner_radius=theme.RADIUS_BADGE,
                font=ctk.CTkFont(size=12, weight="bold"),
                fg_color=theme.NAV_ACTIVE_BG if fkey == "all" else theme.COLOR_SURFACE,
                hover_color=theme.COLOR_SURFACE_MUTED,
                text_color=theme.NAV_ACTIVE_FG if fkey == "all" else theme.COLOR_TEXT_SECONDARY,
                border_width=1,
                border_color=theme.COLOR_BORDER,
                command=lambda k=fkey: self.set_filter(k),
            )
            btn.grid(row=0, column=col, padx=(0, 6))
            self.filter_buttons[fkey] = btn

        self.search_var = ctk.StringVar(value="")
        search_entry = ctk.CTkEntry(
            filter_bar,
            textvariable=self.search_var,
            height=30,
            corner_radius=theme.RADIUS_INPUT,
            border_color=theme.COLOR_BORDER,
            placeholder_text="搜索文件名、分类或说明...",
        )
        search_entry.grid(row=0, column=4, padx=(6, 6), sticky="ew")
        search_entry.bind("<KeyRelease>", lambda _e: self._reset_limit_and_render())

        default_view = self.app_state.user_settings.default_preview_view
        self.app_state.preview_view_mode = default_view
        self.view_mode_switch = ctk.CTkSegmentedButton(
            filter_bar,
            values=["列表", "按文件夹分组"],
            command=self._on_view_mode_change,
            height=30,
            corner_radius=theme.RADIUS_BTN,
            font=ctk.CTkFont(size=12),
            selected_color=theme.COLOR_PRIMARY,
            selected_hover_color=theme.COLOR_PRIMARY_HOVER,
        )
        self.view_mode_switch.set("按文件夹分组" if default_view == "grouped" else "列表")
        self.view_mode_switch.grid(row=0, column=5, padx=(2, 6))

        ctk.CTkButton(
            filter_bar,
            text="全选",
            width=48,
            height=30,
            corner_radius=theme.RADIUS_BADGE,
            fg_color="transparent",
            hover_color=theme.COLOR_SURFACE_MUTED,
            text_color=theme.COLOR_TEXT_SECONDARY,
            command=lambda: self._toggle_filtered_selection(True),
        ).grid(row=0, column=6, padx=(0, 2))
        ctk.CTkButton(
            filter_bar,
            text="全不选",
            width=54,
            height=30,
            corner_radius=theme.RADIUS_BADGE,
            fg_color="transparent",
            hover_color=theme.COLOR_SURFACE_MUTED,
            text_color=theme.COLOR_TEXT_SECONDARY,
            command=lambda: self._toggle_filtered_selection(False),
        ).grid(row=0, column=7)

        list_shell = build_surface_card(self)
        list_shell.grid(row=6, column=0, sticky="nsew")
        list_shell.grid_columnconfigure(0, weight=1)
        list_shell.grid_rowconfigure(1, weight=1)

        # 颜色图例栏：一眼区分已有目录、将新建目录与重复隔离目录
        legend_bar = ctk.CTkFrame(list_shell, fg_color="transparent")
        legend_bar.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 2))
        ctk.CTkLabel(
            legend_bar,
            text="配色说明：",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=theme.COLOR_TEXT_SECONDARY,
        ).pack(side="left", padx=(0, 6))
        make_badge(
            legend_bar,
            "● 放入已有文件夹",
            theme.DEST_EXISTING_BG,
            theme.DEST_EXISTING_FG,
        ).pack(side="left", padx=(0, 6))
        make_badge(
            legend_bar,
            "● 将新建文件夹",
            theme.DEST_NEW_BG,
            theme.DEST_NEW_FG,
        ).pack(side="left", padx=(0, 6))
        make_badge(
            legend_bar,
            "● 重复文件整理",
            theme.DEST_DUP_BG,
            theme.DEST_DUP_FG,
        ).pack(side="left")

        # 执行实时进度条区域（仅在执行过程中显示）
        self.progress_frame = build_surface_card(self)
        self.progress_frame.grid_columnconfigure(0, weight=1)
        self.progress_label = ctk.CTkLabel(
            self.progress_frame,
            text="准备整理...",
            anchor="w",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=theme.COLOR_TEXT,
        )
        self.progress_label.grid(row=0, column=0, padx=14, pady=(10, 4), sticky="ew")
        self.progress_bar = ctk.CTkProgressBar(
            self.progress_frame,
            height=10,
            corner_radius=5,
            progress_color=theme.COLOR_PRIMARY,
            fg_color=theme.COLOR_SURFACE_MUTED,
        )
        self.progress_bar.set(0)
        self.progress_bar.grid(row=1, column=0, padx=14, pady=(0, 12), sticky="ew")

        self.preview_scroll = ctk.CTkScrollableFrame(list_shell, fg_color="transparent")
        self.preview_scroll.grid(row=1, column=0, sticky="nsew", padx=8, pady=(4, 10))
        self.preview_scroll.grid_columnconfigure(0, weight=1)
        self.show_empty("还没有整理方案。请先扫描文件夹，再点击「生成预览方案」。")

    def set_mode_value(self, mode_key: str) -> None:
        """供设置页保存后同步归档方式下拉框的中文显示。"""
        label = ORGANIZE_MODE_LABELS.get(mode_key, ORGANIZE_MODE_LABELS["type"])
        self.mode_var.set(label)

    def set_cleanup_source_dirs(self, enabled: bool) -> None:
        """供设置页保存后同步清理源空目录勾选框。"""
        self.cleanup_source_var.set(enabled)

    def set_default_preview_view(self, mode: str) -> None:
        """供设置页保存后同步默认预览视图切换控件。"""
        normalized = "grouped" if mode == "grouped" else "list"
        self.app_state.preview_view_mode = normalized  # type: ignore[assignment]
        self.view_mode_switch.set("按文件夹分组" if normalized == "grouped" else "列表")
        if self.app_state.current_plans:
            self.render_preview()

    def set_default_library_mode(self, enabled: bool) -> None:
        """供设置页保存后同步默认图书馆模式勾选框。"""
        self.library_mode_var.set(enabled)
        self._on_library_mode_toggled()

    def should_cleanup_source_dirs(self) -> bool:
        return bool(self.cleanup_source_var.get())

    def _get_mode_key(self) -> str:
        return ORGANIZE_LABEL_TO_MODE.get(self.mode_var.get(), "type")

    def _get_ai_scope(self) -> str:
        return AI_LABEL_TO_SCOPE.get(self.ai_scope_var.get(), "smart")

    def _on_ai_scope_changed(self, _value: str) -> None:
        enabled = self._get_ai_scope() != "off"
        self.ai_instruction_entry.configure(state="normal" if enabled else "disabled")

    def set_ai_scope(self, scope: str) -> None:
        """供设置页保存后单向同步 AI 辅助策略下拉框与偏好输入框状态。"""
        normalized = scope if scope in AI_SCOPE_LABELS else "smart"
        self.ai_scope_var.set(AI_SCOPE_LABELS[normalized])
        self._on_ai_scope_changed(AI_SCOPE_LABELS[normalized])

    def set_generating_stage(self, message: str) -> None:
        """后台方案生成期间实时更新阶段进度文案。"""
        self.notice_bar.configure(text=message)

    def _on_library_mode_toggled(self) -> None:
        is_lib = bool(self.library_mode_var.get())
        self.mode_menu.configure(state="disabled" if is_lib else "normal")
        if is_lib:
            self.notice_bar.configure(text="已开启「按已有分类归档」：将按你现有的分类文件夹整理，绝不改动原有文件。")
        else:
            self.notice_bar.configure(text="已切换回普通整理模式：可按文件类型、年月或 AI 智能方式整理。")

    def _on_view_mode_change(self, value: str) -> None:
        self.app_state.preview_view_mode = "grouped" if value == "按文件夹分组" else "list"
        self.render_preview()

    def _choose_target_dir(self) -> None:
        chosen = filedialog.askdirectory(title="选择整理后的存放文件夹")
        if chosen:
            self.target_dir_entry.delete(0, "end")
            self.target_dir_entry.insert(0, chosen)

    def _open_target_dir(self) -> None:
        raw = self.target_dir_entry.get().strip()
        target = Path(raw) if raw else (self.app_state.target_dir or self.app_state.selected_dir)
        if target is None:
            messagebox.showwarning("提示", "请先选择整理后的存放文件夹或先完成扫描。")
            return
        if not open_in_file_manager(target):
            messagebox.showerror("无法打开", f"文件夹不存在或无法打开：{target}")

    def trigger_generate(self) -> None:
        self._on_generate_plan(
            self.target_dir_entry.get().strip(),
            self._get_mode_key(),
            bool(self.library_mode_var.get()),
            self._get_ai_scope(),
            self.ai_instruction_entry.get().strip(),
        )

    def _trigger_export_preview_plan(self) -> None:
        if self._on_export_preview_plan is not None:
            self._on_export_preview_plan()

    def set_generating(self, running: bool) -> None:
        self.generate_btn.configure(
            state="disabled" if running else "normal",
            text="生成中..." if running else "生成预览方案",
        )
        self.export_plan_btn.configure(state="disabled" if running else "normal")
        self.exec_btn.configure(state="disabled" if running else "normal")
        if running:
            self.notice_bar.configure(text="正在分析文件并生成整理方案，请稍候...")

    def show_empty(self, message: str) -> None:
        self.approval_bar.grid_forget()
        self._row_refs.clear()
        for w in self.preview_scroll.winfo_children():
            w.destroy()
        ctk.CTkLabel(
            self.preview_scroll,
            text=message,
            font=ctk.CTkFont(size=13),
            text_color=theme.COLOR_TEXT_SECONDARY,
        ).grid(row=0, column=0, padx=16, pady=48)

    def set_filter(self, key: str) -> None:
        self.app_state.preview_filter = key
        self.app_state.preview_limit = theme.PREVIEW_PAGE_SIZE
        for name, btn in self.filter_buttons.items():
            if name == key:
                btn.configure(fg_color=theme.NAV_ACTIVE_BG, text_color=theme.NAV_ACTIVE_FG)
            else:
                btn.configure(fg_color=theme.COLOR_SURFACE, text_color=theme.COLOR_TEXT_SECONDARY)
        self.render_preview()

    def _reset_limit_and_render(self) -> None:
        self.app_state.preview_limit = theme.PREVIEW_PAGE_SIZE
        self.render_preview()

    def _toggle_filtered_selection(self, selected: bool) -> None:
        for p in self.app_state.filtered_plans(self.search_var.get()):
            p.selected = selected
            if p.requires_new_dir:
                p.user_approved = selected
        self.render_preview()

    def _set_new_dir_approval(self, approved: bool) -> None:
        if not self.app_state.current_plans or not self.app_state.last_scan:
            return
        for p in self.app_state.current_plans:
            if p.requires_new_dir:
                p.user_approved = approved
                p.selected = approved
        notice = "已允许新建缺失文件夹，整理时会自动创建。" if approved else "已跳过所有需要新建文件夹的文件。"
        self.render_preview(notice)

    def _row_palette_for_plan(
        self,
        plan: PlanItem,
        will_create: bool,
    ) -> tuple[tuple[str, str], tuple[str, str], tuple[str, str], tuple[str, str], str]:
        """返回预览卡片与目标目录胶囊的统一语义色：(card_bg, card_border, dest_bg, dest_fg, prefix)。"""
        is_pending = plan.requires_new_dir and not plan.user_approved
        if will_create:
            card_bg = theme.CARD_NEW_DIR_BG
            card_border = theme.CARD_PENDING_BORDER if is_pending else theme.CARD_NEW_DIR_BORDER
            dest_bg = theme.DEST_NEW_BG
            dest_fg = theme.DEST_NEW_FG
            dest_prefix = "📂 新建重复文件区：" if plan.action == "quarantine_duplicate" else "📂 新建并放入："
        elif plan.action == "quarantine_duplicate":
            card_bg = theme.CARD_DUP_BG
            card_border = theme.CARD_DUP_BORDER
            dest_bg = theme.DEST_DUP_BG
            dest_fg = theme.DEST_DUP_FG
            dest_prefix = "📂 放入重复文件区："
        else:
            card_bg = theme.CARD_EXISTING_BG
            card_border = theme.CARD_EXISTING_BORDER
            dest_bg = theme.DEST_EXISTING_BG
            dest_fg = theme.DEST_EXISTING_FG
            dest_prefix = "📂 放入已有文件夹："

        if plan.ai_low_confidence:
            card_border = theme.CARD_PENDING_BORDER
        elif not plan.selected and not is_pending:
            card_border = theme.COLOR_BORDER
        return card_bg, card_border, dest_bg, dest_fg, dest_prefix

    def _badge_style_for_plan(
        self,
        plan: PlanItem,
        will_create: bool = False,
    ) -> tuple[str, tuple[str, str], tuple[str, str]]:
        if plan.requires_new_dir and not plan.user_approved:
            return "待确认新建", theme.BADGE_WARN_BG, theme.BADGE_WARN_FG
        if plan.requires_new_dir and plan.user_approved:
            return "已允许新建", theme.BADGE_AI_BG, theme.BADGE_AI_FG
        if plan.action == "quarantine_duplicate":
            return "重复文件", theme.BADGE_DUP_BG, theme.BADGE_DUP_FG
        if plan.source == "ai":
            pct = f" · {plan.confidence:.0%}" if plan.confidence is not None else ""
            if plan.ai_low_confidence:
                return f"建议核对{pct}", theme.BADGE_WARN_BG, theme.BADGE_WARN_FG
            return f"AI 建议{pct}", theme.BADGE_AI_BG, theme.BADGE_AI_FG
        if plan.source == "mock_ai":
            pct = f" · {plan.confidence:.0%}" if plan.confidence is not None else ""
            if plan.ai_low_confidence:
                return f"建议核对{pct}", theme.BADGE_WARN_BG, theme.BADGE_WARN_FG
            return f"智能识别{pct}", theme.BADGE_AI_BG, theme.BADGE_AI_FG
        if plan.source == "manual":
            return f"手动指定 · {plan.category}", theme.BADGE_AI_BG, theme.BADGE_AI_FG
        if will_create:
            return f"将新建 · {plan.category}", theme.BADGE_WARN_BG, theme.BADGE_WARN_FG
        return f"已有 · {plan.category}", theme.BADGE_MATCH_BG, theme.BADGE_MATCH_FG

    def _trigger_bind_mapping(self) -> None:
        pending_cat = self.map_pending_var.get().strip()
        target_dir = self.map_target_var.get().strip()
        if not pending_cat or not target_dir:
            return
        self._on_bind_library_mapping(pending_cat, target_dir)

    def _update_summary_chrome(self) -> None:
        """局部刷新顶部审批栏、快速映射下拉框、提示计数与筛选按钮角标（不重建卡片列表）。"""
        pending_new_dirs = self.app_state.pending_new_dir_names()
        library_dirs = self.app_state.allowed_library_dir_names()
        if pending_new_dirs:
            self.approval_label.configure(
                text=f"待确认：目标位置缺少「{'、'.join(pending_new_dirs)}」文件夹（默认跳过）"
            )
            if library_dirs:
                self.map_pending_menu.configure(values=pending_new_dirs)
                if self.map_pending_var.get() not in pending_new_dirs:
                    self.map_pending_var.set(pending_new_dirs[0])
                self.map_target_menu.configure(values=library_dirs)
                if self.map_target_var.get() not in library_dirs:
                    self.map_target_var.set(library_dirs[0])
                self.mapping_row.grid(row=1, column=0, sticky="w", padx=12, pady=(0, 8))
            else:
                self.mapping_row.grid_forget()
            self.approval_bar.grid(row=3, column=0, sticky="ew", pady=(0, 8))
        else:
            self.mapping_row.grid_forget()
            self.approval_bar.grid_forget()

        selected_count = sum(1 for p in self.app_state.current_plans if p.selected)
        self.notice_bar.configure(
            text=f"{self.app_state.last_notice}  ·  共 {len(self.app_state.current_plans)} 项，已勾选 {selected_count} 项"
        )

        counts = self.app_state.filter_counts()
        labels = {"all": "全部", "move": "直接整理", "approval": "待确认", "dup": "重复文件"}
        for key, btn in self.filter_buttons.items():
            btn.configure(text=f"{labels[key]} {counts[key]}")

    def render_preview(self, notice: str | None = None) -> None:
        if notice is not None:
            self.app_state.last_notice = notice
        if not self.app_state.last_scan:
            return

        self._update_summary_chrome()
        out_root = self.app_state.target_dir or self.app_state.last_scan.root_dir

        self._row_refs.clear()
        for w in self.preview_scroll.winfo_children():
            w.destroy()

        filtered = self.app_state.filtered_plans(self.search_var.get())
        if not filtered:
            ctk.CTkLabel(
                self.preview_scroll,
                text="当前筛选条件下没有匹配的文件。",
                font=ctk.CTkFont(size=13),
                text_color=theme.COLOR_TEXT_SECONDARY,
            ).grid(row=0, column=0, padx=16, pady=48)
            return

        dir_exists_cache: dict[Path, bool] = {}
        if self.app_state.preview_view_mode == "grouped":
            self._render_grouped_view(out_root, dir_exists_cache)
        else:
            self._render_list_view(filtered, out_root, dir_exists_cache)

    def _render_list_view(
        self,
        filtered: list[PlanItem],
        out_root: Path,
        dir_exists_cache: dict[Path, bool],
    ) -> None:
        visible = filtered[: self.app_state.preview_limit]
        for idx, plan in enumerate(visible):
            self._render_plan_row(self.preview_scroll, idx, plan, out_root, dir_exists_cache)

        remaining = len(filtered) - len(visible)
        if remaining > 0:
            ctk.CTkButton(
                self.preview_scroll,
                text=f"显示更多（还有 {remaining} 项未展开）",
                height=34,
                corner_radius=theme.RADIUS_BTN,
                fg_color=theme.COLOR_SURFACE_MUTED,
                hover_color=theme.COLOR_BORDER,
                text_color=theme.COLOR_TEXT,
                command=self._load_more,
            ).grid(row=len(visible), column=0, pady=12)

    def _render_grouped_view(
        self,
        out_root: Path,
        dir_exists_cache: dict[Path, bool],
    ) -> None:
        """按目标目录分组展示（借鉴 LlamaFS，一眼看清最终目录结构）。"""
        groups = self.app_state.grouped_plans(self.search_var.get(), out_root=out_root)
        grid_row = 0
        for group_name, items in groups:
            is_collapsed = group_name in self.app_state.collapsed_groups
            total_bytes = sum(p.size_bytes for p in items)
            has_pending = any(p.requires_new_dir and not p.user_approved for p in items)
            group_needs_new = any(plan_needs_new_dir(p, dir_exists_cache) for p in items)
            all_dup = all(p.action == "quarantine_duplicate" for p in items)
            all_selected = all(p.selected for p in items)

            if has_pending:
                hdr_bg = theme.CARD_NEW_DIR_BG
                hdr_border = theme.CARD_PENDING_BORDER
                hdr_text = theme.DEST_NEW_FG
                hdr_badge = ("待确认新建", theme.BADGE_WARN_BG, theme.BADGE_WARN_FG)
            elif group_needs_new:
                hdr_bg = theme.CARD_NEW_DIR_BG
                hdr_border = theme.CARD_NEW_DIR_BORDER
                hdr_text = theme.DEST_NEW_FG
                hdr_badge = ("将新建文件夹", theme.DEST_NEW_BG, theme.DEST_NEW_FG)
            elif all_dup:
                hdr_bg = theme.CARD_DUP_BG
                hdr_border = theme.CARD_DUP_BORDER
                hdr_text = theme.DEST_DUP_FG
                hdr_badge = ("重复文件区", theme.DEST_DUP_BG, theme.DEST_DUP_FG)
            else:
                hdr_bg = theme.CARD_EXISTING_BG
                hdr_border = theme.CARD_EXISTING_BORDER
                hdr_text = theme.DEST_EXISTING_FG
                hdr_badge = ("已有文件夹", theme.DEST_EXISTING_BG, theme.DEST_EXISTING_FG)

            group_header = ctk.CTkFrame(
                self.preview_scroll,
                fg_color=hdr_bg,
                corner_radius=theme.RADIUS_ROW,
                border_width=1,
                border_color=hdr_border,
            )
            group_header.grid(row=grid_row, column=0, sticky="ew", padx=2, pady=(8, 3))
            group_header.grid_columnconfigure(2, weight=1)

            g_var = ctk.BooleanVar(value=all_selected)

            def on_group_toggle(group_items: list[PlanItem] = items, gv: ctk.BooleanVar = g_var) -> None:
                checked = gv.get()
                for item in group_items:
                    item.selected = checked
                    if item.requires_new_dir:
                        item.user_approved = checked
                self.render_preview()

            ctk.CTkCheckBox(
                group_header,
                text="",
                width=22,
                variable=g_var,
                checkbox_width=17,
                checkbox_height=17,
                corner_radius=theme.RADIUS_CHECKBOX,
                command=on_group_toggle,
            ).grid(row=0, column=0, padx=(12, 4), pady=9)

            arrow = "▶" if is_collapsed else "▼"

            def on_fold(name: str = group_name) -> None:
                if name in self.app_state.collapsed_groups:
                    self.app_state.collapsed_groups.remove(name)
                else:
                    self.app_state.collapsed_groups.add(name)
                self.render_preview()

            ctk.CTkButton(
                group_header,
                text=arrow,
                width=28,
                height=24,
                corner_radius=theme.RADIUS_BADGE,
                fg_color="transparent",
                hover_color=theme.COLOR_BORDER,
                text_color=hdr_text,
                command=on_fold,
            ).grid(row=0, column=1, padx=(0, 4), pady=7)

            ctk.CTkLabel(
                group_header,
                text=f"📁  {group_name}",
                anchor="w",
                font=ctk.CTkFont(size=13, weight="bold"),
                text_color=hdr_text,
            ).grid(row=0, column=2, padx=4, pady=9, sticky="w")

            make_badge(group_header, hdr_badge[0], hdr_badge[1], hdr_badge[2]).grid(
                row=0, column=3, padx=(6, 6), pady=8, sticky="e"
            )

            selected_in_group = sum(1 for p in items if p.selected)
            ctk.CTkLabel(
                group_header,
                text=f"{selected_in_group}/{len(items)} 项  ·  {format_size(total_bytes)}",
                font=ctk.CTkFont(size=11),
                text_color=theme.COLOR_TEXT_SECONDARY,
            ).grid(row=0, column=4, padx=(4, 14), pady=9, sticky="e")

            grid_row += 1
            if not is_collapsed:
                for item in items:
                    self._render_plan_row(
                        self.preview_scroll,
                        grid_row,
                        item,
                        out_root,
                        dir_exists_cache,
                        indent=22,
                    )
                    grid_row += 1

    def _load_more(self) -> None:
        self.app_state.preview_limit += theme.PREVIEW_PAGE_SIZE
        self.render_preview()

    def _render_plan_row(
        self,
        parent: ctk.CTkBaseClass,
        row_idx: int,
        plan: PlanItem,
        out_root: Path,
        dir_exists_cache: dict[Path, bool],
        *,
        indent: int = 2,
    ) -> None:
        assert self.app_state.last_scan is not None
        will_create = plan_needs_new_dir(plan, dir_exists_cache)
        card_bg, card_border, dest_bg, dest_fg, dest_prefix = self._row_palette_for_plan(plan, will_create)

        row = ctk.CTkFrame(
            parent,
            fg_color=card_bg,
            corner_radius=theme.RADIUS_ROW,
            border_width=1,
            border_color=card_border,
        )
        row.grid(row=row_idx, column=0, sticky="ew", padx=(indent, 2), pady=4)
        row.grid_columnconfigure(1, weight=1)

        var = ctk.BooleanVar(value=plan.selected)

        def on_toggle(p: PlanItem = plan, v: ctk.BooleanVar = var) -> None:
            checked = v.get()
            p.selected = checked
            if p.requires_new_dir:
                p.user_approved = checked
            # B4: 局部更新当前卡片与顶部汇总，不重建整个滚动区，避免闪烁和跳回顶部
            ref = self._row_refs.get(id(p))
            if ref is not None:
                row_frame, badge_lbl, _, cached_will_create = ref
                b_text, b_bg, b_fg = self._badge_style_for_plan(p, cached_will_create)
                new_bg, new_border, _, _, _ = self._row_palette_for_plan(p, cached_will_create)
                badge_lbl.configure(text=f"  {b_text}  ", fg_color=b_bg, text_color=b_fg)
                row_frame.configure(fg_color=new_bg, border_color=new_border)
            self._update_summary_chrome()

        ctk.CTkCheckBox(
            row,
            text="",
            width=24,
            variable=var,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=theme.RADIUS_CHECKBOX,
            command=on_toggle,
        ).grid(row=0, column=0, rowspan=3, padx=(12, 6), pady=12)

        rel_src = str(plan.source_path.relative_to(self.app_state.last_scan.root_dir)).replace("\\", "/")
        rel_dest_dir = format_target_dir_label(plan, out_root)

        title_row = ctk.CTkFrame(row, fg_color="transparent")
        title_row.grid(row=0, column=1, padx=4, pady=(10, 3), sticky="w")
        ctk.CTkLabel(
            title_row,
            text=plan.source_path.name,
            anchor="w",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=theme.COLOR_TEXT,
        ).pack(side="left")
        ctk.CTkLabel(
            title_row,
            text=f"   {format_size(plan.size_bytes)}",
            anchor="w",
            font=ctk.CTkFont(size=11),
            text_color=theme.COLOR_TEXT_SECONDARY,
        ).pack(side="left")

        dest_row = ctk.CTkFrame(row, fg_color="transparent")
        dest_row.grid(row=1, column=1, padx=4, pady=(0, 4), sticky="w")
        make_destination_pill(
            dest_row,
            f"{dest_prefix}{rel_dest_dir}",
            dest_bg,
            dest_fg,
        ).pack(side="left")
        if plan.target_path.name != plan.source_path.name:
            ctk.CTkLabel(
                dest_row,
                text=f"  → 新文件名：{plan.target_path.name}",
                anchor="w",
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color=dest_fg,
            ).pack(side="left")

        meta_text = f"来源：{rel_src}"
        if plan.reason:
            meta_text = f"{meta_text}  ·  说明：{humanize_ui_text(plan.reason)}"
        ctk.CTkLabel(
            row,
            text=meta_text,
            anchor="w",
            font=ctk.CTkFont(size=11),
            text_color=theme.COLOR_TEXT_SECONDARY,
        ).grid(row=2, column=1, padx=4, pady=(0, 9), sticky="w")

        badge_text, bg, fg = self._badge_style_for_plan(plan, will_create)
        badge_lbl = make_badge(row, badge_text, bg, fg)
        badge_lbl.grid(row=0, column=2, rowspan=3, padx=14, pady=12, sticky="e")
        self._row_refs[id(plan)] = (row, badge_lbl, var, will_create)

    def set_executing(self, running: bool, total: int = 0) -> None:
        self.exec_btn.configure(
            state="disabled" if running else "normal",
            text="整理中..." if running else "开始安全整理",
        )
        self.generate_btn.configure(state="disabled" if running else "normal")
        self.export_plan_btn.configure(state="disabled" if running else "normal")
        if running:
            self.progress_bar.set(0)
            self.progress_label.configure(text=f"正在整理文件：0 / {total}")
            self.progress_frame.grid(row=5, column=0, sticky="ew", pady=(0, 8))
        else:
            self.progress_frame.grid_forget()

    def update_progress(self, current: int, total: int, message: str) -> None:
        ratio = current / total if total > 0 else 1.0
        self.progress_bar.set(min(1.0, max(0.0, ratio)))
        self.progress_label.configure(text=f"已整理 {current}/{total} · {message}")
