"""页面 3：历史批次与一键撤销视图。"""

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
    ) -> None:
        super().__init__(parent, fg_color="transparent")
        self._on_undo_batch = on_undo_batch
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self._build_ui()

    def _build_ui(self) -> None:
        build_page_header(
            self,
            "历史批次与一键撤销",
            "每一次整理都会记录完整路径日志，随时按逆序无损还原。",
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

    def render_batches(self, batches: list[dict]) -> None:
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

            title = (
                f"批次 {batch['batch_id']}   ·   "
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

            if not batch["is_undone"]:
                ctk.CTkButton(
                    card,
                    text="一键撤销",
                    width=88,
                    height=30,
                    corner_radius=theme.RADIUS_BADGE,
                    fg_color=theme.BADGE_ERROR_BG,
                    hover_color=theme.COLOR_BORDER,
                    text_color=theme.BADGE_ERROR_FG,
                    font=ctk.CTkFont(size=12, weight="bold"),
                    command=lambda bid=batch["batch_id"]: self._confirm_undo(bid),
                ).grid(row=0, column=2, rowspan=2, padx=14, pady=12)

    def _confirm_undo(self, batch_id: str) -> None:
        if messagebox.askyesno("确认撤销", f"确定将批次 {batch_id} 的所有文件还原回原位置吗？"):
            self._on_undo_batch(batch_id)
