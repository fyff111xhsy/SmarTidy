"""页面 4：规则与偏好设置视图（四标签重构：常规与安全 / 分类方案 / 目录对应记忆 / AI 与高级设置）。"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.config import (
    DEFAULT_EXCLUDED_DIRS,
    AppConfig,
    ConnectionTestResult,
    save_env_config,
)
from core.settings import (
    RULE_PROFILES,
    UserSettings,
    clone_profile_categories,
    parse_excluded_dirs,
    parse_extensions,
    upsert_custom_category,
)
from ui.components.widgets import (
    AI_LABEL_TO_SCOPE,
    AI_SCOPE_LABELS,
    APPEARANCE_LABEL_TO_MODE,
    APPEARANCE_LABELS,
    CONFLICT_LABEL_TO_POLICY,
    CONFLICT_POLICY_LABELS,
    DUPLICATE_KEEP_LABELS,
    DUPLICATE_LABEL_TO_KEEP,
    EXPORT_FORMAT_LABELS,
    EXPORT_LABEL_TO_FORMAT,
    ORGANIZE_LABEL_TO_MODE,
    ORGANIZE_MODE_LABELS,
    PREVIEW_LABEL_TO_VIEW,
    PREVIEW_VIEW_LABELS,
    BadgeLabel,
    ElidedLabel,
    SegmentedControl,
    SurfaceCard,
    build_page_header,
    make_scroll_area,
    mono_font,
    open_in_file_manager,
    set_button_role,
    ui_font,
)
from ui.state import AppState
from ui.theme import LIGHT_PALETTE, ThemePalette


class SettingsView(QWidget):
    """分标签页组织的规则、偏好、目录对应记忆与 AI 配置视图。"""

    def __init__(
        self,
        state: AppState,
        config: AppConfig,
        *,
        on_settings_changed: Callable[[], None],
        on_env_config_saved: Callable[[], None] | None = None,
        on_test_ai_connection: Callable[[AppConfig, Callable[[ConnectionTestResult], None]], None] | None = None,
        on_clear_ai_cache: Callable[[], int] | None = None,
        get_ai_cache_count: Callable[[], int] | None = None,
        env_path: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.app_state = state
        self.config = config
        self._on_settings_changed = on_settings_changed
        self._on_env_config_saved = on_env_config_saved
        self._on_test_ai_connection = on_test_ai_connection
        self._on_clear_ai_cache = on_clear_ai_cache
        self._get_ai_cache_count = get_ai_cache_count
        self._env_path = env_path
        self._show_api_key = False
        self._palette: ThemePalette = LIGHT_PALETTE

        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        root.addWidget(
            build_page_header(
                "规则与偏好设置",
                "按你的使用习惯自定义整理方式、安全选项、目录对应记忆与 AI 服务。",
            )
        )

        self.tab_selector = SegmentedControl(
            [
                ("general", "常规与安全"),
                ("rules", "分类方案"),
                ("mappings", "目录对应记忆"),
                ("env", "AI 与高级设置"),
            ],
            initial_key="general",
        )
        self.tab_selector.changed.connect(self._on_tab_change)
        root.addWidget(self.tab_selector)

        self.tab_stack = QStackedWidget()
        self._tab_keys = ("general", "rules", "mappings", "env")
        self.tab_stack.addWidget(make_scroll_area(self._build_general_tab()))
        self.tab_stack.addWidget(make_scroll_area(self._build_rules_tab()))
        self.tab_stack.addWidget(make_scroll_area(self._build_mappings_tab()))
        self.tab_stack.addWidget(make_scroll_area(self._build_env_tab()))
        root.addWidget(self.tab_stack, 1)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette

    def _on_tab_change(self, key: str) -> None:
        idx = self._tab_keys.index(key) if key in self._tab_keys else 0
        self.tab_stack.setCurrentIndex(idx)
        if key == "mappings":
            self.refresh_library_mappings_ui()
        elif key == "env":
            self.refresh_env_tab_ui()

    @staticmethod
    def _section_title(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setFont(ui_font(10.5, semibold=True))
        return lbl

    @staticmethod
    def _field_label(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setFont(ui_font(9.2))
        lbl.setProperty("textRole", "secondary")
        return lbl

    # =========================================================================
    # 标签 1：常规与安全
    # =========================================================================
    def _build_general_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 6, 12)
        layout.setSpacing(14)
        settings = self.app_state.user_settings

        # 卡片 1A：界面与默认行为
        ui_card = SurfaceCard()
        ui_grid = QGridLayout(ui_card)
        ui_grid.setContentsMargins(18, 16, 18, 16)
        ui_grid.setHorizontalSpacing(14)
        ui_grid.setVerticalSpacing(10)
        ui_grid.setColumnStretch(1, 1)
        ui_grid.setColumnStretch(3, 1)

        ui_grid.addWidget(self._section_title("界面与默认行为"), 0, 0, 1, 4)

        ui_grid.addWidget(self._field_label("界面主题"), 1, 0)
        self.pref_appearance_combo = QComboBox()
        self.pref_appearance_combo.addItems(list(APPEARANCE_LABELS.values()))
        self.pref_appearance_combo.setCurrentText(APPEARANCE_LABELS.get(settings.appearance_mode, APPEARANCE_LABELS["System"]))
        ui_grid.addWidget(self.pref_appearance_combo, 1, 1)

        ui_grid.addWidget(self._field_label("默认归档方式"), 1, 2)
        self.pref_mode_combo = QComboBox()
        self.pref_mode_combo.addItems(list(ORGANIZE_MODE_LABELS.values()))
        self.pref_mode_combo.setCurrentText(ORGANIZE_MODE_LABELS.get(settings.default_organize_mode, ORGANIZE_MODE_LABELS["type"]))
        ui_grid.addWidget(self.pref_mode_combo, 1, 3)

        ui_grid.addWidget(self._field_label("默认预览视图"), 2, 0)
        self.pref_preview_view_combo = QComboBox()
        self.pref_preview_view_combo.addItems(list(PREVIEW_VIEW_LABELS.values()))
        self.pref_preview_view_combo.setCurrentText(PREVIEW_VIEW_LABELS.get(settings.default_preview_view, PREVIEW_VIEW_LABELS["list"]))
        ui_grid.addWidget(self.pref_preview_view_combo, 2, 1)

        ui_grid.addWidget(self._field_label("报告自动导出"), 2, 2)
        self.pref_export_combo = QComboBox()
        self.pref_export_combo.addItems(list(EXPORT_FORMAT_LABELS.values()))
        self.pref_export_combo.setCurrentText(EXPORT_FORMAT_LABELS.get(settings.auto_export_format, EXPORT_FORMAT_LABELS["markdown"]))
        ui_grid.addWidget(self.pref_export_combo, 2, 3)

        self.pref_default_lib_cb = QCheckBox("启动时默认勾选「按已有分类归档」")
        self.pref_default_lib_cb.setChecked(settings.default_library_mode)
        ui_grid.addWidget(self.pref_default_lib_cb, 3, 0, 1, 4)
        layout.addWidget(ui_card)

        # 卡片 1B：扫描与安全策略
        safety_card = SurfaceCard()
        s_grid = QGridLayout(safety_card)
        s_grid.setContentsMargins(18, 16, 18, 16)
        s_grid.setHorizontalSpacing(14)
        s_grid.setVerticalSpacing(10)
        s_grid.setColumnStretch(1, 1)
        s_grid.setColumnStretch(3, 1)

        s_grid.addWidget(self._section_title("扫描与安全策略"), 0, 0, 1, 4)

        s_grid.addWidget(self._field_label("重复保留策略"), 1, 0)
        self.pref_dup_policy_combo = QComboBox()
        self.pref_dup_policy_combo.addItems(list(DUPLICATE_KEEP_LABELS.values()))
        self.pref_dup_policy_combo.setCurrentText(DUPLICATE_KEEP_LABELS.get(settings.duplicate_keep_policy, DUPLICATE_KEEP_LABELS["oldest"]))
        s_grid.addWidget(self.pref_dup_policy_combo, 1, 1)

        s_grid.addWidget(self._field_label("同名冲突处理"), 1, 2)
        self.pref_conflict_policy_combo = QComboBox()
        self.pref_conflict_policy_combo.addItems(list(CONFLICT_POLICY_LABELS.values()))
        self.pref_conflict_policy_combo.setCurrentText(CONFLICT_POLICY_LABELS.get(settings.conflict_policy, CONFLICT_POLICY_LABELS["rename"]))
        s_grid.addWidget(self.pref_conflict_policy_combo, 1, 3)

        self.pref_subdirs_cb = QCheckBox("扫描包含子文件夹")
        self.pref_subdirs_cb.setChecked(settings.include_subdirs)
        s_grid.addWidget(self.pref_subdirs_cb, 2, 0, 1, 2)

        self.pref_dup_cb = QCheckBox("自动检测重复文件")
        self.pref_dup_cb.setChecked(settings.detect_duplicates)
        s_grid.addWidget(self.pref_dup_cb, 2, 2, 1, 2)

        self.pref_dotfiles_cb = QCheckBox("包含以“.”开头的隐藏配置文件（如 .gitignore）")
        self.pref_dotfiles_cb.setChecked(settings.include_dotfiles)
        s_grid.addWidget(self.pref_dotfiles_cb, 3, 0, 1, 2)

        self.pref_cleanup_cb = QCheckBox("整理后自动删除变空的原文件夹（默认关闭）")
        self.pref_cleanup_cb.setChecked(settings.cleanup_empty_source_dirs)
        s_grid.addWidget(self.pref_cleanup_cb, 3, 2, 1, 2)

        s_grid.addWidget(self._field_label("扫描时跳过以下文件夹（空格或逗号分隔）："), 4, 0, 1, 4)
        self.pref_excluded_entry = QLineEdit()
        self.pref_excluded_entry.setPlaceholderText("例如：重要备份 个人隐私 归档项目（扫描时会自动跳过）")
        if settings.custom_excluded_dirs:
            self.pref_excluded_entry.setText(" ".join(settings.custom_excluded_dirs))
        s_grid.addWidget(self.pref_excluded_entry, 5, 0, 1, 4)

        builtin_str = "、".join(sorted(DEFAULT_EXCLUDED_DIRS))
        builtin_lbl = QLabel(f"系统默认跳过的技术文件夹：{builtin_str}")
        builtin_lbl.setFont(mono_font(8.3))
        builtin_lbl.setProperty("textRole", "muted")
        builtin_lbl.setWordWrap(True)
        s_grid.addWidget(builtin_lbl, 6, 0, 1, 4)
        layout.addWidget(safety_card)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        save_btn = set_button_role(QPushButton("保存设置"), "primary")
        save_btn.clicked.connect(self._save_general_settings)
        btn_row.addWidget(save_btn)

        reset_btn = set_button_role(QPushButton("恢复默认设置"), "secondary")
        reset_btn.clicked.connect(self._reset_all_settings)
        btn_row.addWidget(reset_btn)
        btn_row.addStretch(1)
        layout.addLayout(btn_row)
        layout.addStretch(1)
        return page

    # =========================================================================
    # 标签 2：分类方案
    # =========================================================================
    def _build_rules_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 6, 12)
        layout.setSpacing(14)

        profile_card = SurfaceCard()
        p_layout = QVBoxLayout(profile_card)
        p_layout.setContentsMargins(18, 16, 18, 16)
        p_layout.setSpacing(10)

        p_head = QHBoxLayout()
        p_head.addWidget(self._section_title("常用场景分类预设"))
        p_head.addStretch(1)
        copy_btn = set_button_role(QPushButton("复制当前方案并自定义 →"), "tonal")
        copy_btn.clicked.connect(self._copy_profile_to_custom)
        p_head.addWidget(copy_btn)
        p_layout.addLayout(p_head)

        grid = QGridLayout()
        grid.setSpacing(8)
        self.profile_buttons: dict[str, QPushButton] = {}
        for idx, (pkey, pdata) in enumerate(RULE_PROFILES.items()):
            r, c = divmod(idx, 3)
            btn = set_button_role(QPushButton(str(pdata["label"])), "profileTile")
            btn.clicked.connect(lambda _c=False, k=pkey: self._select_rule_profile(k))
            grid.addWidget(btn, r, c)
            self.profile_buttons[pkey] = btn
        p_layout.addLayout(grid)

        self.profile_desc_label = QLabel("")
        self.profile_desc_label.setFont(ui_font(9.0))
        self.profile_desc_label.setProperty("textRole", "secondary")
        self.profile_desc_label.setWordWrap(True)
        p_layout.addWidget(self.profile_desc_label)
        layout.addWidget(profile_card)

        rules_card = SurfaceCard()
        r_layout = QVBoxLayout(rules_card)
        r_layout.setContentsMargins(18, 16, 18, 16)
        r_layout.setSpacing(10)
        r_layout.addWidget(self._section_title("当前分类规则与自定义编辑"))

        editor_card = SurfaceCard(alt=True)
        editor_row = QHBoxLayout(editor_card)
        editor_row.setContentsMargins(10, 10, 10, 10)
        editor_row.setSpacing(8)

        self.custom_cat_entry = QLineEdit()
        self.custom_cat_entry.setPlaceholderText("分类名，如：发票")
        self.custom_cat_entry.setFixedWidth(150)
        editor_row.addWidget(self.custom_cat_entry)

        self.custom_ext_entry = QLineEdit()
        self.custom_ext_entry.setPlaceholderText("文件后缀（空格或逗号分隔），如：pdf ofd xlsx")
        editor_row.addWidget(self.custom_ext_entry, 1)

        upsert_btn = set_button_role(QPushButton("添加 / 更新"), "primary")
        upsert_btn.clicked.connect(self._add_or_update_custom_rule)
        editor_row.addWidget(upsert_btn)
        r_layout.addWidget(editor_card)

        self._rules_list_container = QWidget()
        self._rules_list_layout = QGridLayout(self._rules_list_container)
        self._rules_list_layout.setContentsMargins(0, 4, 0, 0)
        self._rules_list_layout.setHorizontalSpacing(10)
        self._rules_list_layout.setVerticalSpacing(6)
        self._rules_list_layout.setColumnStretch(1, 1)
        r_layout.addWidget(self._rules_list_container)
        layout.addWidget(rules_card)
        layout.addStretch(1)

        self.refresh_rules_ui()
        return page

    # =========================================================================
    # 标签 3：目录对应记忆
    # =========================================================================
    def _build_mappings_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 6, 12)
        layout.setSpacing(12)

        head = QHBoxLayout()
        desc = QLabel("在「预览与整理」中记住的“分类 → 文件夹”对应关系会保存在这里，下次整理同一文件夹时自动生效。")
        desc.setFont(ui_font(9.2))
        desc.setProperty("textRole", "secondary")
        desc.setWordWrap(True)
        head.addWidget(desc, 1)

        clear_btn = set_button_role(QPushButton("清空全部记忆"), "danger")
        clear_btn.clicked.connect(self._clear_all_library_mappings)
        head.addWidget(clear_btn)
        layout.addLayout(head)

        self._mappings_container = QWidget()
        self._mappings_layout = QVBoxLayout(self._mappings_container)
        self._mappings_layout.setContentsMargins(0, 0, 0, 0)
        self._mappings_layout.setSpacing(10)
        layout.addWidget(self._mappings_container)
        layout.addStretch(1)

        self.refresh_library_mappings_ui()
        return page

    # =========================================================================
    # 标签 4：AI 与高级设置
    # =========================================================================
    def _build_env_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 6, 12)
        layout.setSpacing(14)
        settings = self.app_state.user_settings

        # 卡片 4A：AI 服务连接
        env_card = SurfaceCard()
        e_layout = QVBoxLayout(env_card)
        e_layout.setContentsMargins(18, 16, 18, 16)
        e_layout.setSpacing(10)
        e_layout.addWidget(self._section_title("AI 服务连接与智能整理（保存后立即生效）"))

        self.env_mock_cb = QCheckBox("仅在本地运行（不联网，内置基础智能识别）")
        self.env_mock_cb.setChecked(self.config.mock_mode)
        e_layout.addWidget(self.env_mock_cb)

        form = QGridLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
        form.setColumnStretch(1, 1)

        form.addWidget(self._field_label("API 密钥 (Key)"), 0, 0)
        self.env_key_entry = QLineEdit()
        self.env_key_entry.setEchoMode(QLineEdit.EchoMode.Password)
        self.env_key_entry.setPlaceholderText("填写 AI 服务商提供的 API Key（支持 DeepSeek / OpenAI / 通义等兼容接口）")
        if self.config.ai_api_key:
            self.env_key_entry.setText(self.config.ai_api_key)
        form.addWidget(self.env_key_entry, 0, 1)
        self.env_key_toggle_btn = set_button_role(QPushButton("显示"), "compact")
        self.env_key_toggle_btn.setFixedWidth(58)
        self.env_key_toggle_btn.clicked.connect(self._toggle_api_key_visibility)
        form.addWidget(self.env_key_toggle_btn, 0, 2)

        form.addWidget(self._field_label("服务地址 (Base URL)"), 1, 0)
        self.env_url_entry = QLineEdit()
        self.env_url_entry.setPlaceholderText("https://api.deepseek.com")
        self.env_url_entry.setText(self.config.ai_base_url)
        form.addWidget(self.env_url_entry, 1, 1, 1, 2)

        form.addWidget(self._field_label("模型名称"), 2, 0)
        self.env_model_entry = QLineEdit()
        self.env_model_entry.setPlaceholderText("deepseek-v4-flash")
        self.env_model_entry.setText(self.config.ai_model)
        form.addWidget(self.env_model_entry, 2, 1, 1, 2)
        e_layout.addLayout(form)

        # 2x2 网格避免在 960px 宽度下横向溢出
        tune = QGridLayout()
        tune.setHorizontalSpacing(14)
        tune.setVerticalSpacing(8)
        tune.setColumnStretch(1, 1)
        tune.setColumnStretch(3, 1)

        tune.addWidget(self._field_label("超时（秒）"), 0, 0)
        self.env_timeout_entry = QLineEdit()
        self.env_timeout_entry.setMinimumWidth(60)
        t_val = self.config.ai_timeout_seconds
        self.env_timeout_entry.setText(str(int(t_val)) if float(t_val).is_integer() else f"{t_val:g}")
        tune.addWidget(self.env_timeout_entry, 0, 1)

        tune.addWidget(self._field_label("把握度提醒线"), 0, 2)
        self.env_threshold_entry = QLineEdit()
        self.env_threshold_entry.setMinimumWidth(60)
        self.env_threshold_entry.setText(f"{settings.ai_confidence_threshold:.2f}")
        tune.addWidget(self.env_threshold_entry, 0, 3)

        tune.addWidget(self._field_label("默认 AI 策略"), 1, 0)
        self.env_ai_scope_combo = QComboBox()
        self.env_ai_scope_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.env_ai_scope_combo.setMinimumContentsLength(10)
        self.env_ai_scope_combo.addItems(list(AI_SCOPE_LABELS.values()))
        self.env_ai_scope_combo.setCurrentText(AI_SCOPE_LABELS.get(settings.ai_scope, AI_SCOPE_LABELS["smart"]))
        tune.addWidget(self.env_ai_scope_combo, 1, 1)

        self.env_cache_cb = QCheckBox("启用本地识别缓存")
        self.env_cache_cb.setChecked(settings.ai_enable_cache)
        tune.addWidget(self.env_cache_cb, 1, 2, 1, 2)
        e_layout.addLayout(tune)

        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        save_ai_btn = set_button_role(QPushButton("保存 AI 设置"), "primary")
        save_ai_btn.clicked.connect(self._save_env_settings)
        act_row.addWidget(save_ai_btn)

        self.test_conn_btn = set_button_role(QPushButton("测试连接"), "tonal")
        self.test_conn_btn.clicked.connect(self._trigger_test_connection)
        act_row.addWidget(self.test_conn_btn)

        self.clear_cache_btn = set_button_role(QPushButton("清除识别缓存"), "danger")
        self.clear_cache_btn.clicked.connect(self._trigger_clear_ai_cache)
        act_row.addWidget(self.clear_cache_btn)

        self.cache_count_label = QLabel("当前缓存：0 条")
        self.cache_count_label.setFont(mono_font(8.8))
        self.cache_count_label.setProperty("textRole", "secondary")
        act_row.addWidget(self.cache_count_label)
        act_row.addStretch(1)
        e_layout.addLayout(act_row)

        self.conn_status_label = QLabel("")
        self.conn_status_label.setFont(ui_font(9.0))
        self.conn_status_label.setWordWrap(True)
        e_layout.addWidget(self.conn_status_label)

        privacy_lbl = QLabel("隐私承诺：仅发送文件名和文件夹名用于判断归类，绝不读取或上传任何文件内容；密钥仅保存在本机。")
        privacy_lbl.setFont(ui_font(8.5))
        privacy_lbl.setProperty("textRole", "muted")
        privacy_lbl.setWordWrap(True)
        e_layout.addWidget(privacy_lbl)
        layout.addWidget(env_card)

        # 卡片 4B：备份设置与本地数据
        backup_card = SurfaceCard()
        b_layout = QVBoxLayout(backup_card)
        b_layout.setContentsMargins(18, 16, 18, 16)
        b_layout.setSpacing(10)
        b_layout.addWidget(self._section_title("备份设置与本地数据"))

        b_desc = QLabel("可将你的分类方案、跳过文件夹、目录对应记忆和偏好设置导出为备份文件，方便迁移到新电脑。")
        b_desc.setFont(ui_font(9.0))
        b_desc.setProperty("textRole", "secondary")
        b_desc.setWordWrap(True)
        b_layout.addWidget(b_desc)

        b_row = QHBoxLayout()
        b_row.setSpacing(8)
        exp_btn = set_button_role(QPushButton("备份我的设置"), "primary")
        exp_btn.clicked.connect(self._export_settings_json)
        b_row.addWidget(exp_btn)

        imp_btn = set_button_role(QPushButton("恢复备份设置"), "tonal")
        imp_btn.clicked.connect(self._import_settings_json)
        b_row.addWidget(imp_btn)

        open_btn = set_button_role(QPushButton("打开数据文件夹"), "secondary")
        open_btn.clicked.connect(self._open_data_dir)
        b_row.addWidget(open_btn)
        b_row.addStretch(1)
        b_layout.addLayout(b_row)

        path_grid = QGridLayout()
        path_grid.setHorizontalSpacing(12)
        path_grid.setVerticalSpacing(4)
        path_grid.setColumnStretch(1, 1)
        for r, (label, val) in enumerate((("历史记录文件", str(self.config.db_path)), ("偏好设置文件", str(self.config.settings_path)))):
            path_grid.addWidget(self._field_label(label), r, 0)
            p_lbl = ElidedLabel(val, mode=Qt.TextElideMode.ElideMiddle)
            p_lbl.setFont(mono_font(8.6, bold=True))
            p_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            path_grid.addWidget(p_lbl, r, 1)
        b_layout.addLayout(path_grid)
        layout.addWidget(backup_card)
        layout.addStretch(1)

        self.refresh_env_tab_ui()
        return page

    # =========================================================================
    # 交互与刷新逻辑
    # =========================================================================
    def _toggle_api_key_visibility(self) -> None:
        self._show_api_key = not self._show_api_key
        self.env_key_entry.setEchoMode(QLineEdit.EchoMode.Normal if self._show_api_key else QLineEdit.EchoMode.Password)
        self.env_key_toggle_btn.setText("隐藏" if self._show_api_key else "显示")

    def refresh_env_tab_ui(self) -> None:
        count = self._get_ai_cache_count() if self._get_ai_cache_count is not None else 0
        self.cache_count_label.setText(f"当前缓存：{count} 条")
        settings = self.app_state.user_settings
        self.env_ai_scope_combo.setCurrentText(AI_SCOPE_LABELS.get(settings.ai_scope, AI_SCOPE_LABELS["smart"]))
        self.env_cache_cb.setChecked(settings.ai_enable_cache)
        self.env_threshold_entry.setText(f"{settings.ai_confidence_threshold:.2f}")

    def _save_env_settings(self) -> None:
        raw_timeout = self.env_timeout_entry.text().strip()
        try:
            timeout = float(raw_timeout)
        except ValueError:
            QMessageBox.critical(self, "参数无效", "请求超时必须是大于 0 的数字（单位：秒）。")
            return
        if timeout <= 0:
            QMessageBox.critical(self, "参数无效", "请求超时必须大于 0。")
            return

        raw_threshold = self.env_threshold_entry.text().strip()
        try:
            threshold = float(raw_threshold)
        except ValueError:
            QMessageBox.critical(self, "参数无效", "把握度提醒线必须是 0.30 到 0.95 之间的数字。")
            return
        if not (0.3 <= threshold <= 0.95):
            QMessageBox.critical(self, "参数无效", "把握度提醒线需在 0.30 ~ 0.95 之间。")
            return

        save_env_config(
            mock_mode=self.env_mock_cb.isChecked(),
            ai_api_key=self.env_key_entry.text(),
            ai_base_url=self.env_url_entry.text(),
            ai_model=self.env_model_entry.text(),
            ai_timeout_seconds=timeout,
            env_path=self._env_path,
            config=self.config,
        )

        settings = self.app_state.user_settings
        settings.ai_scope = AI_LABEL_TO_SCOPE.get(self.env_ai_scope_combo.currentText(), "smart")  # type: ignore[assignment]
        settings.ai_confidence_threshold = round(threshold, 2)
        settings.ai_enable_cache = self.env_cache_cb.isChecked()
        settings.save(self.config.settings_path)

        if self._on_env_config_saved is not None:
            self._on_env_config_saved()
        self._on_settings_changed()
        self.conn_status_label.setText("已保存并立即生效（无需重启软件）。")
        self.conn_status_label.setStyleSheet(f"color: {self._palette.match_fg};")
        QMessageBox.information(self, "已保存", "AI 设置已保存并立即生效。")

    def _trigger_test_connection(self) -> None:
        if self._on_test_ai_connection is None:
            return
        raw_timeout = self.env_timeout_entry.text().strip()
        try:
            timeout = float(raw_timeout)
        except ValueError:
            timeout = 30.0
        probe_cfg = AppConfig(
            mock_mode=False,
            ai_api_key=self.env_key_entry.text().strip(),
            ai_base_url=self.env_url_entry.text().strip() or "https://api.deepseek.com",
            ai_model=self.env_model_entry.text().strip() or "deepseek-v4-flash",
            ai_timeout_seconds=timeout if timeout > 0 else 30.0,
            data_dir=self.config.data_dir,
        )
        self.test_conn_btn.setEnabled(False)
        self.test_conn_btn.setText("测试中...")
        self.conn_status_label.setText("正在测试 AI 连接，请稍候...")
        self.conn_status_label.setStyleSheet(f"color: {self._palette.text_secondary};")

        def on_done(result: ConnectionTestResult) -> None:
            self.test_conn_btn.setEnabled(True)
            self.test_conn_btn.setText("测试连接")
            color = self._palette.match_fg if result.ok else self._palette.error_fg
            self.conn_status_label.setText(result.message)
            self.conn_status_label.setStyleSheet(f"color: {color};")

        self._on_test_ai_connection(probe_cfg, on_done)

    def _trigger_clear_ai_cache(self) -> None:
        if self._on_clear_ai_cache is None:
            return
        ans = QMessageBox.question(
            self,
            "清除识别缓存",
            "确定清除本地保存的 AI 识别缓存吗？\n（不会影响任何历史整理记录和你的文件）",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        cleared = self._on_clear_ai_cache()
        self.refresh_env_tab_ui()
        QMessageBox.information(self, "已清除", f"已清除 {cleared} 条 AI 识别缓存。")

    def sync_appearance_var(self, mode: str) -> None:
        self.pref_appearance_combo.setCurrentText(APPEARANCE_LABELS.get(mode, APPEARANCE_LABELS["System"]))

    def _sync_general_widgets(self, settings: UserSettings) -> None:
        self.pref_appearance_combo.setCurrentText(APPEARANCE_LABELS.get(settings.appearance_mode, APPEARANCE_LABELS["System"]))
        self.pref_mode_combo.setCurrentText(ORGANIZE_MODE_LABELS.get(settings.default_organize_mode, ORGANIZE_MODE_LABELS["type"]))
        self.pref_preview_view_combo.setCurrentText(PREVIEW_VIEW_LABELS.get(settings.default_preview_view, PREVIEW_VIEW_LABELS["list"]))
        self.pref_export_combo.setCurrentText(EXPORT_FORMAT_LABELS.get(settings.auto_export_format, EXPORT_FORMAT_LABELS["markdown"]))
        self.pref_dup_policy_combo.setCurrentText(DUPLICATE_KEEP_LABELS.get(settings.duplicate_keep_policy, DUPLICATE_KEEP_LABELS["oldest"]))
        self.pref_conflict_policy_combo.setCurrentText(CONFLICT_POLICY_LABELS.get(settings.conflict_policy, CONFLICT_POLICY_LABELS["rename"]))
        self.pref_subdirs_cb.setChecked(settings.include_subdirs)
        self.pref_dup_cb.setChecked(settings.detect_duplicates)
        self.pref_dotfiles_cb.setChecked(settings.include_dotfiles)
        self.pref_cleanup_cb.setChecked(settings.cleanup_empty_source_dirs)
        self.pref_default_lib_cb.setChecked(settings.default_library_mode)
        self.pref_excluded_entry.setText(" ".join(settings.custom_excluded_dirs) if settings.custom_excluded_dirs else "")

    def _save_general_settings(self) -> None:
        settings = self.app_state.user_settings
        settings.appearance_mode = APPEARANCE_LABEL_TO_MODE.get(self.pref_appearance_combo.currentText(), "System")  # type: ignore[assignment]
        settings.default_organize_mode = ORGANIZE_LABEL_TO_MODE.get(self.pref_mode_combo.currentText(), "type")  # type: ignore[assignment]
        settings.default_preview_view = PREVIEW_LABEL_TO_VIEW.get(self.pref_preview_view_combo.currentText(), "list")  # type: ignore[assignment]
        settings.auto_export_format = EXPORT_LABEL_TO_FORMAT.get(self.pref_export_combo.currentText(), "markdown")  # type: ignore[assignment]
        settings.duplicate_keep_policy = DUPLICATE_LABEL_TO_KEEP.get(self.pref_dup_policy_combo.currentText(), "oldest")  # type: ignore[assignment]
        settings.conflict_policy = CONFLICT_LABEL_TO_POLICY.get(self.pref_conflict_policy_combo.currentText(), "rename")  # type: ignore[assignment]
        settings.include_subdirs = self.pref_subdirs_cb.isChecked()
        settings.detect_duplicates = self.pref_dup_cb.isChecked()
        settings.include_dotfiles = self.pref_dotfiles_cb.isChecked()
        settings.cleanup_empty_source_dirs = self.pref_cleanup_cb.isChecked()
        settings.default_library_mode = self.pref_default_lib_cb.isChecked()
        settings.custom_excluded_dirs = parse_excluded_dirs(self.pref_excluded_entry.text())
        settings.save(self.config.settings_path)
        self._on_settings_changed()
        QMessageBox.information(self, "已保存", "常规与安全设置已保存。")

    def _reset_all_settings(self) -> None:
        ans = QMessageBox.question(
            self,
            "恢复默认",
            "确定将常规设置、跳过文件夹、自定义分类规则和目录对应记忆恢复为默认值吗？",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        fresh = UserSettings()
        fresh.save(self.config.settings_path)
        self.app_state.user_settings = fresh
        self._sync_general_widgets(fresh)
        self._on_settings_changed()
        self.refresh_rules_ui()
        self.refresh_library_mappings_ui()
        self.refresh_env_tab_ui()
        QMessageBox.information(self, "已恢复", "已恢复为默认设置。")

    def _select_rule_profile(self, profile_key: str) -> None:
        self.app_state.user_settings.active_profile = profile_key  # type: ignore[assignment]
        self.app_state.user_settings.save(self.config.settings_path)
        self.refresh_rules_ui()

    def _copy_profile_to_custom(self) -> None:
        base_key = self.app_state.user_settings.active_profile
        if base_key == "custom":
            QMessageBox.information(self, "提示", "当前已在自定义方案模式，可直接编辑下方规则。")
            return
        self.app_state.user_settings.custom_categories = clone_profile_categories(base_key)
        self.app_state.user_settings.active_profile = "custom"
        self.app_state.user_settings.save(self.config.settings_path)
        self.refresh_rules_ui()
        QMessageBox.information(self, "已复制", f"已将「{RULE_PROFILES[base_key]['label']}」复制到自定义区，你可以自由增删修改。")

    def _add_or_update_custom_rule(self) -> None:
        cat_name = self.custom_cat_entry.text().strip()
        exts = parse_extensions(self.custom_ext_entry.text().strip())
        if not exts:
            QMessageBox.warning(self, "提示", "请输入至少一个有效文件后缀（例如：pdf docx 或 .jpg）。")
            return

        settings = self.app_state.user_settings
        target_map = (
            dict(settings.custom_categories)
            if settings.active_profile == "custom"
            else clone_profile_categories(settings.active_profile)
        )
        try:
            migrated = upsert_custom_category(target_map, cat_name, exts)
        except ValueError as exc:
            QMessageBox.critical(self, "分类名称无效", str(exc))
            return

        settings.custom_categories = target_map
        settings.active_profile = "custom"
        settings.save(self.config.settings_path)
        self.custom_cat_entry.clear()
        self.custom_ext_entry.clear()
        self.refresh_rules_ui()

        if migrated:
            detail = "、".join(f"{ext}（原属「{old}」）" for ext, old in migrated)
            QMessageBox.information(self, "规则已更新（已自动去重）", f"已将以下文件后缀归入「{cat_name}」，确保新规则生效：\n{detail}")

    def _load_rule_into_editor(self, cat_name: str, exts: tuple[str, ...]) -> None:
        self.custom_cat_entry.setText(cat_name)
        self.custom_ext_entry.setText(" ".join(exts))

    def _delete_custom_rule(self, cat_name: str) -> None:
        settings = self.app_state.user_settings
        if settings.active_profile != "custom":
            settings.custom_categories = clone_profile_categories(settings.active_profile)
            settings.active_profile = "custom"
        settings.custom_categories.pop(cat_name, None)
        settings.save(self.config.settings_path)
        self.refresh_rules_ui()

    def refresh_rules_ui(self) -> None:
        active_key = self.app_state.user_settings.active_profile
        for key, btn in self.profile_buttons.items():
            set_button_role(btn, "profileTile", active=(key == active_key))

        profile = RULE_PROFILES[active_key]
        self.profile_desc_label.setText(f"当前方案：{profile['label']} — {profile['description']}")

        while self._rules_list_layout.count():
            item = self._rules_list_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        active_categories = self.app_state.user_settings.get_active_categories()
        for row_idx, (cat, exts) in enumerate(active_categories.items()):
            self._rules_list_layout.addWidget(BadgeLabel(cat, "neutral"), row_idx, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            ext_lbl = QLabel("  ".join(exts))
            ext_lbl.setFont(mono_font(8.6))
            ext_lbl.setProperty("textRole", "secondary")
            ext_lbl.setWordWrap(True)
            self._rules_list_layout.addWidget(ext_lbl, row_idx, 1)

            edit_btn = set_button_role(QPushButton("编辑"), "ghost")
            edit_btn.setFixedWidth(52)
            edit_btn.clicked.connect(lambda _c=False, c=cat, e=exts: self._load_rule_into_editor(c, e))
            self._rules_list_layout.addWidget(edit_btn, row_idx, 2)

            del_btn = set_button_role(QPushButton("删除"), "dangerGhost")
            del_btn.setFixedWidth(52)
            del_btn.clicked.connect(lambda _c=False, c=cat: self._delete_custom_rule(c))
            self._rules_list_layout.addWidget(del_btn, row_idx, 3)

    def refresh_library_mappings_ui(self) -> None:
        while self._mappings_layout.count():
            item = self._mappings_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        mappings = self.app_state.user_settings.library_mappings
        if not mappings:
            empty_card = SurfaceCard()
            e_layout = QVBoxLayout(empty_card)
            e_layout.setContentsMargins(20, 36, 20, 36)
            lbl = QLabel("还没有已记住的目录对应关系。在「预览与整理」中点击一次「绑定并记住」后就会出现在这里。")
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setProperty("textRole", "secondary")
            lbl.setWordWrap(True)
            e_layout.addWidget(lbl)
            self._mappings_layout.addWidget(empty_card)
            return

        for lib_key, bucket in sorted(mappings.items()):
            card = SurfaceCard()
            c_layout = QVBoxLayout(card)
            c_layout.setContentsMargins(16, 14, 16, 14)
            c_layout.setSpacing(8)
            path_lbl = QLabel(lib_key)
            path_lbl.setFont(mono_font(9.0, bold=True))
            path_lbl.setWordWrap(True)
            c_layout.addWidget(path_lbl)

            grid = QGridLayout()
            grid.setHorizontalSpacing(10)
            grid.setVerticalSpacing(6)
            grid.setColumnStretch(1, 1)
            for row_idx, (cat, target_dir) in enumerate(sorted(bucket.items())):
                grid.addWidget(BadgeLabel(cat, "neutral"), row_idx, 0)
                t_lbl = QLabel(f"→   {target_dir}")
                t_lbl.setFont(ui_font(9.2, semibold=True))
                t_lbl.setProperty("textRole", "secondary")
                grid.addWidget(t_lbl, row_idx, 1)
                del_btn = set_button_role(QPushButton("删除"), "dangerGhost")
                del_btn.setFixedWidth(54)
                del_btn.clicked.connect(lambda _c=False, k=lib_key, c=cat: self._delete_library_mapping(k, c))
                grid.addWidget(del_btn, row_idx, 2)
            c_layout.addLayout(grid)
            self._mappings_layout.addWidget(card)

    def _delete_library_mapping(self, lib_key: str, category: str) -> None:
        if self.app_state.user_settings.remove_library_mapping(lib_key, category):
            self.app_state.user_settings.save(self.config.settings_path)
            self.refresh_library_mappings_ui()

    def _clear_all_library_mappings(self) -> None:
        if not self.app_state.user_settings.library_mappings:
            QMessageBox.information(self, "提示", "当前没有已记住的目录对应关系。")
            return
        ans = QMessageBox.question(self, "清空记忆", "确定清空所有已记住的目录对应关系吗？")
        if ans != QMessageBox.StandardButton.Yes:
            return
        self.app_state.user_settings.clear_library_mappings()
        self.app_state.user_settings.save(self.config.settings_path)
        self.refresh_library_mappings_ui()

    def _export_settings_json(self) -> None:
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            "备份 SmarTidy 设置",
            "smartidy_settings_backup.json",
            "设置备份文件 (*.json)",
        )
        if not chosen:
            return
        try:
            self.app_state.user_settings.save(Path(chosen))
            QMessageBox.information(self, "备份成功", f"设置已备份至：\n{chosen}")
        except OSError as exc:
            QMessageBox.critical(self, "备份失败", str(exc))

    def _import_settings_json(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "恢复 SmarTidy 设置",
            "",
            "设置备份文件 (*.json)",
        )
        if not chosen:
            return
        try:
            imported = UserSettings.import_from_file(Path(chosen))
        except ValueError as exc:
            QMessageBox.critical(self, "恢复失败", str(exc))
            return
        imported.save(self.config.settings_path)
        self.app_state.user_settings = imported
        self._sync_general_widgets(imported)
        self._on_settings_changed()
        self.refresh_rules_ui()
        self.refresh_library_mappings_ui()
        self.refresh_env_tab_ui()
        QMessageBox.information(self, "恢复成功", "设置已恢复并立即生效。")

    def _open_data_dir(self) -> None:
        if not open_in_file_manager(self.config.data_dir):
            QMessageBox.critical(self, "无法打开", f"文件夹不存在或无法打开：{self.config.data_dir}")
