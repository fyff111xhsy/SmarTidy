"""页面 3：历史批次与一键撤销视图（支持查看明细、打开目录、导出 CSV）。"""

from __future__ import annotations

from collections.abc import Callable
from tkinter import messagebox

import customtkinter as ctk

from ui import theme
from ui.components.widgets import build_page_header, make_badge


class HistoryView(ctk.CTkFrame):
    """历史批次卡片列表与一键撤销页。"""

    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        *,
        on_undo_batch: Callable[[str], None],
        on_view_details: Callable[[str], None],
        on_open_dir: Callable[[str], None],
        on_export_csv: Callable[[str], None],
    ) -> None:
        super().__init__(parent, fg_color="transparent")
        self._on_undo_batch = on_undo_batch
        self._on_view_details = on_view_details
        self._on_open_dir = on_open_dir
        self._on_export_csv = on_export_csv
        self._undo_buttons: list[ctk.CTkButton] = []
        self._is_undoing = False

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self._build_ui()

    def _build_ui(self) -> None:
        build_page_header(
            self,
            "历史批次与一键撤销",
            "每一次整理都会记录完整路径日志，支持查看明细、导出 CSV 或按逆序无损还原。",
        ).grid(row=0, column=0, sticky="ew", pady=(0, 14))

        self.history_scroll = ctk.CTkScrollableFrame(
            self,
            fg_color=theme.COLOR_SURFACE,
            corner_radius=theme.RADIUS_CARD,
            border_width=1,
            border_color=theme.COLOR_BORDER,
        )
        self.history_scroll.grid(row=1, column=0, sticky="nsew")
        self.history_scroll.grid_columnconfigure(0, weight=1)

    def set_undoing(self, running: bool) -> None:
        """后台撤销期间禁用所有撤销按钮，防止重复点击。"""
        self._is_undoing = running
        for btn in self._undo_buttons:
            if btn.winfo_exists():
                btn.configure(
                    state="disabled" if running else "normal",
                    text="撤销中..." if running else "一键撤销",
                )

    def render_batches(self, batches: list[dict]) -> None:
        self._undo_buttons.clear()
        for widget in self.history_scroll.winfo_children():
            widget.destroy()

        if not batches:
            ctk.CTkLabel(
                self.history_scroll,
                text="暂无整理记录。执行一次整理后会在此显示回滚卡片。",
                text_color=theme.COLOR_TEXT_SECONDARY,
                font=ctk.CTkFont(size=13),
            ).grid(row=0, column=0, padx=16, pady=48)
            return

        for idx, batch in enumerate(batches):
            card = ctk.CTkFrame(
                self.history_scroll,
                fg_color=theme.COLOR_BG,
                corner_radius=theme.RADIUS_BTN,
                border_width=1,
                border_color=theme.COLOR_BORDER,
            )
            card.grid(row=idx, column=0, sticky="ew", padx=12, pady=6)
            card.grid_columnconfigure(1, weight=1)

            if batch["is_undone"]:
                badge = make_badge(card, "已撤销", theme.BADGE_NEUTRAL_BG, theme.BADGE_NEUTRAL_FG)
            else:
                badge = make_badge(card, "可撤销", theme.BADGE_MATCH_BG, theme.BADGE_MATCH_FG)
            badge.grid(row=0, column=0, rowspan=2, padx=(14, 8), pady=12)

            bid = str(batch["batch_id"])
            title = (
                f"批次 {bid}   ·   "
                f"成功 {batch['success_count']}  跳过 {batch['skipped_count']}  失败 {batch['failed_count']}"
            )
            sub = f"{batch['root_dir']}   ({batch['created_at']})"
            ctk.CTkLabel(
                card,
                text=title,
                anchor="w",
                font=ctk.CTkFont(size=13, weight="bold"),
                text_color=theme.COLOR_TEXT,
            ).grid(row=0, column=1, padx=4, pady=(10, 2), sticky="w")
            ctk.CTkLabel(
                card,
                text=sub,
                anchor="w",
                font=ctk.CTkFont(size=11),
                text_color=theme.COLOR_TEXT_SECONDARY,
            ).grid(row=1, column=1, padx=4, pady=(0, 10), sticky="w")

            actions = ctk.CTkFrame(card, fg_color="transparent")
            actions.grid(row=0, column=2, rowspan=2, padx=12, pady=12, sticky="e")

            ctk.CTkButton(
                actions,
                text="查看明细",
                width=72,
                height=30,
                corner_radius=theme.RADIUS_BADGE,
                fg_color=theme.COLOR_SURFACE_MUTED,
                hover_color=theme.COLOR_BORDER,
                text_color=theme.COLOR_TEXT,
                font=ctk.CTkFont(size=11, weight="bold"),
                command=lambda b=bid: self._on_view_details(b),
            ).pack(side="left", padx=(0, 4))

            ctk.CTkButton(
                actions,
                text="打开目录",
                width=72,
                height=30,
                corner_radius=theme.RADIUS_BADGE,
                fg_color="transparent",
                hover_color=theme.COLOR_SURFACE_MUTED,
                text_color=theme.COLOR_TEXT_SECONDARY,
                border_width=1,
                border_color=theme.COLOR_BORDER,
                font=ctk.CTkFont(size=11),
                command=lambda d=str(batch["root_dir"]): self._on_open_dir(d),
            ).pack(side="left", padx=(0, 4))

            ctk.CTkButton(
                actions,
                text="导出 CSV",
                width=72,
                height=30,
                corner_radius=theme.RADIUS_BADGE,
                fg_color=theme.NAV_ACTIVE_BG,
                hover_color=theme.COLOR_BORDER,
                text_color=theme.NAV_ACTIVE_FG,
                font=ctk.CTkFont(size=11, weight="bold"),
                command=lambda b=bid: self._on_export_csv(b),
            ).pack(side="left", padx=(0, 4))

            if not batch["is_undone"]:
                undo_btn = ctk.CTkButton(
                    actions,
                    text="撤销中..." if self._is_undoing else "一键撤销",
                    width=82,
                    height=30,
                    corner_radius=theme.RADIUS_BADGE,
                    fg_color=theme.BADGE_ERROR_BG,
                    hover_color=theme.COLOR_BORDER,
                    text_color=theme.BADGE_ERROR_FG,
                    font=ctk.CTkFont(size=11, weight="bold"),
                    state="disabled" if self._is_undoing else "normal",
                    command=lambda b=bid: self._confirm_undo(b),
                )
                undo_btn.pack(side="left")
                self._undo_buttons.append(undo_btn)

    def _confirm_undo(self, batch_id: str) -> None:
        if messagebox.askyesno("确认撤销", f"确定将批次 {batch_id} 的所有文件还原回原位置吗？"):
            self._on_undo_batch(batch_id)

    def show_batch_details_modal(self, batch_id: str, operations: list[dict]) -> None:
        """弹出独立窗口展示某批次的完整操作明细。"""
        win = ctk.CTkToplevel(self)
        win.title(f"批次明细 · {batch_id}")
        win.geometry("820x480")
        win.minsize(640, 360)
        win.configure(fg_color=theme.COLOR_BG)
        win.grid_columnconfigure(0, weight=1)
        win.grid_rowconfigure(1, weight=1)
        win.lift()
        win.focus_force()

        header = ctk.CTkFrame(win, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=18, pady=(14, 8))
        ctk.CTkLabel(
            header,
            text=f"批次 {batch_id} 操作明细（共 {len(operations)} 条）",
            font=ctk.CTkFont(size=16, weight="bold"),
            text_color=theme.COLOR_TEXT,
        ).pack(side="left")

        scroll = ctk.CTkScrollableFrame(
            win,
            fg_color=theme.COLOR_SURFACE,
            corner_radius=theme.RADIUS_CARD,
            border_width=1,
            border_color=theme.COLOR_BORDER,
        )
        scroll.grid(row=1, column=0, sticky="nsew", padx=18, pady=(0, 16))
        scroll.grid_columnconfigure(1, weight=1)

        ordered = sorted(operations, key=lambda op: op.get("id", 0))
        if not ordered:
            ctk.CTkLabel(scroll, text="该批次无操作记录。", text_color=theme.COLOR_TEXT_SECONDARY).grid(
                row=0, column=0, padx=16, pady=24
            )
            return

        status_styles: dict[str, tuple[str, tuple[str, str], tuple[str, str]]] = {
            "success": ("成功", theme.BADGE_MATCH_BG, theme.BADGE_MATCH_FG),
            "undone": ("已撤销", theme.BADGE_NEUTRAL_BG, theme.BADGE_NEUTRAL_FG),
            "undo_conflict": ("撤销冲突", theme.BADGE_WARN_BG, theme.BADGE_WARN_FG),
            "skipped": ("跳过", theme.BADGE_WARN_BG, theme.BADGE_WARN_FG),
            "failed": ("失败", theme.BADGE_ERROR_BG, theme.BADGE_ERROR_FG),
        }

        for idx, op in enumerate(ordered):
            row = ctk.CTkFrame(
                scroll,
                fg_color=theme.COLOR_BG,
                corner_radius=theme.RADIUS_BTN,
                border_width=1,
                border_color=theme.COLOR_BORDER,
            )
            row.grid(row=idx, column=0, columnspan=2, sticky="ew", padx=6, pady=3)
            row.grid_columnconfigure(1, weight=1)

            st_text, st_bg, st_fg = status_styles.get(
                str(op.get("status", "")),
                (str(op.get("status", "未知")), theme.BADGE_NEUTRAL_BG, theme.BADGE_NEUTRAL_FG),
            )
            make_badge(row, st_text, st_bg, st_fg).grid(row=0, column=0, rowspan=2, padx=(10, 8), pady=8)

            ctk.CTkLabel(
                row,
                text=f"{op.get('source_path', '')}  →  {op.get('target_path', '')}",
                anchor="w",
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color=theme.COLOR_TEXT,
            ).grid(row=0, column=1, padx=4, pady=(6, 0), sticky="w")
            ctk.CTkLabel(
                row,
                text=f"动作：{op.get('action', '')}  ·  说明：{op.get('message', '')}",
                anchor="w",
                font=ctk.CTkFont(size=11),
                text_color=theme.COLOR_TEXT_SECONDARY,
            ).grid(row=1, column=1, padx=4, pady=(0, 6), sticky="w")
