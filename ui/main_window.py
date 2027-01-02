"""SmarTidy 桌面主窗口（PySide6 分栏导航壳层与 `QThreadPool` 异步任务调度中心）。"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent, QGuiApplication, QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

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
from ui.components.widgets import (
    ORGANIZE_MODE_LABELS,
    BadgeLabel,
    ThemeToggleSwitch,
    mono_font,
    open_in_file_manager,
    set_button_role,
)
from ui.components.workers import TaskRunner, WorkerSignals
from ui.state import AppState, batch_reassign_category_to_existing_dir, humanize_ui_text
from ui.views.history_view import HistoryView
from ui.views.preview_view import PreviewView
from ui.views.scan_view import ScanView
from ui.views.settings_view import SettingsView


class MainWindow(QMainWindow):
    """SmarTidy 主应用窗口（Codex 极简分栏工作台）。"""

    def __init__(self, config: AppConfig, db: HistoryDB) -> None:
        super().__init__()
        self.config = config
        self.db = db
        self.app_state = AppState(user_settings=UserSettings.load(config.settings_path))
        self._task_runner = TaskRunner(self)
        self._palette: theme.ThemePalette = theme.LIGHT_PALETTE
        self._page_keys = ("scan", "preview", "history", "settings")

        self.setWindowTitle("SmarTidy · 智能文件整理助手")
        self.resize(1160, 760)
        self.setMinimumSize(960, 620)

        self._build_layout()
        self.apply_appearance(self.app_state.user_settings.appearance_mode)
        self._show_page("scan")

        # 监听系统深浅色切换（仅当用户设置为 System 时实时跟随）
        app = QGuiApplication.instance()
        if app is not None:
            app.styleHints().colorSchemeChanged.connect(self._on_system_color_scheme_changed)

    def _build_layout(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)

        shell = QHBoxLayout(central)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        # ---- 左侧导航栏（Codex 扁平细分隔线分栏） ----
        sidebar = QFrame(central)
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(224)
        sb_layout = QVBoxLayout(sidebar)
        sb_layout.setContentsMargins(14, 20, 14, 16)
        sb_layout.setSpacing(6)

        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(4, 0, 4, 4)
        brand_row.setSpacing(10)

        brand_mark = QFrame()
        brand_mark.setObjectName("BrandMark")
        brand_mark.setFixedSize(28, 28)
        mark_layout = QVBoxLayout(brand_mark)
        mark_layout.setContentsMargins(0, 0, 0, 0)
        mark_glyph = QLabel("S")
        mark_glyph.setObjectName("BrandGlyph")
        mark_glyph.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark_glyph.setFont(mono_font(10.5, bold=True))
        mark_layout.addWidget(mark_glyph)
        brand_row.addWidget(brand_mark)

        brand_text = QVBoxLayout()
        brand_text.setSpacing(0)
        title_lbl = QLabel("SmarTidy")
        title_lbl.setObjectName("BrandTitle")
        brand_text.addWidget(title_lbl)
        sub_lbl = QLabel("安全预览 · 一键撤销")
        sub_lbl.setObjectName("BrandSubtitle")
        brand_text.addWidget(sub_lbl)
        brand_row.addLayout(brand_text, 1)
        sb_layout.addLayout(brand_row)

        divider = QFrame()
        divider.setObjectName("SidebarDivider")
        sb_layout.addSpacing(8)
        sb_layout.addWidget(divider)
        sb_layout.addSpacing(6)

        self.nav_buttons: dict[str, QPushButton] = {}
        nav_items = (
            ("scan", "01   扫描与体检"),
            ("preview", "02   预览与整理"),
            ("history", "03   历史与撤销"),
            ("settings", "04   规则与设置"),
        )
        for key, text in nav_items:
            btn = set_button_role(QPushButton(text), "nav", active=(key == "scan"))
            btn.clicked.connect(lambda _c=False, k=key: self._show_page(k))
            sb_layout.addWidget(btn)
            self.nav_buttons[key] = btn

        sb_layout.addStretch(1)

        footer_div = QFrame()
        footer_div.setObjectName("SidebarDivider")
        sb_layout.addWidget(footer_div)
        sb_layout.addSpacing(8)

        self.mode_badge = BadgeLabel("● 纯离线模式", "neutral")
        sb_layout.addWidget(self.mode_badge, 0, Qt.AlignmentFlag.AlignLeft)
        self._refresh_sidebar_mode_badge()

        sb_layout.addSpacing(6)
        self.theme_switch = ThemeToggleSwitch("深色模式")
        self.theme_switch.toggled.connect(self._on_theme_switch_toggled)
        sb_layout.addWidget(self.theme_switch)

        shell.addWidget(sidebar)

        # ---- 右侧主内容工作区 ----
        content_wrap = QWidget(central)
        content_layout = QVBoxLayout(content_wrap)
        content_layout.setContentsMargins(24, 22, 24, 20)
        content_layout.setSpacing(0)

        self.stack = QStackedWidget(content_wrap)
        settings = self.app_state.user_settings
        self.scan_view = ScanView(
            on_start_scan=self._start_scan,
            on_goto_preview=self._goto_preview_with_auto_plan,
            initial_dir=settings.last_source_dir,
        )
        self.preview_view = PreviewView(
            self.app_state,
            on_generate_plan=self._generate_plan,
            on_execute_plan=self._execute_current_plan,
            on_bind_library_mapping=self._handle_bind_library_mapping,
            on_export_preview_plan=self._export_current_preview_plan,
            initial_target_dir=settings.last_target_dir,
        )
        self.history_view = HistoryView(
            on_undo_batch=self._handle_undo,
            on_view_details=self._handle_view_batch_details,
            on_open_dir=self._handle_open_history_dir,
            on_export_csv=self._handle_export_batch_csv,
            on_delete_batch=self._handle_delete_batch,
            on_clear_undone=self._handle_clear_undone_batches,
        )
        self.settings_view = SettingsView(
            self.app_state,
            self.config,
            on_settings_changed=self._sync_after_settings_saved,
            on_env_config_saved=self._refresh_sidebar_mode_badge,
            on_test_ai_connection=self._handle_test_ai_connection,
            on_clear_ai_cache=self._handle_clear_ai_cache,
            get_ai_cache_count=self.db.count_ai_cache,
        )

        self.pages: dict[str, QWidget] = {
            "scan": self.scan_view,
            "preview": self.preview_view,
            "history": self.history_view,
            "settings": self.settings_view,
        }
        for key in self._page_keys:
            self.stack.addWidget(self.pages[key])

        content_layout.addWidget(self.stack, 1)
        shell.addWidget(content_wrap, 1)

    # ---------- 生命周期与主题 ----------
    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        theme.apply_windows_titlebar_theme(int(self.winId()), self._palette.mode == "Dark")

    def closeEvent(self, event: QCloseEvent) -> None:
        self._task_runner.shutdown()
        app = QGuiApplication.instance()
        if app is not None:
            with contextlib.suppress(RuntimeError, TypeError):
                app.styleHints().colorSchemeChanged.disconnect(self._on_system_color_scheme_changed)
        super().closeEvent(event)

    def apply_appearance(self, setting_mode: str) -> None:
        resolved = theme.resolve_theme_mode(setting_mode)
        palette = theme.get_palette(resolved)
        self._palette = palette

        qapp = QApplication.instance()
        if isinstance(qapp, QApplication):
            qapp.setStyleSheet(theme.build_stylesheet(palette))

        self.theme_switch.setChecked(resolved == "Dark")
        self.theme_switch.apply_theme(palette)

        self.scan_view.apply_theme(palette)
        self.preview_view.apply_theme(palette)
        self.history_view.apply_theme(palette)
        self.settings_view.apply_theme(palette)
        theme.apply_windows_titlebar_theme(int(self.winId()), resolved == "Dark")

    def _on_system_color_scheme_changed(self, _scheme) -> None:
        if self.app_state.user_settings.appearance_mode == "System":
            self.apply_appearance("System")

    def _on_theme_switch_toggled(self, dark: bool) -> None:
        mode = "Dark" if dark else "Light"
        self.app_state.user_settings.appearance_mode = mode  # type: ignore[assignment]
        self.app_state.user_settings.save(self.config.settings_path)
        self.apply_appearance(mode)
        self.settings_view.sync_appearance_var(mode)

    def _refresh_sidebar_mode_badge(self) -> None:
        if self.config.mock_mode:
            self.mode_badge.set_tone("● 纯离线模式", "neutral")
        else:
            model_name = self.config.ai_model
            if len(model_name) > 18:
                model_name = model_name[:17] + "…"
            self.mode_badge.set_tone(f"● AI · {model_name}", "ai")
            self.mode_badge.setToolTip(f"在线 AI · {self.config.ai_model}")

    def _show_page(self, key: str) -> None:
        if key not in self.pages:
            return
        self.app_state.active_page = key
        for name, btn in self.nav_buttons.items():
            set_button_role(btn, "nav", active=(name == key))
        self.stack.setCurrentWidget(self.pages[key])

        if key == "history":
            self.history_view.render_batches(self.db.list_batches())
        elif key == "settings":
            self.settings_view.refresh_library_mappings_ui()
            self.settings_view.refresh_env_tab_ui()

    def _goto_preview_with_auto_plan(self) -> None:
        self._show_page("preview")
        if self.app_state.last_scan is not None and not self.app_state.current_plans:
            self.preview_view.trigger_generate()

    def _sync_after_settings_saved(self) -> None:
        settings = self.app_state.user_settings
        self.apply_appearance(settings.appearance_mode)
        self.preview_view.set_mode_value(settings.default_organize_mode)
        self.preview_view.set_cleanup_source_dirs(settings.cleanup_empty_source_dirs)
        self.preview_view.set_default_preview_view(settings.default_preview_view)
        self.preview_view.set_default_library_mode(settings.default_library_mode)
        self.preview_view.set_ai_scope(settings.ai_scope)
        self._refresh_sidebar_mode_badge()

    # ---------- AI 连接探测 / 缓存 / 预览导出 ----------
    def _handle_test_ai_connection(
        self,
        probe_config: AppConfig,
        on_done: Callable[[ConnectionTestResult], None],
    ) -> None:
        self._task_runner.run(
            lambda: test_ai_connection(probe_config),
            on_result=on_done,
            on_error=lambda msg: on_done(ConnectionTestResult(ok=False, message=f"连接测试失败：{msg}")),
        )

    def _handle_clear_ai_cache(self) -> int:
        return self.db.clear_ai_cache()

    def _export_current_preview_plan(self) -> None:
        if self.app_state.last_scan is None or not self.app_state.current_plans:
            QMessageBox.warning(self, "提示", "请先生成预览方案后再导出。")
            return
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            "保存预览方案",
            f"smartidy_preview_{ts}.md",
            "Markdown 方案报告 (*.md);;Excel 表格 (CSV) (*.csv)",
        )
        if not chosen:
            return
        out_path = Path(chosen)
        source_root = self.app_state.last_scan.root_dir
        target_root = self.app_state.target_dir or source_root
        try:
            if out_path.suffix.lower() == ".csv":
                export_preview_plan_csv(self.app_state.current_plans, out_path, source_root=source_root, target_root=target_root)
            else:
                export_preview_plan_markdown(
                    self.app_state.current_plans,
                    out_path,
                    source_root=source_root,
                    target_root=target_root,
                    notice=self.app_state.last_notice,
                )
            QMessageBox.information(self, "导出成功", f"预览方案已保存至：\n{out_path}")
        except OSError as exc:
            QMessageBox.critical(self, "导出失败", str(exc))

    # ---------- 后台扫描 ----------
    def _start_scan(self, target: Path) -> None:
        self.scan_view.set_scanning(target)
        settings = self.app_state.user_settings
        include_subdirs = settings.include_subdirs
        detect_duplicates = settings.detect_duplicates
        include_dotfiles = settings.include_dotfiles
        excluded_dirs = settings.effective_excluded_dirs()
        dup_keep_policy = settings.duplicate_keep_policy

        self._task_runner.run(
            lambda: scan_directory(
                target,
                include_subdirs=include_subdirs,
                detect_duplicates=detect_duplicates,
                include_dotfiles=include_dotfiles,
                excluded_dirs=excluded_dirs,
                duplicate_keep_policy=dup_keep_policy,
            ),
            on_result=self._on_scan_done,
            on_error=self._on_scan_error,
        )

    def _on_scan_done(self, result: ScanResult) -> None:
        self.app_state.selected_dir = result.root_dir
        self.app_state.last_scan = result
        self.app_state.current_plans = []
        self.app_state.library_profile = None
        self.app_state.user_settings.last_source_dir = str(result.root_dir)
        self.app_state.user_settings.save(self.config.settings_path)
        self.scan_view.show_scan_result(result)

    def _on_scan_error(self, message: str) -> None:
        self.scan_view.show_scan_error(message)

    # ---------- 后台方案生成 ----------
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
            QMessageBox.warning(self, "提示", "请先在「扫描与体检」页完成文件夹扫描。")
            return

        target_path = Path(raw_target) if raw_target else None
        try:
            resolved_target = validate_target_directory(scan_result.root_dir, target_path)
        except ValueError as exc:
            QMessageBox.critical(self, "目标文件夹无效", str(exc))
            return

        if library_mode and not raw_target:
            QMessageBox.warning(self, "提示", "开启「按已有分类归档」时，请先选择已分类好的目标文件夹。")
            return

        clean_scope = ai_scope if ai_scope in ("off", "smart", "full") else "smart"
        clean_instruction = user_instruction.replace("\r", " ").replace("\n", " ").strip()[:200]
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

        def job(signals: WorkerSignals) -> tuple[Path, LibraryProfile | None, list[PlanItem], str]:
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
                    notice = f"按已有分类归档（{profile_label}）· 已识别 {len(cat_names)} 个现有文件夹（{cat_preview}）"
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
                    on_stage=signals.stage.emit,
                )
                plans = ai_res.plans
                notice = f"{notice} · {humanize_ui_text(ai_res.notice)}"

            return resolved_target, lib_profile, plans, notice

        self._task_runner.run(
            job,
            pass_signals=True,
            on_stage=lambda msg: self.preview_view.set_generating_stage(humanize_ui_text(msg)),
            on_result=lambda payload: self._on_generate_plan_done(*payload),
            on_error=self._on_generate_plan_error,
        )

    def _on_generate_plan_done(
        self,
        resolved_target: Path,
        lib_profile: LibraryProfile | None,
        plans: list[PlanItem],
        notice: str,
    ) -> None:
        self.preview_view.set_generating(False)
        self.app_state.target_dir = resolved_target
        self.app_state.library_profile = lib_profile
        self.app_state.current_plans = plans
        self.app_state.collapsed_groups.clear()
        self.app_state.preview_filter = "all"
        self.app_state.last_notice = notice
        self.preview_view.set_filter("all")

    def _on_generate_plan_error(self, message: str) -> None:
        self.preview_view.set_generating(False)
        self.preview_view.show_empty(f"生成方案失败：{message}")
        QMessageBox.critical(self, "生成方案失败", message)

    def _handle_bind_library_mapping(self, pending_category: str, target_dir_name: str) -> None:
        lib_profile = self.app_state.library_profile
        if lib_profile is None:
            return
        self.app_state.user_settings.set_library_mapping(lib_profile.root_dir, pending_category, target_dir_name)
        self.app_state.user_settings.save(self.config.settings_path)
        count = batch_reassign_category_to_existing_dir(
            self.app_state.current_plans,
            lib_profile.root_dir,
            pending_category,
            target_dir_name,
        )
        self.preview_view.render_preview(f"已将「{pending_category}」共 {count} 个文件对应到「{target_dir_name}」，下次将自动归入")

    # ---------- 后台执行 ----------
    def _execute_current_plan(self) -> None:
        if not self.app_state.selected_dir or not self.app_state.current_plans:
            QMessageBox.warning(self, "提示", "请先生成预览方案。")
            return
        selected_count = sum(1 for p in self.app_state.current_plans if p.selected)
        if selected_count == 0:
            QMessageBox.information(
                self,
                "提示",
                "当前没有勾选要整理的文件（如需新建缺失文件夹，请先点击上方「允许新建缺失文件夹」）。",
            )
            return
        ans = QMessageBox.question(
            self,
            "确认开始整理",
            f"即将安全移动 {selected_count} 个文件（整理后可随时一键恢复），是否继续？",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return

        self.preview_view.set_executing(True, total=selected_count)
        root_dir = self.app_state.selected_dir
        plans_snapshot = list(self.app_state.current_plans)
        export_fmt = self.app_state.user_settings.auto_export_format
        cleanup_sources = self.preview_view.should_cleanup_source_dirs()
        conflict_policy = self.app_state.user_settings.conflict_policy

        def job(signals: WorkerSignals) -> tuple[ExecutionReport, str]:
            report = execute_plan(
                root_dir,
                plans_snapshot,
                db=self.db,
                on_progress=signals.progress.emit,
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
            return report, summary_path

        self._task_runner.run(
            job,
            pass_signals=True,
            on_progress=self.preview_view.update_progress,
            on_result=lambda payload: self._on_execute_done(*payload),
            on_error=self._on_execute_error,
        )

    def _on_execute_done(self, report: ExecutionReport, report_summary: str) -> None:
        self.preview_view.set_executing(False)
        self.app_state.last_report = report
        self.app_state.current_plans = []
        self.preview_view.show_empty("本次整理已完成！可前往「历史与撤销」查看详情或随时一键恢复。")
        QMessageBox.information(
            self,
            "整理完成",
            f"本次整理已完成！\n"
            f"成功整理：{report.success_count} 个  |  跳过：{report.skipped_count} 个  |  失败：{report.failed_count} 个\n"
            f"详细报告已保存至：{report_summary}",
        )
        self._show_page("history")

    def _on_execute_error(self, message: str) -> None:
        self.preview_view.set_executing(False)
        QMessageBox.critical(self, "整理失败", message)

    # ---------- 历史与撤销 ----------
    def _handle_undo(self, batch_id: str) -> None:
        self.history_view.set_undoing(True)
        self._task_runner.run(
            lambda: undo_batch(batch_id, self.db),
            on_result=self._on_undo_done,
            on_error=self._on_undo_error,
        )

    def _on_undo_done(self, res: dict[str, int]) -> None:
        self.history_view.set_undoing(False)
        QMessageBox.information(
            self,
            "撤销完成",
            f"已恢复原位：{res['restored']} 个\n"
            f"原位置已有同名文件跳过：{res['conflicts']} 个\n"
            f"文件已不存在：{res['missing']} 个",
        )
        self.history_view.render_batches(self.db.list_batches())

    def _on_undo_error(self, message: str) -> None:
        self.history_view.set_undoing(False)
        QMessageBox.critical(self, "撤销失败", message)

    def _handle_view_batch_details(self, batch_id: str) -> None:
        operations = self.db.get_batch_operations(batch_id)
        self.history_view.show_batch_details_modal(batch_id, operations)

    def _handle_open_history_dir(self, raw_dir: str) -> None:
        if not open_in_file_manager(Path(raw_dir)):
            QMessageBox.critical(self, "无法打开", f"文件夹不存在或无法打开：{raw_dir}")

    def _handle_export_batch_csv(self, batch_id: str) -> None:
        operations = self.db.get_batch_operations(batch_id)
        out_path = self.config.data_dir / f"report_{batch_id}.csv"
        try:
            export_batch_csv(batch_id, operations, out_path)
            QMessageBox.information(self, "导出成功", f"整理记录表格已导出至：\n{out_path}")
        except OSError as exc:
            QMessageBox.critical(self, "导出失败", str(exc))

    def _remove_batch_reports(self, batch_id: str) -> None:
        for ext in ("md", "csv"):
            report_file = self.config.data_dir / f"report_{batch_id}.{ext}"
            try:
                if report_file.exists() and report_file.is_file():
                    report_file.unlink()
            except OSError:
                pass

    def _handle_delete_batch(self, batch_id: str) -> None:
        if self.db.delete_batch(batch_id):
            self._remove_batch_reports(batch_id)
            QMessageBox.information(self, "已删除", f"该条历史记录（{batch_id}）及对应报告已删除（你的文件未受任何影响）。")
        self.history_view.render_batches(self.db.list_batches())

    def _handle_clear_undone_batches(self) -> None:
        removed_ids = self.db.delete_undone_batches()
        for bid in removed_ids:
            self._remove_batch_reports(bid)
        if removed_ids:
            QMessageBox.information(self, "已清空", f"已清理 {len(removed_ids)} 条已撤销的历史记录。")
        else:
            QMessageBox.information(self, "提示", "当前没有已撤销的历史记录。")
        self.history_view.render_batches(self.db.list_batches())
