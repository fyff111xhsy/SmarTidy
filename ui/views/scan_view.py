"""页面 1：扫描与目录体检视图（支持类型分布、重复文件组与大文件 Top 5）。"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from core.models import ScanResult
from ui import theme
from ui.components.widgets import (
    build_page_header,
    build_surface_card,
    format_size,
    make_badge,
    open_in_file_manager,
)


class ScanView(ctk.CTkFrame):
    """扫描与体检看板页。"""

    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        *,
        on_start_scan: Callable[[Path], None],
        on_goto_preview: Callable[[], None],
        initial_dir: str = "",
    ) -> None:
        super().__init__(parent, fg_color="transparent")
        self._on_start_scan = on_start_scan
        self._on_goto_preview = on_goto_preview
        self._last_result: ScanResult | None = None
        self._active_tab: str = "类型分布"

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)
        self._build_ui(initial_dir)

    def _build_ui(self, initial_dir: str) -> None:
        header = build_page_header(
            self,
            "扫描与体检",
            "先快速分析文件夹里的文件类型、重复文件和大文件，不会改动任何文件。",
        )
        header.grid(row=0, column=0, sticky="ew", pady=(0, 14))

        picker_card = build_surface_card(self)
        picker_card.grid(row=1, column=0, sticky="ew", pady=(0, 16))
        picker_card.grid_columnconfigure(0, weight=1)

        self.dir_entry = ctk.CTkEntry(
            picker_card,
            height=38,
            corner_radius=theme.RADIUS_INPUT,
            border_color=theme.COLOR_BORDER,
            placeholder_text="选择要整理的文件夹（例如：下载、桌面或任意资料夹）...",
        )
        self.dir_entry.grid(row=0, column=0, padx=(14, 8), pady=14, sticky="ew")
        if initial_dir:
            self.dir_entry.insert(0, initial_dir)

        ctk.CTkButton(
            picker_card,
            text="选择文件夹",
            width=96,
            height=38,
            corner_radius=theme.RADIUS_BTN,
            fg_color=theme.COLOR_SURFACE_MUTED,
            hover_color=theme.COLOR_BORDER,
            text_color=theme.COLOR_TEXT,
            command=self._choose_dir,
        ).grid(row=0, column=1, padx=(0, 6), pady=14)

        ctk.CTkButton(
            picker_card,
            text="打开文件夹",
            width=92,
            height=38,
            corner_radius=theme.RADIUS_BTN,
            fg_color="transparent",
            hover_color=theme.COLOR_SURFACE_MUTED,
            text_color=theme.COLOR_TEXT_SECONDARY,
            border_width=1,
            border_color=theme.COLOR_BORDER,
            command=self._open_current_dir,
        ).grid(row=0, column=2, padx=(0, 6), pady=14)

        self.scan_btn = ctk.CTkButton(
            picker_card,
            text="开始扫描",
            width=108,
            height=38,
            corner_radius=theme.RADIUS_BTN,
            fg_color=theme.COLOR_PRIMARY,
            hover_color=theme.COLOR_PRIMARY_HOVER,
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._trigger_scan,
        )
        self.scan_btn.grid(row=0, column=3, padx=(0, 14), pady=14)

        # 4 张 KPI 指标卡片
        kpi_row = ctk.CTkFrame(self, fg_color="transparent")
        kpi_row.grid(row=2, column=0, sticky="ew", pady=(0, 16))
        self.kpi_labels: dict[str, ctk.CTkLabel] = {}
        kpis = [
            ("files", "文件总数", "—"),
            ("size", "总占用空间", "—"),
            ("dup_groups", "重复文件组", "—"),
            ("reclaim", "重复可省空间", "—"),
        ]
        for col, (key, title, initial) in enumerate(kpis):
            kpi_row.grid_columnconfigure(col, weight=1)
            card = build_surface_card(kpi_row)
            padx = (0, 8) if col < 3 else (0, 0)
            card.grid(row=0, column=col, sticky="ew", padx=padx)
            ctk.CTkLabel(
                card,
                text=title,
                font=ctk.CTkFont(size=12),
                text_color=theme.COLOR_TEXT_SECONDARY,
            ).pack(anchor="w", padx=16, pady=(14, 2))
            val_label = ctk.CTkLabel(
                card,
                text=initial,
                font=ctk.CTkFont(size=22, weight="bold"),
                text_color=theme.COLOR_TEXT,
            )
            val_label.pack(anchor="w", padx=16, pady=(0, 14))
            self.kpi_labels[key] = val_label

        detail_card = build_surface_card(self)
        detail_card.grid(row=3, column=0, sticky="nsew")
        detail_card.grid_columnconfigure(0, weight=1)
        detail_card.grid_rowconfigure(1, weight=1)

        detail_head = ctk.CTkFrame(detail_card, fg_color="transparent")
        detail_head.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 6))

        self.tab_selector = ctk.CTkSegmentedButton(
            detail_head,
            values=["类型分布", "重复文件组", "大文件 Top 5"],
            command=self._on_tab_change,
            corner_radius=theme.RADIUS_BTN,
            font=ctk.CTkFont(size=12, weight="bold"),
            selected_color=theme.COLOR_PRIMARY,
            selected_hover_color=theme.COLOR_PRIMARY_HOVER,
        )
        self.tab_selector.set("类型分布")
        self.tab_selector.pack(side="left")

        ctk.CTkButton(
            detail_head,
            text="去生成整理方案 →",
            height=30,
            corner_radius=theme.RADIUS_BTN,
            fg_color=theme.NAV_ACTIVE_BG,
            hover_color=theme.COLOR_BORDER,
            text_color=theme.NAV_ACTIVE_FG,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._on_goto_preview,
        ).pack(side="right")

        self.scan_scroll = ctk.CTkScrollableFrame(detail_card, fg_color="transparent")
        self.scan_scroll.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))
        self.scan_scroll.grid_columnconfigure(1, weight=1)
        self.show_empty("还没有扫描文件夹。点击上方「选择文件夹」选择一个文件夹开始分析。")

    def _choose_dir(self) -> None:
        chosen = filedialog.askdirectory(title="选择要整理的文件夹")
        if chosen:
            self.dir_entry.delete(0, "end")
            self.dir_entry.insert(0, chosen)

    def _open_current_dir(self) -> None:
        raw_path = self.dir_entry.get().strip()
        if not raw_path:
            messagebox.showwarning("提示", "请先选择一个文件夹。")
            return
        if not open_in_file_manager(Path(raw_path)):
            messagebox.showerror("无法打开", f"文件夹不存在或无法打开：{raw_path}")

    def _trigger_scan(self) -> None:
        raw_path = self.dir_entry.get().strip()
        if not raw_path:
            messagebox.showwarning("提示", "请先选择一个文件夹。")
            return
        self._on_start_scan(Path(raw_path))

    def _on_tab_change(self, value: str) -> None:
        self._active_tab = value
        if self._last_result is not None:
            self._render_active_tab(self._last_result)

    def set_scanning(self, target: Path) -> None:
        self.scan_btn.configure(state="disabled", text="扫描中...")
        self.show_empty(f"正在扫描：{target} ...")

    def show_empty(self, message: str) -> None:
        for w in self.scan_scroll.winfo_children():
            w.destroy()
        ctk.CTkLabel(
            self.scan_scroll,
            text=message,
            font=ctk.CTkFont(size=13),
            text_color=theme.COLOR_TEXT_SECONDARY,
        ).grid(row=0, column=0, columnspan=3, padx=12, pady=36)

    def show_scan_result(self, result: ScanResult) -> None:
        self._last_result = result
        self.scan_btn.configure(state="normal", text="开始扫描")
        self.kpi_labels["files"].configure(text=str(result.total_files))
        self.kpi_labels["size"].configure(text=format_size(result.total_size_bytes))
        self.kpi_labels["dup_groups"].configure(text=str(len(result.duplicate_groups)))
        self.kpi_labels["reclaim"].configure(text=format_size(result.reclaimable_bytes))
        self._render_active_tab(result)

    def _render_active_tab(self, result: ScanResult) -> None:
        for w in self.scan_scroll.winfo_children():
            w.destroy()

        if self._active_tab == "重复文件组":
            self._render_duplicates_tab(result)
        elif self._active_tab == "大文件 Top 5":
            self._render_large_files_tab(result)
        else:
            self._render_extensions_tab(result)

        if result.errors:
            next_row = len(self.scan_scroll.winfo_children()) + 1
            make_badge(
                self.scan_scroll,
                f"跳过 {len(result.errors)} 个无法读取的文件",
                theme.BADGE_ERROR_BG,
                theme.BADGE_ERROR_FG,
            ).grid(row=next_row, column=0, columnspan=3, padx=8, pady=(12, 4), sticky="w")

    def _render_extensions_tab(self, result: ScanResult) -> None:
        if not result.extension_counts:
            self.show_empty("这个文件夹是空的，或没有发现可整理的文件。")
            return

        max_count = max(result.extension_counts.values())
        for row_idx, (ext, count) in enumerate(result.extension_counts.items()):
            ctk.CTkLabel(
                self.scan_scroll,
                text=ext,
                width=96,
                anchor="w",
                font=ctk.CTkFont(size=12, weight="bold"),
                text_color=theme.COLOR_TEXT,
            ).grid(row=row_idx, column=0, padx=(8, 10), pady=6, sticky="w")

            bar = ctk.CTkProgressBar(
                self.scan_scroll,
                height=10,
                corner_radius=5,
                progress_color=theme.COLOR_PRIMARY,
                fg_color=theme.COLOR_SURFACE_MUTED,
            )
            bar.set(count / max_count)
            bar.grid(row=row_idx, column=1, padx=4, pady=6, sticky="ew")

            ctk.CTkLabel(
                self.scan_scroll,
                text=f"{count} 个",
                width=64,
                anchor="e",
                font=ctk.CTkFont(size=12),
                text_color=theme.COLOR_TEXT_SECONDARY,
            ).grid(row=row_idx, column=2, padx=(10, 8), pady=6, sticky="e")

    def _render_duplicates_tab(self, result: ScanResult) -> None:
        if not result.duplicate_groups:
            self.show_empty("未发现内容完全相同的重复文件。")
            return

        for idx, (group_id, items) in enumerate(result.duplicate_groups.items()):
            card = ctk.CTkFrame(
                self.scan_scroll,
                fg_color=theme.COLOR_BG,
                corner_radius=theme.RADIUS_ROW,
                border_width=1,
                border_color=theme.COLOR_BORDER,
            )
            card.grid(row=idx, column=0, columnspan=3, sticky="ew", padx=4, pady=5)
            card.grid_columnconfigure(1, weight=1)

            group_size = items[0].size_bytes if items else 0
            header = ctk.CTkFrame(card, fg_color="transparent")
            header.grid(row=0, column=0, columnspan=3, sticky="ew", padx=12, pady=(8, 4))
            make_badge(header, f"重复组 #{group_id}", theme.BADGE_DUP_BG, theme.BADGE_DUP_FG).pack(side="left")
            ctk.CTkLabel(
                header,
                text=f"共 {len(items)} 份  ·  单份 {format_size(group_size)}",
                font=ctk.CTkFont(size=12),
                text_color=theme.COLOR_TEXT_SECONDARY,
            ).pack(side="left", padx=(8, 0))

            for item_idx, item in enumerate(items, start=1):
                try:
                    rel_path = item.path.relative_to(result.root_dir)
                except ValueError:
                    rel_path = item.path
                if item.is_duplicate_extra:
                    tag_bg, tag_fg, tag_text = theme.BADGE_WARN_BG, theme.BADGE_WARN_FG, "重复待整理"
                else:
                    tag_bg, tag_fg, tag_text = theme.BADGE_MATCH_BG, theme.BADGE_MATCH_FG, "保留原件"

                make_badge(card, tag_text, tag_bg, tag_fg).grid(
                    row=item_idx, column=0, padx=(12, 6), pady=3, sticky="w"
                )
                ctk.CTkLabel(
                    card,
                    text=str(rel_path),
                    anchor="w",
                    font=ctk.CTkFont(size=12),
                    text_color=theme.COLOR_TEXT,
                ).grid(row=item_idx, column=1, padx=4, pady=3, sticky="w")
                ctk.CTkLabel(
                    card,
                    text=format_size(item.size_bytes),
                    anchor="e",
                    font=ctk.CTkFont(size=11),
                    text_color=theme.COLOR_TEXT_SECONDARY,
                ).grid(row=item_idx, column=2, padx=(4, 12), pady=3, sticky="e")

            ctk.CTkFrame(card, height=6, fg_color="transparent").grid(
                row=len(items) + 1, column=0
            )

    def _render_large_files_tab(self, result: ScanResult) -> None:
        if not result.files:
            self.show_empty("这个文件夹是空的，或没有发现可整理的文件。")
            return

        top_files = sorted(result.files, key=lambda f: f.size_bytes, reverse=True)[:5]
        max_size = max(top_files[0].size_bytes, 1)
        for row_idx, item in enumerate(top_files):
            try:
                rel_path = item.path.relative_to(result.root_dir)
            except ValueError:
                rel_path = item.path

            row = ctk.CTkFrame(
                self.scan_scroll,
                fg_color=theme.COLOR_BG,
                corner_radius=theme.RADIUS_ROW,
                border_width=1,
                border_color=theme.COLOR_BORDER,
            )
            row.grid(row=row_idx, column=0, columnspan=3, sticky="ew", padx=4, pady=4)
            row.grid_columnconfigure(1, weight=1)

            make_badge(row, f"#{row_idx + 1}", theme.BADGE_AI_BG, theme.BADGE_AI_FG).grid(
                row=0, column=0, rowspan=2, padx=(12, 8), pady=8
            )
            ctk.CTkLabel(
                row,
                text=str(rel_path),
                anchor="w",
                font=ctk.CTkFont(size=12, weight="bold"),
                text_color=theme.COLOR_TEXT,
            ).grid(row=0, column=1, padx=4, pady=(8, 2), sticky="w")
            bar = ctk.CTkProgressBar(
                row,
                height=8,
                corner_radius=4,
                progress_color=theme.COLOR_PRIMARY,
                fg_color=theme.COLOR_SURFACE_MUTED,
            )
            bar.set(item.size_bytes / max_size)
            bar.grid(row=1, column=1, padx=4, pady=(0, 8), sticky="ew")
            ctk.CTkLabel(
                row,
                text=format_size(item.size_bytes),
                width=80,
                anchor="e",
                font=ctk.CTkFont(size=12, weight="bold"),
                text_color=theme.COLOR_TEXT,
            ).grid(row=0, column=2, rowspan=2, padx=(8, 12), pady=8, sticky="e")

    def show_scan_error(self, message: str) -> None:
        self.scan_btn.configure(state="normal", text="开始扫描")
        self.show_empty(f"扫描失败：{message}")
        messagebox.showerror("扫描失败", message)
