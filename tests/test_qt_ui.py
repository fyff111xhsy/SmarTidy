"""PySide6 (Qt 6) 桌面界面无头自动化回归测试。"""

from __future__ import annotations

import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from core.config import AppConfig
from core.db import HistoryDB
from core.models import ExecutionReport, FileItem, OperationRecord, PlanItem, ScanResult
from core.settings import UserSettings
from ui.components.widgets import AI_SCOPE_LABELS, APPEARANCE_LABELS, ui_font
from ui.components.workers import TaskRunner, WorkerSignals
from ui.main_window import MainWindow
from ui.state import AppState
from ui.theme import DARK_PALETTE, LIGHT_PALETTE, build_stylesheet
from ui.views.history_view import BatchDetailsDialog, HistoryView
from ui.views.preview_model import PreviewListModel
from ui.views.preview_view import PreviewView
from ui.views.scan_view import ScanView
from ui.views.settings_view import SettingsView


@pytest.fixture(scope="session")
def qt_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
        app.setStyle("Fusion")
        app.setFont(ui_font(9.5))
    assert isinstance(app, QApplication)
    return app


def _make_config(tmp_path: Path) -> AppConfig:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return AppConfig(
        mock_mode=True,
        ai_api_key="",
        ai_base_url="https://api.deepseek.com",
        ai_model="deepseek-v4-flash",
        ai_timeout_seconds=15.0,
        data_dir=data_dir,
    )


def test_stylesheet_builds_for_light_and_dark(qt_app: QApplication) -> None:
    light_qss = build_stylesheet(LIGHT_PALETTE)
    dark_qss = build_stylesheet(DARK_PALETTE)
    assert LIGHT_PALETTE.bg_canvas in light_qss
    assert DARK_PALETTE.bg_canvas in dark_qss
    assert 'QFrame#Sidebar' in light_qss
    assert 'QPushButton[role="primary"]' in dark_qss


