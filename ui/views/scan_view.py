"""页面 1：扫描与目录体检视图。"""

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
)


class ScanView(ctk.CTkFrame):
    """扫描与体检看板页。"""

    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        *,
        on_start_scan: Callable[[Path], None],
        on_goto_preview: Callable[[], None],
    ) -> None:
        super().__init__(parent, fg_color="transparent")
        self._on_start_scan = on_start_scan
        self._on_goto_preview = on_goto_preview

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)
        self._build_ui()

    def _build_ui(self) -> None:
        header = build_page_header(
            self,
            "扫描与目录体检",
            "先只读分析文件夹组成与重复文件，不会修改任何数据。",
        )
        header.grid(row=0, column=0, sticky="ew", pady=(0, 14))

        picker_card = build_surface_card(self)
        picker_card.grid(row=1, column=0, sticky="ew", pady=(0, 16))
        picker_card.grid_columnconfigure(0, weight=1)

        self.dir_entry = ctk.CTkEntry(
            picker_card,
            height=38,
            corner_radius=theme.RADIUS_BTN,
            border_color=theme.COLOR_BORDER,
            placeholder_text="选择需要整理的文件夹（建议先用 demo_workspace 体验）...",
        )
        self.dir_entry.grid(row=0, column=0, padx=(14, 8), pady=14, sticky="ew")

        ctk.CTkButton(
            picker_card,
            text="浏览目录",
            width=96,
            height=38,
            corner_radius=theme.RADIUS_BTN,
            fg_color=theme.COLOR_SURFACE_MUTED,
            hover_color=theme.COLOR_BORDER,
            text_color=theme.COLOR_TEXT,
            command=self._choose_dir,
        ).grid(row=0, column=1, padx=(0, 8), pady=14)

        self.scan_btn = ctk.CTkButton(
            picker_card,
            text="开始扫描",
            width=112,
            height=38,
            corner_radius=theme.RADIUS_BTN,
            fg_color=theme.COLOR_PRIMARY,
            hover_color=theme.COLOR_PRIMARY_HOVER,
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._trigger_scan,
        )
        self.scan_btn.grid(row=0, column=2, padx=(0, 14), pady=14)

        # 4 张 KPI 指标卡片
        kpi_row = ctk.CTkFrame(self, fg_color="transparent")
        kpi_row.grid(row=2, column=0, sticky="ew", pady=(0, 16))
        self.kpi_labels: dict[str, ctk.CTkLabel] = {}
        kpis = [
            ("files", "文件总数", "—"),
            ("size", "总占用空间", "—"),
            ("dup_groups", "重复文件组", "—"),
            ("reclaim", "可隔离冗余", "—"),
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
        ctk.CTkLabel(
            detail_head,
            text="类型分布与诊断",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=theme.COLOR_TEXT,
        ).pack(side="left")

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
        self.show_empty("尚未扫描目录。点击上方「浏览目录」选择一个测试文件夹开始分析。")

    def _choose_dir(self) -> None:
        chosen = filedialog.askdirectory(title="选择待整理目录")
        if chosen:
            self.dir_entry.delete(0, "end")
            self.dir_entry.insert(0, chosen)

    def _trigger_scan(self) -> None:
        raw_path = self.dir_entry.get().strip()
        if not raw_path:
            messagebox.showwarning("提示", "请先选择一个文件夹。")
            return
        self._on_start_scan(Path(raw_path))

    def set_scanning(self, target: Path) -> None:
        self.scan_btn.configure(state="disabled", text="扫描中...")
        self.show_empty(f"正在后台扫描：{target} ...")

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
        self.scan_btn.configure(state="normal", text="开始扫描")
        self.kpi_labels["files"].configure(text=str(result.total_files))
        self.kpi_labels["size"].configure(text=format_size(result.total_size_bytes))
        self.kpi_labels["dup_groups"].configure(text=str(len(result.duplicate_groups)))
        self.kpi_labels["reclaim"].configure(text=format_size(result.reclaimable_bytes))

        for w in self.scan_scroll.winfo_children():
            w.destroy()

        if not result.extension_counts:
            self.show_empty("该目录为空或未发现可整理的文件。")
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

        if result.errors:
            err_row = len(result.extension_counts)
            make_badge(
                self.scan_scroll,
                f"跳过 {len(result.errors)} 个无法读取的文件",
                theme.BADGE_ERROR_BG,
                theme.BADGE_ERROR_FG,
            ).grid(row=err_row, column=0, columnspan=3, padx=8, pady=(12, 4), sticky="w")

    def show_scan_error(self, message: str) -> None:
        self.scan_btn.configure(state="normal", text="开始扫描")
        self.show_empty(f"扫描失败：{message}")
        messagebox.showerror("扫描失败", message)
