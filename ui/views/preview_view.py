"""页面 2：预览方案与安全执行视图（支持列表/目录分组切换、局部无闪烁勾选与理由展示）。"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from core.models import PlanItem
from ui import theme
from ui.components.widgets import (
    ORGANIZE_LABEL_TO_MODE,
    ORGANIZE_MODE_LABELS,
    build_page_header,
    build_surface_card,
    format_size,
    make_badge,
    open_in_file_manager,
)
from ui.state import AppState, reassign_plan_to_existing_dir


class PreviewView(ctk.CTkFrame):
    """预览卡片列表、目录分组视图、筛选搜索、审批与执行页。"""

    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        state: AppState,
        *,
        on_generate_plan: Callable[[str, str, bool, bool], None],
        on_execute_plan: Callable[[], None],
        initial_target_dir: str = "",
    ) -> None:
        super().__init__(parent, fg_color="transparent")
        self.app_state = state
        self._on_generate_plan = on_generate_plan
        self._on_execute_plan = on_execute_plan
        # 保存已渲染单行的控件引用，用于单条勾选时的局部无闪烁更新（B4）
        self._row_refs: dict[int, tuple[ctk.CTkFrame, ctk.CTkLabel, ctk.BooleanVar]] = {}

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(6, weight=1)
        self._build_ui(initial_target_dir)

    def _build_ui(self, initial_target_dir: str) -> None:
        build_page_header(self, "预览方案与安全执行").grid(row=0, column=0, sticky="ew", pady=(0, 12))

        cfg_card = build_surface_card(self)
        cfg_card.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        cfg_card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            cfg_card,
            text="存放位置",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=theme.COLOR_TEXT_SECONDARY,
        ).grid(row=0, column=0, padx=(14, 8), pady=(12, 6), sticky="w")
        self.target_dir_entry = ctk.CTkEntry(
            cfg_card,
            height=34,
            corner_radius=theme.RADIUS_BTN,
            border_color=theme.COLOR_BORDER,
            placeholder_text="留空则原地整理；也可指定外部目录或现有“图书馆”目录...",
        )
        self.target_dir_entry.grid(row=0, column=1, padx=4, pady=(12, 6), sticky="ew")
        if initial_target_dir:
            self.target_dir_entry.insert(0, initial_target_dir)

        ctk.CTkButton(
            cfg_card,
            text="选择目标",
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
            text="打开目标",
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
            "按类型（一级）",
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

        self.library_mode_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            opt_row,
            text="图书馆模式（不改动已有文件）",
            variable=self.library_mode_var,
            font=ctk.CTkFont(size=12),
            checkbox_width=18,
            checkbox_height=18,
            command=self._on_library_mode_toggled,
        ).pack(side="left", padx=(0, 14))

        self.use_ai_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            opt_row,
            text="AI 优化（自动降级）",
            variable=self.use_ai_var,
            font=ctk.CTkFont(size=12),
            checkbox_width=18,
            checkbox_height=18,
        ).pack(side="left", padx=(0, 14))

        action_row = ctk.CTkFrame(cfg_card, fg_color="transparent")
        action_row.grid(row=2, column=0, columnspan=5, sticky="ew", padx=14, pady=(2, 12))

        self.cleanup_source_var = ctk.BooleanVar(
            value=self.app_state.user_settings.cleanup_empty_source_dirs
        )
        ctk.CTkCheckBox(
            action_row,
            text="移动后清理变空的源子目录（仅清理本次移走过文件的子目录）",
            variable=self.cleanup_source_var,
            font=ctk.CTkFont(size=12),
            checkbox_width=18,
            checkbox_height=18,
        ).pack(side="left")

        self.exec_btn = ctk.CTkButton(
            action_row,
            text="安全执行整理",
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

        self.notice_bar = ctk.CTkLabel(
            self,
            text="提示：生成方案后可按状态筛选、切换目录分组视图，并逐条勾选控制是否执行。",
            anchor="w",
            fg_color=theme.COLOR_SURFACE_MUTED,
            text_color=theme.COLOR_TEXT_SECONDARY,
            corner_radius=theme.RADIUS_BTN,
            font=ctk.CTkFont(size=12),
            height=32,
            padx=12,
        )
        self.notice_bar.grid(row=2, column=0, sticky="ew", pady=(0, 8))

        # 图书馆模式“请示新建目录”审批栏
        self.approval_bar = ctk.CTkFrame(
            self,
            fg_color=theme.BADGE_WARN_BG,
            corner_radius=theme.RADIUS_BTN,
            border_width=1,
            border_color=theme.BADGE_WARN_FG,
        )
        self.approval_label = ctk.CTkLabel(
            self.approval_bar,
            text="",
            anchor="w",
            text_color=theme.BADGE_WARN_FG,
            font=ctk.CTkFont(size=12, weight="bold"),
        )
        self.approval_label.pack(side="left", padx=12, pady=8)
        ctk.CTkButton(
            self.approval_bar,
            text="跳过待请示项",
            width=102,
            height=28,
            corner_radius=theme.RADIUS_BADGE,
            fg_color="transparent",
            hover_color=theme.COLOR_BORDER,
            text_color=theme.BADGE_WARN_FG,
            border_width=1,
            border_color=theme.BADGE_WARN_FG,
            command=lambda: self._set_new_dir_approval(False),
        ).pack(side="right", padx=(4, 12), pady=6)
        ctk.CTkButton(
            self.approval_bar,
            text="批准新建缺失目录",
            width=128,
            height=28,
            corner_radius=theme.RADIUS_BADGE,
            fg_color=theme.BADGE_WARN_FG,
            hover_color="#92400E",
            text_color="#FFFFFF",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda: self._set_new_dir_approval(True),
        ).pack(side="right", padx=4, pady=6)

        # 搜索 + 状态筛选 + 视图模式切换工具栏
        filter_bar = ctk.CTkFrame(self, fg_color="transparent")
        filter_bar.grid(row=4, column=0, sticky="ew", pady=(0, 8))
        filter_bar.grid_columnconfigure(4, weight=1)

        self.filter_buttons: dict[str, ctk.CTkButton] = {}
        filters = [
            ("all", "全部"),
            ("move", "常规"),
            ("approval", "需请示"),
            ("dup", "重复"),
        ]
        for col, (fkey, label) in enumerate(filters):
            btn = ctk.CTkButton(
                filter_bar,
                text=label,
                width=72,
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
            corner_radius=theme.RADIUS_BADGE,
            border_color=theme.COLOR_BORDER,
            placeholder_text="搜索文件名、分类或原因...",
        )
        search_entry.grid(row=0, column=4, padx=(6, 6), sticky="ew")
        search_entry.bind("<KeyRelease>", lambda _e: self._reset_limit_and_render())

        self.view_mode_switch = ctk.CTkSegmentedButton(
            filter_bar,
            values=["列表", "目录分组"],
            command=self._on_view_mode_change,
            height=30,
            font=ctk.CTkFont(size=12),
            selected_color=theme.COLOR_PRIMARY,
            selected_hover_color=theme.COLOR_PRIMARY_HOVER,
        )
        self.view_mode_switch.set("列表")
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
        list_shell.grid_rowconfigure(0, weight=1)

        # 执行实时进度条区域（仅在执行过程中显示）
        self.progress_frame = build_surface_card(self)
        self.progress_frame.grid_columnconfigure(0, weight=1)
        self.progress_label = ctk.CTkLabel(
            self.progress_frame,
            text="准备执行...",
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
        self.preview_scroll.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)
        self.preview_scroll.grid_columnconfigure(0, weight=1)
        self.show_empty("尚未生成整理方案。请先完成扫描，再点击「生成预览方案」。")

    def set_mode_value(self, mode_key: str) -> None:
        """供设置页保存后同步归档方式下拉框的中文显示。"""
        label = ORGANIZE_MODE_LABELS.get(mode_key, "按类型（一级）")
        self.mode_var.set(label)

    def set_cleanup_source_dirs(self, enabled: bool) -> None:
        """供设置页保存后同步清理源空目录勾选框。"""
        self.cleanup_source_var.set(enabled)

    def should_cleanup_source_dirs(self) -> bool:
        return bool(self.cleanup_source_var.get())

    def _get_mode_key(self) -> str:
        return ORGANIZE_LABEL_TO_MODE.get(self.mode_var.get(), "type")

    def _on_library_mode_toggled(self) -> None:
        is_lib = bool(self.library_mode_var.get())
        self.mode_menu.configure(state="disabled" if is_lib else "normal")
        if is_lib:
            self.notice_bar.configure(text="已开启图书馆模式：将按现有目录结构归档，归档方式下拉框已暂停。")
        else:
            self.notice_bar.configure(text="已切换回常规模式：可按类型、年月或混合方式归档。")

    def _on_view_mode_change(self, value: str) -> None:
        self.app_state.preview_view_mode = "grouped" if value == "目录分组" else "list"
        self.render_preview()

    def _choose_target_dir(self) -> None:
        chosen = filedialog.askdirectory(title="选择整理后存放位置（或现有图书馆目录）")
        if chosen:
            self.target_dir_entry.delete(0, "end")
            self.target_dir_entry.insert(0, chosen)

    def _open_target_dir(self) -> None:
        raw = self.target_dir_entry.get().strip()
        target = Path(raw) if raw else (self.app_state.target_dir or self.app_state.selected_dir)
        if target is None:
            messagebox.showwarning("提示", "请先选择目标存放目录或先完成扫描。")
            return
        if not open_in_file_manager(target):
            messagebox.showerror("无法打开", f"目录不存在或无法打开：{target}")

    def trigger_generate(self) -> None:
        self._on_generate_plan(
            self.target_dir_entry.get().strip(),
            self._get_mode_key(),
            bool(self.library_mode_var.get()),
            bool(self.use_ai_var.get()),
        )

    def set_generating(self, running: bool) -> None:
        self.generate_btn.configure(
            state="disabled" if running else "normal",
            text="生成中..." if running else "生成预览方案",
        )
        self.exec_btn.configure(state="disabled" if running else "normal")
        if running:
            self.notice_bar.configure(text="正在后台分析目录并生成整理方案，请稍候...")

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
        notice = "已批准新建缺失目录，执行时将自动创建。" if approved else "已设为跳过所有需新建目录的文件。"
        self.render_preview(notice)

    def _badge_style_for_plan(self, plan: PlanItem) -> tuple[str, tuple[str, str], tuple[str, str]]:
        if plan.requires_new_dir and not plan.user_approved:
            return "需请示新建", theme.BADGE_WARN_BG, theme.BADGE_WARN_FG
        if plan.requires_new_dir and plan.user_approved:
            return "已批准新建", theme.BADGE_AI_BG, theme.BADGE_AI_FG
        if plan.action == "quarantine_duplicate":
            return "重复隔离", theme.BADGE_DUP_BG, theme.BADGE_DUP_FG
        if plan.source == "ai":
            return "AI 建议", theme.BADGE_AI_BG, theme.BADGE_AI_FG
        if plan.source == "manual":
            return f"改派 · {plan.category}", theme.BADGE_AI_BG, theme.BADGE_AI_FG
        return plan.category, theme.BADGE_MATCH_BG, theme.BADGE_MATCH_FG

    def _update_summary_chrome(self) -> None:
        """局部刷新顶部审批栏、提示计数与筛选按钮角标（不重建卡片列表）。"""
        pending_new_dirs = self.app_state.pending_new_dir_names()
        if pending_new_dirs:
            self.approval_label.configure(
                text=f"待请示：图书馆缺少目录「{'、'.join(pending_new_dirs)}」（默认跳过）"
            )
            self.approval_bar.grid(row=3, column=0, sticky="ew", pady=(0, 8))
        else:
            self.approval_bar.grid_forget()

        selected_count = sum(1 for p in self.app_state.current_plans if p.selected)
        self.notice_bar.configure(
            text=f"{self.app_state.last_notice}  ·  共 {len(self.app_state.current_plans)} 项，已勾选 {selected_count} 项"
        )

        counts = self.app_state.filter_counts()
        labels = {"all": "全部", "move": "常规", "approval": "需请示", "dup": "重复"}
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

        if self.app_state.preview_view_mode == "grouped":
            self._render_grouped_view(out_root)
        else:
            self._render_list_view(filtered, out_root)

    def _render_list_view(self, filtered: list[PlanItem], out_root: Path) -> None:
        visible = filtered[: self.app_state.preview_limit]
        for idx, plan in enumerate(visible):
            self._render_plan_row(self.preview_scroll, idx, plan, out_root)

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

    def _render_grouped_view(self, out_root: Path) -> None:
        """按目标目录分组展示（借鉴 LlamaFS，一眼看清最终目录结构）。"""
        groups = self.app_state.grouped_plans(self.search_var.get(), out_root=out_root)
        grid_row = 0
        for group_name, items in groups:
            is_collapsed = group_name in self.app_state.collapsed_groups
            total_bytes = sum(p.size_bytes for p in items)
            has_pending = any(p.requires_new_dir and not p.user_approved for p in items)
            all_selected = all(p.selected for p in items)

            group_header = ctk.CTkFrame(
                self.preview_scroll,
                fg_color=theme.BADGE_WARN_BG if has_pending else theme.COLOR_SURFACE_MUTED,
                corner_radius=theme.RADIUS_BTN,
                border_width=1,
                border_color=theme.BADGE_WARN_FG if has_pending else theme.COLOR_BORDER,
            )
            group_header.grid(row=grid_row, column=0, sticky="ew", padx=2, pady=(8, 2))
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
                command=on_group_toggle,
            ).grid(row=0, column=0, padx=(10, 4), pady=8)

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
                text_color=theme.COLOR_TEXT_SECONDARY,
                command=on_fold,
            ).grid(row=0, column=1, padx=(0, 4), pady=6)

            ctk.CTkLabel(
                group_header,
                text=f"📁  {group_name}",
                anchor="w",
                font=ctk.CTkFont(size=13, weight="bold"),
                text_color=theme.BADGE_WARN_FG if has_pending else theme.COLOR_TEXT,
            ).grid(row=0, column=2, padx=4, pady=8, sticky="w")

            selected_in_group = sum(1 for p in items if p.selected)
            ctk.CTkLabel(
                group_header,
                text=f"{selected_in_group}/{len(items)} 项  ·  {format_size(total_bytes)}",
                font=ctk.CTkFont(size=11),
                text_color=theme.COLOR_TEXT_SECONDARY,
            ).grid(row=0, column=3, padx=12, pady=8, sticky="e")

            grid_row += 1
            if not is_collapsed:
                for item in items:
                    self._render_plan_row(self.preview_scroll, grid_row, item, out_root, indent=20)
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
        *,
        indent: int = 2,
    ) -> None:
        assert self.app_state.last_scan is not None
        row = ctk.CTkFrame(
            parent,
            fg_color=theme.COLOR_BG,
            corner_radius=theme.RADIUS_BTN,
            border_width=1,
            border_color=(
                theme.BADGE_WARN_FG if (plan.requires_new_dir and not plan.user_approved) else theme.COLOR_BORDER
            ),
        )
        row.grid(row=row_idx, column=0, sticky="ew", padx=(indent, 2), pady=3)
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
                row_frame, badge_lbl, _ = ref
                b_text, b_bg, b_fg = self._badge_style_for_plan(p)
                badge_lbl.configure(text=f" {b_text} ", fg_color=b_bg, text_color=b_fg)
                row_frame.configure(
                    border_color=(
                        theme.BADGE_WARN_FG if (p.requires_new_dir and not p.user_approved) else theme.COLOR_BORDER
                    )
                )
            self._update_summary_chrome()

        ctk.CTkCheckBox(
            row,
            text="",
            width=24,
            variable=var,
            checkbox_width=18,
            checkbox_height=18,
            command=on_toggle,
        ).grid(row=0, column=0, rowspan=3, padx=(10, 4), pady=10)

        rel_src = plan.source_path.relative_to(self.app_state.last_scan.root_dir)
        try:
            rel_dst = plan.target_path.relative_to(out_root)
        except ValueError:
            rel_dst = plan.target_path

        ctk.CTkLabel(
            row,
            text=f"{plan.source_path.name}   ({format_size(plan.size_bytes)})",
            anchor="w",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=theme.COLOR_TEXT,
        ).grid(row=0, column=1, padx=4, pady=(8, 0), sticky="w")

        ctk.CTkLabel(
            row,
            text=f"{rel_src}  →  {rel_dst}",
            anchor="w",
            font=ctk.CTkFont(size=11),
            text_color=theme.COLOR_TEXT_SECONDARY,
        ).grid(row=1, column=1, padx=4, pady=(1, 0), sticky="w")

        # U1: 展示分类理由（提升 Agent 可解释性）
        if plan.reason:
            ctk.CTkLabel(
                row,
                text=f"依据：{plan.reason}",
                anchor="w",
                font=ctk.CTkFont(size=11),
                text_color=theme.COLOR_TEXT_MUTED,
            ).grid(row=2, column=1, padx=4, pady=(0, 7), sticky="w")
        else:
            ctk.CTkFrame(row, height=6, fg_color="transparent").grid(row=2, column=1)

        badge_text, bg, fg = self._badge_style_for_plan(plan)
        right_box = ctk.CTkFrame(row, fg_color="transparent")
        right_box.grid(row=0, column=2, rowspan=3, padx=12, pady=10, sticky="e")

        library_dirs = self.app_state.allowed_library_dir_names()
        if self.app_state.library_profile is not None and plan.requires_new_dir and library_dirs:
            placeholder = "改派到现有目录..."
            reassign_var = ctk.StringVar(value=placeholder)
            lib_root = self.app_state.library_profile.root_dir

            def on_reassign(
                choice: str,
                p: PlanItem = plan,
                root: Path = lib_root,
            ) -> None:
                if choice == placeholder:
                    return
                reassign_plan_to_existing_dir(p, root, choice)
                self.render_preview(f"已将「{p.source_path.name}」改派到现有目录「{choice}」")

            ctk.CTkOptionMenu(
                right_box,
                variable=reassign_var,
                values=[placeholder, *library_dirs],
                width=142,
                height=26,
                corner_radius=theme.RADIUS_BADGE,
                font=ctk.CTkFont(size=11),
                command=on_reassign,
            ).pack(side="left", padx=(0, 8))

        badge_lbl = make_badge(right_box, badge_text, bg, fg)
        badge_lbl.pack(side="left")
        self._row_refs[id(plan)] = (row, badge_lbl, var)

    def set_executing(self, running: bool, total: int = 0) -> None:
        self.exec_btn.configure(
            state="disabled" if running else "normal",
            text="执行中..." if running else "安全执行整理",
        )
        self.generate_btn.configure(state="disabled" if running else "normal")
        if running:
            self.progress_bar.set(0)
            self.progress_label.configure(text=f"正在执行整理：0 / {total}")
            self.progress_frame.grid(row=5, column=0, sticky="ew", pady=(0, 8))
        else:
            self.progress_frame.grid_forget()

    def update_progress(self, current: int, total: int, message: str) -> None:
        ratio = current / total if total > 0 else 1.0
        self.progress_bar.set(min(1.0, max(0.0, ratio)))
        self.progress_label.configure(text=f"已处理 {current}/{total} · {message}")