def test_main_window_boot_navigation_and_theme_switching(qt_app: QApplication, tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    db = HistoryDB(cfg.db_path)
    win = MainWindow(config=cfg, db=db)

    assert win.stack.currentWidget() is win.scan_view
    for key, widget in (
        ("preview", win.preview_view),
        ("history", win.history_view),
        ("settings", win.settings_view),
        ("scan", win.scan_view),
    ):
        win._show_page(key)
        assert win.stack.currentWidget() is widget

    win.apply_appearance("Dark")
    assert win._palette.mode == "Dark"
    assert win.theme_switch.isChecked() is True

    win.apply_appearance("Light")
    assert win._palette.mode == "Light"
    assert win.theme_switch.isChecked() is False

    win.apply_appearance("System")
    assert win._palette.mode in ("Light", "Dark")

    win.close()


def test_preview_model_large_dataset_and_interactions(qt_app: QApplication, tmp_path: Path) -> None:
    existing_dir = tmp_path / "文档"
    existing_dir.mkdir()
    plans: list[PlanItem] = []
    for i in range(2000):
        cat = f"分类_{i % 10:02d}"
        is_dup = i % 25 == 0
        is_pending = (i % 17 == 0) and not is_dup
        target_parent = existing_dir if (i % 10 == 0 and not is_dup) else (tmp_path / cat)
        plans.append(
            PlanItem(
                source_path=tmp_path / f"file_{i:04d}.pdf",
                target_path=target_parent / f"file_{i:04d}.pdf",
                size_bytes=1024 * (i + 1),
                category="_重复文件待处理" if is_dup else cat,
                action="quarantine_duplicate" if is_dup else "move",
                source="ai" if i % 5 == 0 else "rule",
                reason="按文件名语义归类" if i % 5 == 0 else "按后缀匹配",
                selected=not is_pending,
                requires_new_dir=is_pending,
                user_approved=not is_pending,
                confidence=0.91 if i % 5 == 0 else None,
            )
        )

    state = AppState(
        user_settings=UserSettings(),
        selected_dir=tmp_path,
        target_dir=tmp_path,
        last_scan=ScanResult(root_dir=tmp_path, total_files=2000, total_size_bytes=2000 * 1024),
        current_plans=plans,
    )
    model = PreviewListModel(state)
    emissions: list[int] = []
    model.selection_changed.connect(lambda: emissions.append(1))

    # 1. 平铺列表 2000 项构建
    state.preview_view_mode = "list"
    t0 = time.perf_counter()
    model.rebuild(out_root=tmp_path, keyword="")
    list_elapsed = time.perf_counter() - t0
    assert model.rowCount() == 2000
    assert list_elapsed < 1.0

    # 单项勾选
    prev_selected = plans[0].selected
    assert model.toggle_row_check(0) is True
    assert plans[0].selected is (not prev_selected)
    assert len(emissions) == 1

    # 2. 分组模式 2000 项构建 + 折叠/展开 + 整组勾选
    state.preview_view_mode = "grouped"
    t1 = time.perf_counter()
    model.rebuild(out_root=tmp_path, keyword="")
    grouped_elapsed = time.perf_counter() - t1
    assert grouped_elapsed < 1.0
    total_with_groups = model.rowCount()
    assert total_with_groups > 2000

    first_group = model.rows[0]
    assert first_group.kind == "group"
    child_count = len(first_group.items)

    # 折叠
    assert model.toggle_group_fold(0) is True
    assert model.rowCount() == total_with_groups - child_count

    # 展开
    assert model.toggle_group_fold(0) is True
    assert model.rowCount() == total_with_groups

    # 整组勾选
    before_all = first_group.all_selected
    assert model.toggle_row_check(0) is True
    assert all(p.selected is (not before_all) for p in first_group.items)

    # 关键词筛选
    model.rebuild(out_root=tmp_path, keyword="file_000")
    filtered_items = [r for r in model.rows if r.kind == "item"]
    assert len(filtered_items) == 10


def test_scan_view_renders_all_tabs(qt_app: QApplication, tmp_path: Path) -> None:
    view = ScanView(on_start_scan=lambda _p: None, on_goto_preview=lambda: None)
    files = [
        FileItem(path=tmp_path / "a.pdf", name="a.pdf", extension=".pdf", size_bytes=2048, modified_ts=1.0),
        FileItem(path=tmp_path / "b.pdf", name="b.pdf", extension=".pdf", size_bytes=2048, modified_ts=2.0, is_duplicate_extra=True),
        FileItem(path=tmp_path / "c.mp4", name="c.mp4", extension=".mp4", size_bytes=1024 * 1024 * 50, modified_ts=3.0),
    ]
    res = ScanResult(
        root_dir=tmp_path,
        total_files=3,
        total_size_bytes=sum(f.size_bytes for f in files),
        files=files,
        extension_counts={".pdf": 2, ".mp4": 1},
        duplicate_groups={1: [files[0], files[1]]},
        reclaimable_bytes=2048,
        errors=["权限不足: secret.bin"],
    )
    view.show_scan_result(res)
    assert view.kpi_labels["files"].text() == "3"
    assert not view.error_badge.isHidden()
    assert view._model.rowCount() == 2

    view.tab_selector._on_clicked("dup")
    assert view._model.rowCount() == 3

    view.tab_selector._on_clicked("large")
    assert view._model.rowCount() == 3


def test_history_view_and_batch_details_dialog(qt_app: QApplication, tmp_path: Path) -> None:
    db = HistoryDB(tmp_path / "hist.db")
    records = [
        OperationRecord(
            source_path=str(tmp_path / f"src_{i}.txt"),
            target_path=str(tmp_path / "文档" / f"src_{i}.txt"),
            action="move",
            status="success",
            message="按后缀规则整理",
        )
        for i in range(500)
    ]
    report = ExecutionReport(
        batch_id="batch_001",
        root_dir=tmp_path,
        total_selected=500,
        success_count=500,
        skipped_count=0,
        failed_count=0,
        records=records,
    )
    db.save_report(report)

    view = HistoryView(
        on_undo_batch=lambda _b: None,
        on_view_details=lambda _b: None,
        on_open_dir=lambda _d: None,
        on_export_csv=lambda _b: None,
        on_delete_batch=lambda _b: None,
        on_clear_undone=lambda: None,
    )
    view.render_batches(db.list_batches())
    assert len(view._undo_buttons) == 1
    view.set_undoing(True)
    assert not view._undo_buttons[0].isEnabled()
    view.set_undoing(False)
    assert view._undo_buttons[0].isEnabled()

    ops = db.get_batch_operations("batch_001")
    dlg = BatchDetailsDialog("batch_001", ops, LIGHT_PALETTE)
    assert dlg.model.rowCount() == 500
    dlg.model.set_filter("src_499")
    assert dlg.model.rowCount() == 1
    dlg.close()


def test_settings_view_roundtrip(qt_app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "critical", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)

    cfg = _make_config(tmp_path)
    state = AppState(user_settings=UserSettings())
    env_file = tmp_path / ".env"
    changed_calls: list[int] = []
    view = SettingsView(
        state,
        cfg,
        on_settings_changed=lambda: changed_calls.append(1),
        env_path=env_file,
    )

    # 切换预设并新增自定义分类
    view._select_rule_profile("developer")
    assert state.user_settings.active_profile == "developer"
    view.custom_cat_entry.setText("发票凭证")
    view.custom_ext_entry.setText("ofd invoice")
    view._add_or_update_custom_rule()
    assert state.user_settings.active_profile == "custom"
    assert ".ofd" in state.user_settings.custom_categories["发票凭证"]

    # 删除自定义分类
    view._delete_custom_rule("发票凭证")
    assert "发票凭证" not in state.user_settings.custom_categories

    # 常规设置保存
    view.pref_appearance_combo.setCurrentText(APPEARANCE_LABELS["Dark"])
    view.pref_excluded_entry.setText("重要备份 隐私")
    view._save_general_settings()
    reloaded = UserSettings.load(cfg.settings_path)
    assert reloaded.appearance_mode == "Dark"
    assert reloaded.custom_excluded_dirs == ["重要备份", "隐私"]

    # AI / .env 保存
    view.env_mock_cb.setChecked(False)
    view.env_key_entry.setText("sk-test-123")
    view.env_url_entry.setText("https://api.example.com")
    view.env_model_entry.setText("test-model")
    view.env_timeout_entry.setText("20")
    view.env_threshold_entry.setText("0.72")
    view._save_env_settings()

    env_text = env_file.read_text(encoding="utf-8")
    assert "MOCK_MODE=false" in env_text
    assert "AI_MODEL=test-model" in env_text
    assert cfg.mock_mode is False
    assert cfg.ai_model == "test-model"
    assert state.user_settings.ai_confidence_threshold == 0.72
    assert len(changed_calls) >= 2


def test_task_runner_pass_signals_and_error_delivery(qt_app: QApplication) -> None:
    runner = TaskRunner()
    stages: list[str] = []
    progresses: list[tuple[int, int, str]] = []
    results: list[object] = []
    errors: list[str] = []
    done_flags: list[int] = []

    def fast_job(signals: WorkerSignals) -> str:
        signals.stage.emit("step1")
        signals.progress.emit(1, 1, "done")
        return "ok"

    runner.run(
        fast_job,
        pass_signals=True,
        on_stage=stages.append,
        on_progress=lambda cur, total, msg: progresses.append((cur, total, msg)),
        on_result=results.append,
        on_finished=lambda: done_flags.append(1),
    )

    deadline = time.monotonic() + 2.0
    while len(done_flags) < 1 and time.monotonic() < deadline:
        qt_app.processEvents()
        time.sleep(0.005)

    assert stages == ["step1"]
    assert progresses == [(1, 1, "done")]
    assert results == ["ok"]

    def failing_job() -> None:
        raise RuntimeError("boom")

    runner.run(
        failing_job,
        on_error=errors.append,
        on_finished=lambda: done_flags.append(2),
    )
    deadline = time.monotonic() + 2.0
    while len(done_flags) < 2 and time.monotonic() < deadline:
        qt_app.processEvents()
        time.sleep(0.005)

    assert errors == ["boom"]
    runner.shutdown()


def test_preview_show_empty_resets_counts_and_settings_import_syncs_env_tab(
    qt_app: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)

    cfg = _make_config(tmp_path)
    state = AppState(
        user_settings=UserSettings(),
        selected_dir=tmp_path,
        target_dir=tmp_path,
        last_scan=ScanResult(root_dir=tmp_path, total_files=1, total_size_bytes=128),
        current_plans=[
            PlanItem(
                source_path=tmp_path / "doc.pdf",
                target_path=tmp_path / "文档" / "doc.pdf",
                size_bytes=128,
                category="文档",
                action="move",
                source="rule",
                reason="按后缀匹配",
                selected=True,
            )
        ],
    )
    preview = PreviewView(
        state,
        on_generate_plan=lambda *_args: None,
        on_execute_plan=lambda: None,
        on_bind_library_mapping=lambda *_args: None,
    )
    preview.render_preview("已生成方案")
    assert preview.filter_buttons["all"].text() == "全部 1"

    state.current_plans = []
    preview.show_empty("整理完成")
    assert preview.filter_buttons["all"].text() == "全部"
    assert preview.filter_buttons["move"].text() == "直接整理"
    assert preview.filter_buttons["approval"].text() == "待确认"
    assert preview.filter_buttons["dup"].text() == "重复文件"
    assert preview.notice_label.text() == "整理完成"

    backup_path = tmp_path / "backup_settings.json"
    backup_settings = UserSettings(
        ai_scope="full",
        ai_confidence_threshold=0.81,
        ai_enable_cache=False,
    )
    backup_settings.save(backup_path)

    settings_view = SettingsView(
        state,
        cfg,
        on_settings_changed=lambda: None,
    )
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: (str(backup_path), ""))
    settings_view._import_settings_json()

    assert settings_view.env_threshold_entry.text() == "0.81"
    assert settings_view.env_cache_cb.isChecked() is False
    assert settings_view.env_ai_scope_combo.currentText() == AI_SCOPE_LABELS["full"]
