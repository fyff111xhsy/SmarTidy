"""SmarTidy 桌面主窗口（导航壳层与后台线程调度中心）。

文件作用：
- 组装左侧导航栏与 4 个独立页面视图（`ScanView`、`PreviewView`、`HistoryView`、`SettingsView`）。
- 统一管理 `AppState` 会话状态、亮/暗主题切换与后台工作线程调度。
- 所有耗时操作（扫描、方案生成/图书馆扫描/AI 增强、执行整理、一键撤销）均在后台线程运行，
  通过 `self.after(0, ...)` 回到主线程刷新界面，并在回调入口校验 `self.winfo_exists()`。
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from core.ai_planner import enhance_plan_with_ai
from core.config import AppConfig, ConnectionTestResult, test_ai_connection
from core.db import HistoryDB
from core.executor import execute_plan, undo_batch
from core.library import build_library_ai_catalog, generate_library_plan, scan_library
from core.models import ExecutionReport, LibraryProfile, PlanItem, ScanResult
from core.reporter import (
    export_batch_csv,
    export_csv_report,
    export_markdown_report,
    export_preview_plan_csv,
    export_preview_plan_markdown,
)
from core.rules import generate_rule_plan, validate_target_directory
from core.scanner import scan_directory
from core.settings import RULE_PROFILES, UserSettings
from ui import theme
from ui.components.widgets import ORGANIZE_MODE_LABELS, make_badge, open_in_file_manager
from ui.state import AppState, batch_reassign_category_to_existing_dir, humanize_ui_text
from ui.views.history_view import HistoryView
from ui.views.preview_view import PreviewView
from ui.views.scan_view import ScanView
from ui.views.settings_view import SettingsView


class MainWindow(ctk.CTk):
    """SmarTidy 主应用窗口（精简壳层）。

    注意：严禁在本类使用 `self.state` 属性名，以免遮蔽 `tkinter.Tk.state()` 方法。
    """

    def __init__(self, config: AppConfig, db: HistoryDB) -> None:
        super().__init__()
        self.config = config
        self.db = db
        self.app_state = AppState(user_settings=UserSettings.load(config.settings_path))

        self.title("SmarTidy · 智能文件整理助手")
        self.geometry("1120x740")
        self.minsize(920, 600)
        ctk.set_appearance_mode(self.app_state.user_settings.appearance_mode)
        ctk.set_default_color_theme("blue")
        self.configure(fg_color=theme.COLOR_BG)

        self._build_layout()
        self._show_page("scan")

    def _build_layout(self) -> None:
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        sidebar = ctk.CTkFrame(
            self,
            width=210,
            corner_radius=theme.RADIUS_CARD,
            fg_color=theme.COLOR_SIDEBAR,
            border_width=1,
            border_color=theme.COLOR_BORDER,
        )
        sidebar.grid(row=0, column=0, sticky="nsew", padx=(14, 0), pady=14)
        sidebar.grid_propagate(False)
        sidebar.grid_rowconfigure(8, weight=1)

        brand_box = ctk.CTkFrame(sidebar, fg_color="transparent")
        brand_box.grid(row=0, column=0, padx=18, pady=(24, 18), sticky="ew")
        ctk.CTkLabel(
            brand_box,
            text="SmarTidy",
            font=ctk.CTkFont(size=22, weight="bold"),
            text_color=theme.COLOR_TEXT,
        ).pack(anchor="w")
        ctk.CTkLabel(
            brand_box,
            text="安全预览 · 随时一键撤销",
            font=ctk.CTkFont(size=11),
            text_color=theme.COLOR_TEXT_SECONDARY,
        ).pack(anchor="w", pady=(2, 0))

        self.nav_buttons: dict[str, ctk.CTkButton] = {}
        nav_items = [
            ("scan", "①  扫描与体检"),
            ("preview", "②  预览与整理"),
            ("history", "③  历史与撤销"),
            ("settings", "④  规则与设置"),
        ]
        for idx, (key, text) in enumerate(nav_items, start=2):
            btn = ctk.CTkButton(
                sidebar,
                text=text,
                anchor="w",
                height=40,
                corner_radius=theme.RADIUS_BTN,
                font=ctk.CTkFont(size=13, weight="bold"),
                fg_color="transparent",
                hover_color=theme.NAV_HOVER_BG,
                text_color=theme.NAV_IDLE_FG,
                command=lambda k=key: self._show_page(k),
            )
            btn.grid(row=idx, column=0, padx=12, pady=3, sticky="ew")
            self.nav_buttons[key] = btn

        footer = ctk.CTkFrame(sidebar, fg_color="transparent")
        footer.grid(row=9, column=0, padx=14, pady=16, sticky="ew")

        if self.config.mock_mode:
            self.mode_badge = make_badge(footer, "纯离线模式", theme.BADGE_NEUTRAL_BG, theme.BADGE_NEUTRAL_FG)
        else:
            self.mode_badge = make_badge(
                footer, f"在线 AI · {self.config.ai_model}", theme.BADGE_AI_BG, theme.BADGE_AI_FG
            )
        self.mode_badge.pack(anchor="w", pady=(0, 10))

        self.theme_switch = ctk.CTkSwitch(
            footer,
            text="深色模式",
            font=ctk.CTkFont(size=12),
            text_color=theme.COLOR_TEXT_SECONDARY,
            progress_color=theme.COLOR_PRIMARY,
            command=self._toggle_appearance,
        )
        if self.app_state.user_settings.appearance_mode == "Dark":
            self.theme_switch.select()
        self.theme_switch.pack(anchor="w")

        self.content = ctk.CTkFrame(self, corner_radius=0, fg_color="transparent")
        self.content.grid(row=0, column=1, sticky="nsew", padx=(20, 24), pady=20)
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(0, weight=1)

        settings = self.app_state.user_settings
        self.scan_view = ScanView(
            self.content,
            on_start_scan=self._start_scan,
            on_goto_preview=self._goto_preview_with_auto_plan,
            initial_dir=settings.last_source_dir,
        )
        self.preview_view = PreviewView(
            self.content,
            self.app_state,
            on_generate_plan=self._generate_plan,
            on_execute_plan=self._execute_current_plan,
            on_bind_library_mapping=self._handle_bind_library_mapping,
            on_export_preview_plan=self._export_current_preview_plan,
            initial_target_dir=settings.last_target_dir,
        )
        self.history_view = HistoryView(
            self.content,
            on_undo_batch=self._handle_undo,
            on_view_details=self._handle_view_batch_details,
            on_open_dir=self._handle_open_history_dir,
            on_export_csv=self._handle_export_batch_csv,
            on_delete_batch=self._handle_delete_batch,
            on_clear_undone=self._handle_clear_undone_batches,
        )
        self.settings_view = SettingsView(
            self.content,
            self.app_state,
            self.config,
            on_settings_changed=self._sync_after_settings_saved,
            on_env_config_saved=self._refresh_sidebar_mode_badge,
            on_test_ai_connection=self._handle_test_ai_connection,
            on_clear_ai_cache=self._handle_clear_ai_cache,
            get_ai_cache_count=self.db.count_ai_cache,
        )
        self.pages = {
            "scan": self.scan_view,
            "preview": self.preview_view,
            "history": self.history_view,
            "settings": self.settings_view,
        }

    def _toggle_appearance(self) -> None:
        mode = "Dark" if self.theme_switch.get() else "Light"
        self.app_state.user_settings.appearance_mode = mode  # type: ignore[assignment]
        ctk.set_appearance_mode(mode)
        self.app_state.user_settings.save(self.config.settings_path)
        self.settings_view.sync_appearance_var(mode)

    def _refresh_sidebar_mode_badge(self) -> None:
        if not self.winfo_exists():
            return
        if self.config.mock_mode:
            self.mode_badge.configure(
                text="  纯离线模式  ",
                fg_color=theme.BADGE_NEUTRAL_BG,
                text_color=theme.BADGE_NEUTRAL_FG,
            )
        else:
            self.mode_badge.configure(
                text=f"  在线 AI · {self.config.ai_model}  ",
                fg_color=theme.BADGE_AI_BG,
                text_color=theme.BADGE_AI_FG,
            )

    def _handle_test_ai_connection(
        self,
        probe_config: AppConfig,
        on_done: Callable[[ConnectionTestResult], None],
    ) -> None:
        def worker() -> None:
            result = test_ai_connection(probe_config)
            self.after(0, lambda r=result: on_done(r) if self.winfo_exists() else None)

        threading.Thread(target=worker, daemon=True).start()

    def _handle_clear_ai_cache(self) -> int:
        return self.db.clear_ai_cache()

    def _export_current_preview_plan(self) -> None:
        if self.app_state.last_scan is None or not self.app_state.current_plans:
            messagebox.showwarning("提示", "请先生成预览方案后再导出。")
            return
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        chosen = filedialog.asksaveasfilename(
            title="保存预览方案",
            defaultextension=".md",
            initialfile=f"smartidy_preview_{ts}.md",
            filetypes=[
                ("Markdown 方案报告", "*.md"),
                ("Excel 表格 (CSV)", "*.csv"),
            ],
        )
        if not chosen:
            return
        out_path = Path(chosen)
        source_root = self.app_state.last_scan.root_dir
        target_root = self.app_state.target_dir or source_root
        try:
            if out_path.suffix.lower() == ".csv":
                export_preview_plan_csv(
                    self.app_state.current_plans,
                    out_path,
                    source_root=source_root,
                    target_root=target_root,
                )
            else:
                export_preview_plan_markdown(
                    self.app_state.current_plans,
                    out_path,
                    source_root=source_root,
                    target_root=target_root,
                    notice=self.app_state.last_notice,
                )
            messagebox.showinfo("导出成功", f"预览方案已保存至：\n{out_path}")
        except OSError as exc:
            messagebox.showerror("导出失败", str(exc))

    def _sync_after_settings_saved(self) -> None:
        settings = self.app_state.user_settings
        ctk.set_appearance_mode(settings.appearance_mode)
        if settings.appearance_mode == "Dark":
            self.theme_switch.select()
        else:
            self.theme_switch.deselect()
        self.preview_view.set_mode_value(settings.default_organize_mode)
        self.preview_view.set_cleanup_source_dirs(settings.cleanup_empty_source_dirs)
        self.preview_view.set_default_preview_view(settings.default_preview_view)
        self.preview_view.set_default_library_mode(settings.default_library_mode)
        self.preview_view.set_ai_scope(settings.ai_scope)
        self._refresh_sidebar_mode_badge()

    def _show_page(self, key: str) -> None:
        self.app_state.active_page = key
        for name, btn in self.nav_buttons.items():
            if name == key:
                btn.configure(fg_color=theme.NAV_ACTIVE_BG, text_color=theme.NAV_ACTIVE_FG)
            else:
                btn.configure(fg_color="transparent", text_color=theme.NAV_IDLE_FG)

        for frame in self.pages.values():
            frame.grid_forget()
        self.pages[key].grid(row=0, column=0, sticky="nsew")

        if key == "history":
            self.history_view.render_batches(self.db.list_batches())
        elif key == "settings":
            self.settings_view.refresh_library_mappings_ui()
            self.settings_view.refresh_env_tab_ui()

    def _goto_preview_with_auto_plan(self) -> None:
        """从扫描页跳转到预览页；若已扫描且暂无方案，自动触发一次预览生成。"""
        self._show_page("preview")
        if self.app_state.last_scan is not None and not self.app_state.current_plans:
            self.preview_view.trigger_generate()

    # ---------- 后台扫描调度 ----------
    def _start_scan(self, target: Path) -> None:
        self.scan_view.set_scanning(target)
        settings = self.app_state.user_settings
        include_subdirs = settings.include_subdirs
        detect_duplicates = settings.detect_duplicates
        include_dotfiles = settings.include_dotfiles
        excluded_dirs = settings.effective_excluded_dirs()
        dup_keep_policy = settings.duplicate_keep_policy

        def worker() -> None:
            try:
                result = scan_directory(
                    target,
                    include_subdirs=include_subdirs,
                    detect_duplicates=detect_duplicates,
                    include_dotfiles=include_dotfiles,
                    excluded_dirs=excluded_dirs,
                    duplicate_keep_policy=dup_keep_policy,
                )
                self.after(0, lambda r=result: self._on_scan_done(r))
            except Exception as exc:  # noqa: BLE001
                err_msg = str(exc)
                self.after(0, lambda m=err_msg: self._on_scan_error(m))

        threading.Thread(target=worker, daemon=True).start()

    def _on_scan_done(self, result: ScanResult) -> None:
        if not self.winfo_exists():
            return
        self.app_state.selected_dir = result.root_dir
        self.app_state.last_scan = result
        self.app_state.current_plans = []
        self.app_state.library_profile = None
        # U4: 记住最近扫描目录
        self.app_state.user_settings.last_source_dir = str(result.root_dir)
        self.app_state.user_settings.save(self.config.settings_path)
        self.scan_view.show_scan_result(result)

    def _on_scan_error(self, message: str) -> None:
        if not self.winfo_exists():
            return
        self.scan_view.show_scan_error(message)

    # ---------- 后台方案生成调度（B1: 避免扫描图书馆/AI 请求阻塞主线程）----------
    def _on_generate_stage(self, message: str) -> None:
        if not self.winfo_exists():
            return
        self.preview_view.set_generating_stage(humanize_ui_text(message))

    def _generate_plan(
        self,
        raw_target: str,
        mode: str,
        library_mode: bool,
        ai_scope: str,
        user_instruction: str,
    ) -> None:
        scan_result = self.app_state.last_scan
        if not scan_result:
            messagebox.showwarning("提示", "请先在「扫描与体检」页完成文件夹扫描。")
            return

        target_path = Path(raw_target) if raw_target else None
        try:
            resolved_target = validate_target_directory(scan_result.root_dir, target_path)
        except ValueError as exc:
            messagebox.showerror("目标文件夹无效", str(exc))
            return

        if library_mode and not raw_target:
            messagebox.showwarning("提示", "开启「按已有分类归档」时，请先选择已分类好的目标文件夹。")
            return

        clean_scope = ai_scope if ai_scope in ("off", "smart", "full") else "smart"
        clean_instruction = user_instruction.replace("\r", " ").replace("\n", " ").strip()[:200]

        # U4: 记住最近目标目录与整理偏好
        self.app_state.user_settings.last_target_dir = raw_target
        self.app_state.user_settings.ai_custom_instruction = clean_instruction
        self.app_state.user_settings.save(self.config.settings_path)

        active_categories = self.app_state.user_settings.get_active_categories()
        profile_label = str(RULE_PROFILES[self.app_state.user_settings.active_profile]["label"])
        detect_lib_dup = self.app_state.user_settings.detect_duplicates
        confidence_threshold = self.app_state.user_settings.ai_confidence_threshold
        enable_cache = self.app_state.user_settings.ai_enable_cache
        saved_lib_mappings = (
            self.app_state.user_settings.get_library_mapping(resolved_target)
            if library_mode
            else None
        )

        self.preview_view.set_generating(True)

        def on_stage(stage_msg: str) -> None:
            self.after(0, lambda m=stage_msg: self._on_generate_stage(m))

        def worker() -> None:
            try:
                lib_profile: LibraryProfile | None = None
                if library_mode:
                    lib_profile = scan_library(resolved_target)
                    plans = generate_library_plan(
                        scan_result,
                        lib_profile,
                        categories=active_categories,
                        detect_library_duplicates=detect_lib_dup,
                        category_mappings=saved_lib_mappings,
                    )
                    if lib_profile.categories:
                        cat_names = [c.name for c in lib_profile.categories]
                        cat_preview = "、".join(cat_names[:5])
                        if len(cat_names) > 5:
                            cat_preview = f"{cat_preview} 等"
                        notice = (
                            f"按已有分类归档（{profile_label}）· "
                            f"已识别 {len(cat_names)} 个现有文件夹（{cat_preview}）"
                        )
                    else:
                        notice = "按已有分类归档 · 目标文件夹内暂无现有分类"
                else:
                    plans = generate_rule_plan(
                        scan_result,
                        mode=mode,  # type: ignore[arg-type]
                        categories=active_categories,
                        target_root=resolved_target,
                    )
                    mode_label = ORGANIZE_MODE_LABELS.get(mode, mode)
                    notice = f"已按「{profile_label}」· {mode_label} 生成整理方案"

                if clean_scope in ("smart", "full"):
                    if lib_profile is not None:
                        allowed_dirs, library_catalog = build_library_ai_catalog(lib_profile)
                    else:
                        allowed_dirs = None
                        library_catalog = None
                    ai_res = enhance_plan_with_ai(
                        plans,
                        self.config,
                        root_dir=resolved_target,
                        allowed_dirs=allowed_dirs,
                        library_catalog=library_catalog,
                        ai_scope=clean_scope,  # type: ignore[arg-type]
                        user_instruction=clean_instruction,
                        profile_label=profile_label,
                        source_root=scan_result.root_dir,
                        confidence_threshold=confidence_threshold,
                        db=self.db,
                        enable_cache=enable_cache,
                        on_stage=on_stage,
                    )
                    plans = ai_res.plans
                    notice = f"{notice} · {humanize_ui_text(ai_res.notice)}"

                self.after(
                    0,
                    lambda t=resolved_target, lp=lib_profile, ps=plans, n=notice: self._on_generate_plan_done(
                        t, lp, ps, n
                    ),
                )
            except Exception as exc:  # noqa: BLE001
                err_msg = str(exc)
                self.after(0, lambda m=err_msg: self._on_generate_plan_error(m))

        threading.Thread(target=worker, daemon=True).start()

    def _on_generate_plan_done(
        self,
        resolved_target: Path,
        lib_profile: LibraryProfile | None,
        plans: list[PlanItem],
        notice: str,
    ) -> None:
        if not self.winfo_exists():
            return
        self.preview_view.set_generating(False)
        self.app_state.target_dir = resolved_target
        self.app_state.library_profile = lib_profile
        self.app_state.current_plans = plans
        self.app_state.collapsed_groups.clear()
        self.app_state.preview_filter = "all"
        self.app_state.preview_limit = theme.PREVIEW_PAGE_SIZE
        self.preview_view.set_filter("all")
        self.preview_view.render_preview(notice)

    def _handle_bind_library_mapping(self, pending_category: str, target_dir_name: str) -> None:
        lib_profile = self.app_state.library_profile
        if lib_profile is None:
            return
        self.app_state.user_settings.set_library_mapping(
            lib_profile.root_dir,
            pending_category,
            target_dir_name,
        )
        self.app_state.user_settings.save(self.config.settings_path)
        count = batch_reassign_category_to_existing_dir(
            self.app_state.current_plans,
            lib_profile.root_dir,
            pending_category,
            target_dir_name,
        )
        self.preview_view.render_preview(
            f"已将「{pending_category}」共 {count} 个文件对应到「{target_dir_name}」，下次将自动归入"
        )

    def _on_generate_plan_error(self, message: str) -> None:
        if not self.winfo_exists():
            return
        self.preview_view.set_generating(False)
        self.preview_view.show_empty(f"生成方案失败：{message}")
        messagebox.showerror("生成方案失败", message)

    # ---------- 后台执行调度 ----------
    def _execute_current_plan(self) -> None:
        if not self.app_state.selected_dir or not self.app_state.current_plans:
            messagebox.showwarning("提示", "请先生成预览方案。")
            return
        selected_count = sum(1 for p in self.app_state.current_plans if p.selected)
        if selected_count == 0:
            messagebox.showinfo(
                "提示",
                "当前没有勾选要整理的文件（如需新建缺失文件夹，请先点击上方「允许新建缺失文件夹」）。",
            )
            return
        if not messagebox.askyesno(
            "确认开始整理",
            f"即将安全移动 {selected_count} 个文件（整理后可随时一键恢复），是否继续？",
        ):
            return

        self.preview_view.set_executing(True, total=selected_count)
        root_dir = self.app_state.selected_dir
        plans_snapshot = list(self.app_state.current_plans)
        export_fmt = self.app_state.user_settings.auto_export_format
        cleanup_sources = self.preview_view.should_cleanup_source_dirs()
        conflict_policy = self.app_state.user_settings.conflict_policy

        def on_progress(current: int, total: int, message: str) -> None:
            self.after(
                0,
                lambda c=current, t=total, m=message: self._on_execute_progress(c, t, m),
            )

        def worker() -> None:
            report = execute_plan(
                root_dir,
                plans_snapshot,
                db=self.db,
                on_progress=on_progress,
                cleanup_empty_source_dirs=cleanup_sources,
                conflict_policy=conflict_policy,
            )
            exported: list[str] = []
            if export_fmt in ("markdown", "both"):
                md_path = self.config.data_dir / f"report_{report.batch_id}.md"
                export_markdown_report(report, md_path)
                exported.append(str(md_path))
            if export_fmt in ("csv", "both"):
                csv_path = self.config.data_dir / f"report_{report.batch_id}.csv"
                export_csv_report(report, csv_path)
                exported.append(str(csv_path))
            summary_path = "；".join(exported) if exported else "（已在设置中关闭自动导出）"
            self.after(0, lambda r=report, s=summary_path: self._on_execute_done(r, s))

        threading.Thread(target=worker, daemon=True).start()

    def _on_execute_progress(self, current: int, total: int, message: str) -> None:
        if not self.winfo_exists():
            return
        self.preview_view.update_progress(current, total, message)

    def _on_execute_done(self, report: ExecutionReport, report_summary: str) -> None:
        if not self.winfo_exists():
            return
        self.preview_view.set_executing(False)
        self.app_state.last_report = report
        self.app_state.current_plans = []
        self.preview_view.show_empty("本次整理已完成！可前往「历史与撤销」查看详情或随时一键恢复。")
        messagebox.showinfo(
            "整理完成",
            f"本次整理已完成！\n"
            f"成功整理：{report.success_count} 个  |  跳过：{report.skipped_count} 个  |  失败：{report.failed_count} 个\n"
            f"详细报告已保存至：{report_summary}",
        )
        self._show_page("history")

    # ---------- 历史与撤销调度（B1: 撤销迁入后台线程）----------
    def _handle_undo(self, batch_id: str) -> None:
        self.history_view.set_undoing(True)

        def worker() -> None:
            try:
                res = undo_batch(batch_id, self.db)
                self.after(0, lambda r=res: self._on_undo_done(r))
            except Exception as exc:  # noqa: BLE001
                err_msg = str(exc)
                self.after(0, lambda m=err_msg: self._on_undo_error(m))

        threading.Thread(target=worker, daemon=True).start()

    def _on_undo_done(self, res: dict[str, int]) -> None:
        if not self.winfo_exists():
            return
        self.history_view.set_undoing(False)
        messagebox.showinfo(
            "撤销完成",
            f"已恢复原位：{res['restored']} 个\n"
            f"原位置已有同名文件跳过：{res['conflicts']} 个\n"
            f"文件已不存在：{res['missing']} 个",
        )
        self.history_view.render_batches(self.db.list_batches())

    def _on_undo_error(self, message: str) -> None:
        if not self.winfo_exists():
            return
        self.history_view.set_undoing(False)
        messagebox.showerror("撤销失败", message)

    def _handle_view_batch_details(self, batch_id: str) -> None:
        operations = self.db.get_batch_operations(batch_id)
        self.history_view.show_batch_details_modal(batch_id, operations)

    def _handle_open_history_dir(self, raw_dir: str) -> None:
        if not open_in_file_manager(Path(raw_dir)):
            messagebox.showerror("无法打开", f"文件夹不存在或无法打开：{raw_dir}")

    def _handle_export_batch_csv(self, batch_id: str) -> None:
        operations = self.db.get_batch_operations(batch_id)
        out_path = self.config.data_dir / f"report_{batch_id}.csv"
        try:
            export_batch_csv(batch_id, operations, out_path)
            messagebox.showinfo("导出成功", f"整理记录表格已导出至：\n{out_path}")
        except OSError as exc:
            messagebox.showerror("导出失败", str(exc))

    def _remove_batch_reports(self, batch_id: str) -> None:
        """仅清理 data/ 目录下对应批次的 report 文件，绝不触碰用户业务文件。"""
        for ext in ("md", "csv"):
            report_file = self.config.data_dir / f"report_{batch_id}.{ext}"
            try:
                if report_file.exists() and report_file.is_file():
                    report_file.unlink()
            except OSError:
                pass

    def _handle_delete_batch(self, batch_id: str) -> None:
        deleted = self.db.delete_batch(batch_id)
        if deleted:
            self._remove_batch_reports(batch_id)
            messagebox.showinfo(
                "已删除",
                f"该条历史记录（{batch_id}）及对应报告已删除（你的文件未受任何影响）。",
            )
        self.history_view.render_batches(self.db.list_batches())

    def _handle_clear_undone_batches(self) -> None:
        removed_ids = self.db.delete_undone_batches()
        for bid in removed_ids:
            self._remove_batch_reports(bid)
        if removed_ids:
            messagebox.showinfo("已清空", f"已清理 {len(removed_ids)} 条已撤销的历史记录。")
        else:
            messagebox.showinfo("提示", "当前没有已撤销的历史记录。")
        self.history_view.render_batches(self.db.list_batches())
