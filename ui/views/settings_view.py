"""页面 4：规则与偏好设置视图（四标签重构：常规与安全 / 人群与规则 / 图书馆映射 / 配置与环境）。"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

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
from ui import theme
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
    build_page_header,
    build_surface_card,
    make_badge,
    open_in_file_manager,
)
from ui.state import AppState


class SettingsView(ctk.CTkFrame):
    """分标签页组织的规则、偏好、图书馆映射与配置备份视图。"""

    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        state: AppState,
        config: AppConfig,
        *,
        on_settings_changed: Callable[[], None],
        on_env_config_saved: Callable[[], None] | None = None,
        on_test_ai_connection: Callable[[AppConfig, Callable[[ConnectionTestResult], None]], None] | None = None,
        on_clear_ai_cache: Callable[[], int] | None = None,
        get_ai_cache_count: Callable[[], int] | None = None,
        env_path: Path | None = None,
    ) -> None:
        super().__init__(parent, fg_color="transparent")
        self.app_state = state
        self.config = config
        self._on_settings_changed = on_settings_changed
        self._on_env_config_saved = on_env_config_saved
        self._on_test_ai_connection = on_test_ai_connection
        self._on_clear_ai_cache = on_clear_ai_cache
        self._get_ai_cache_count = get_ai_cache_count
        self._env_path = env_path
        self._active_tab = "常规与安全"
        self._show_api_key = False

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        self._build_ui()

    def _build_ui(self) -> None:
        build_page_header(
            self,
            "规则与偏好设置",
            "按你的使用习惯自定义整理方式、安全选项、目录对应记忆与 AI 服务。",
        ).grid(row=0, column=0, sticky="ew", pady=(0, 12))

        self.tab_selector = ctk.CTkSegmentedButton(
            self,
            values=["常规与安全", "分类方案", "目录对应记忆", "AI 与高级设置"],
            command=self._on_tab_change,
            height=34,
            corner_radius=theme.RADIUS_BTN,
            font=ctk.CTkFont(size=12, weight="bold"),
            selected_color=theme.COLOR_PRIMARY,
            selected_hover_color=theme.COLOR_PRIMARY_HOVER,
        )
        self.tab_selector.set("常规与安全")
        self.tab_selector.grid(row=1, column=0, sticky="w", pady=(0, 12))

        self.tab_frames: dict[str, ctk.CTkScrollableFrame] = {
            "常规与安全": self._build_general_tab(),
            "分类方案": self._build_rules_tab(),
            "目录对应记忆": self._build_mappings_tab(),
            "AI 与高级设置": self._build_env_tab(),
        }
        self._show_tab("常规与安全")

    def _on_tab_change(self, value: str) -> None:
        self._show_tab(value)

    def _show_tab(self, name: str) -> None:
        self._active_tab = name
        for frame in self.tab_frames.values():
            frame.grid_forget()
        self.tab_frames[name].grid(row=2, column=0, sticky="nsew")
        if name == "目录对应记忆":
            self.refresh_library_mappings_ui()
        elif name == "AI 与高级设置":
            self.refresh_env_tab_ui()

    # =========================================================================
    # 标签 1：常规与安全
    # =========================================================================
    def _build_general_tab(self) -> ctk.CTkScrollableFrame:
        scroll = ctk.CTkScrollableFrame(self, fg_color="transparent")
        scroll.grid_columnconfigure(0, weight=1)

        settings = self.app_state.user_settings
        self.pref_appearance_var = ctk.StringVar(
            value=APPEARANCE_LABELS.get(settings.appearance_mode, APPEARANCE_LABELS["System"])
        )
        self.pref_mode_var = ctk.StringVar(
            value=ORGANIZE_MODE_LABELS.get(settings.default_organize_mode, ORGANIZE_MODE_LABELS["type"])
        )
        self.pref_preview_view_var = ctk.StringVar(
            value=PREVIEW_VIEW_LABELS.get(settings.default_preview_view, PREVIEW_VIEW_LABELS["list"])
        )
        self.pref_export_var = ctk.StringVar(
            value=EXPORT_FORMAT_LABELS.get(settings.auto_export_format, EXPORT_FORMAT_LABELS["markdown"])
        )
        self.pref_dup_policy_var = ctk.StringVar(
            value=DUPLICATE_KEEP_LABELS.get(settings.duplicate_keep_policy, DUPLICATE_KEEP_LABELS["oldest"])
        )
        self.pref_conflict_policy_var = ctk.StringVar(
            value=CONFLICT_POLICY_LABELS.get(settings.conflict_policy, CONFLICT_POLICY_LABELS["rename"])
        )
        self.pref_subdirs_var = ctk.BooleanVar(value=settings.include_subdirs)
        self.pref_dup_var = ctk.BooleanVar(value=settings.detect_duplicates)
        self.pref_dotfiles_var = ctk.BooleanVar(value=settings.include_dotfiles)
        self.pref_cleanup_var = ctk.BooleanVar(value=settings.cleanup_empty_source_dirs)
        self.pref_default_lib_var = ctk.BooleanVar(value=settings.default_library_mode)

        # ---- 卡片 1A：界面与默认行为 ----
        ui_card = build_surface_card(scroll)
        ui_card.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        ui_card.grid_columnconfigure(1, weight=1)
        ui_card.grid_columnconfigure(3, weight=1)

        ctk.CTkLabel(
            ui_card, text="界面与默认行为", font=ctk.CTkFont(size=14, weight="bold"), text_color=theme.COLOR_TEXT
        ).grid(row=0, column=0, columnspan=4, padx=16, pady=(14, 10), sticky="w")

        ctk.CTkLabel(ui_card, text="界面主题", font=ctk.CTkFont(size=12), text_color=theme.COLOR_TEXT_SECONDARY).grid(
            row=1, column=0, padx=(16, 8), pady=6, sticky="w"
        )
        ctk.CTkOptionMenu(
            ui_card,
            variable=self.pref_appearance_var,
            values=list(APPEARANCE_LABELS.values()),
            width=158,
            height=30,
            corner_radius=theme.RADIUS_BTN,
        ).grid(row=1, column=1, padx=4, pady=6, sticky="w")

        ctk.CTkLabel(
            ui_card, text="默认归档方式", font=ctk.CTkFont(size=12), text_color=theme.COLOR_TEXT_SECONDARY
        ).grid(row=1, column=2, padx=(16, 8), pady=6, sticky="w")
        ctk.CTkOptionMenu(
            ui_card,
            variable=self.pref_mode_var,
            values=list(ORGANIZE_MODE_LABELS.values()),
            width=168,
            height=30,
            corner_radius=theme.RADIUS_BTN,
        ).grid(row=1, column=3, padx=(4, 16), pady=6, sticky="w")

        ctk.CTkLabel(
            ui_card, text="默认预览视图", font=ctk.CTkFont(size=12), text_color=theme.COLOR_TEXT_SECONDARY
        ).grid(row=2, column=0, padx=(16, 8), pady=6, sticky="w")
        ctk.CTkOptionMenu(
            ui_card,
            variable=self.pref_preview_view_var,
            values=list(PREVIEW_VIEW_LABELS.values()),
            width=158,
            height=30,
            corner_radius=theme.RADIUS_BTN,
        ).grid(row=2, column=1, padx=4, pady=6, sticky="w")

        ctk.CTkLabel(
            ui_card, text="报告自动导出", font=ctk.CTkFont(size=12), text_color=theme.COLOR_TEXT_SECONDARY
        ).grid(row=2, column=2, padx=(16, 8), pady=6, sticky="w")
        ctk.CTkOptionMenu(
            ui_card,
            variable=self.pref_export_var,
            values=list(EXPORT_FORMAT_LABELS.values()),
            width=168,
            height=30,
            corner_radius=theme.RADIUS_BTN,
        ).grid(row=2, column=3, padx=(4, 16), pady=6, sticky="w")

        ctk.CTkCheckBox(
            ui_card,
            text="启动时默认勾选「按已有分类归档」",
            variable=self.pref_default_lib_var,
            corner_radius=theme.RADIUS_CHECKBOX,
            font=ctk.CTkFont(size=12),
        ).grid(row=3, column=0, columnspan=4, padx=16, pady=(6, 14), sticky="w")

        # ---- 卡片 1B：扫描与安全策略 ----
        safety_card = build_surface_card(scroll)
        safety_card.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        safety_card.grid_columnconfigure(1, weight=1)
        safety_card.grid_columnconfigure(3, weight=1)

        ctk.CTkLabel(
            safety_card, text="扫描与安全策略", font=ctk.CTkFont(size=14, weight="bold"), text_color=theme.COLOR_TEXT
        ).grid(row=0, column=0, columnspan=4, padx=16, pady=(14, 10), sticky="w")

        ctk.CTkLabel(
            safety_card, text="重复保留策略", font=ctk.CTkFont(size=12), text_color=theme.COLOR_TEXT_SECONDARY
        ).grid(row=1, column=0, padx=(16, 8), pady=6, sticky="w")
        ctk.CTkOptionMenu(
            safety_card,
            variable=self.pref_dup_policy_var,
            values=list(DUPLICATE_KEEP_LABELS.values()),
            width=158,
            height=30,
            corner_radius=theme.RADIUS_BTN,
        ).grid(row=1, column=1, padx=4, pady=6, sticky="w")

        ctk.CTkLabel(
            safety_card, text="同名冲突处理", font=ctk.CTkFont(size=12), text_color=theme.COLOR_TEXT_SECONDARY
        ).grid(row=1, column=2, padx=(16, 8), pady=6, sticky="w")
        ctk.CTkOptionMenu(
            safety_card,
            variable=self.pref_conflict_policy_var,
            values=list(CONFLICT_POLICY_LABELS.values()),
            width=184,
            height=30,
            corner_radius=theme.RADIUS_BTN,
        ).grid(row=1, column=3, padx=(4, 16), pady=6, sticky="w")

        ctk.CTkCheckBox(
            safety_card,
            text="扫描包含子文件夹",
            variable=self.pref_subdirs_var,
            corner_radius=theme.RADIUS_CHECKBOX,
            font=ctk.CTkFont(size=12),
        ).grid(row=2, column=0, columnspan=2, padx=16, pady=6, sticky="w")
        ctk.CTkCheckBox(
            safety_card,
            text="自动检测重复文件",
            variable=self.pref_dup_var,
            corner_radius=theme.RADIUS_CHECKBOX,
            font=ctk.CTkFont(size=12),
        ).grid(row=2, column=2, columnspan=2, padx=16, pady=6, sticky="w")

        ctk.CTkCheckBox(
            safety_card,
            text="包含以“.”开头的隐藏配置文件（如 .gitignore）",
            variable=self.pref_dotfiles_var,
            corner_radius=theme.RADIUS_CHECKBOX,
            font=ctk.CTkFont(size=12),
        ).grid(row=3, column=0, columnspan=2, padx=16, pady=6, sticky="w")
        ctk.CTkCheckBox(
            safety_card,
            text="整理后自动删除变空的原文件夹（默认关闭）",
            variable=self.pref_cleanup_var,
            corner_radius=theme.RADIUS_CHECKBOX,
            font=ctk.CTkFont(size=12),
        ).grid(row=3, column=2, columnspan=2, padx=16, pady=6, sticky="w")

        # 自定义忽略目录
        ctk.CTkLabel(
            safety_card,
            text="扫描时跳过以下文件夹（空格或逗号分隔）：",
            font=ctk.CTkFont(size=12),
            text_color=theme.COLOR_TEXT_SECONDARY,
        ).grid(row=4, column=0, columnspan=4, padx=16, pady=(10, 4), sticky="w")
        self.pref_excluded_entry = ctk.CTkEntry(
            safety_card,
            height=32,
            corner_radius=theme.RADIUS_INPUT,
            placeholder_text="例如：重要备份 个人隐私 归档项目（扫描时会自动跳过）",
        )
        self.pref_excluded_entry.grid(row=5, column=0, columnspan=4, padx=16, pady=(0, 4), sticky="ew")
        if settings.custom_excluded_dirs:
            self.pref_excluded_entry.insert(0, " ".join(settings.custom_excluded_dirs))

        builtin_str = "、".join(sorted(DEFAULT_EXCLUDED_DIRS))
        ctk.CTkLabel(
            safety_card,
            text=f"系统默认跳过的技术文件夹：{builtin_str}",
            font=ctk.CTkFont(size=11),
            text_color=theme.COLOR_TEXT_MUTED,
        ).grid(row=6, column=0, columnspan=4, padx=16, pady=(0, 12), sticky="w")

        btn_row = ctk.CTkFrame(scroll, fg_color="transparent")
        btn_row.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        ctk.CTkButton(
            btn_row,
            text="保存设置",
            width=120,
            height=34,
            corner_radius=theme.RADIUS_BTN,
            fg_color=theme.COLOR_PRIMARY,
            hover_color=theme.COLOR_PRIMARY_HOVER,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._save_general_settings,
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            btn_row,
            text="恢复默认设置",
            width=112,
            height=34,
            corner_radius=theme.RADIUS_BTN,
            fg_color=theme.COLOR_SURFACE_MUTED,
            hover_color=theme.COLOR_BORDER,
            text_color=theme.COLOR_TEXT,
            command=self._reset_all_settings,
        ).pack(side="left")

        return scroll

    # =========================================================================
    # 标签 2：人群与规则
    # =========================================================================
    def _build_rules_tab(self) -> ctk.CTkScrollableFrame:
        scroll = ctk.CTkScrollableFrame(self, fg_color="transparent")
        scroll.grid_columnconfigure(0, weight=1)

        profile_card = build_surface_card(scroll)
        profile_card.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        profile_card.grid_columnconfigure(0, weight=1)

        p_head = ctk.CTkFrame(profile_card, fg_color="transparent")
        p_head.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 8))
        ctk.CTkLabel(
            p_head, text="常用场景分类预设", font=ctk.CTkFont(size=14, weight="bold"), text_color=theme.COLOR_TEXT
        ).pack(side="left")
        ctk.CTkButton(
            p_head,
            text="复制当前方案并自定义 →",
            height=28,
            corner_radius=theme.RADIUS_BADGE,
            fg_color=theme.NAV_ACTIVE_BG,
            hover_color=theme.COLOR_BORDER,
            text_color=theme.NAV_ACTIVE_FG,
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._copy_profile_to_custom,
        ).pack(side="right")

        profile_grid = ctk.CTkFrame(profile_card, fg_color="transparent")
        profile_grid.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 6))
        self.profile_buttons: dict[str, ctk.CTkButton] = {}
        for idx, (pkey, pdata) in enumerate(RULE_PROFILES.items()):
            r, c = divmod(idx, 3)
            profile_grid.grid_columnconfigure(c, weight=1)
            btn = ctk.CTkButton(
                profile_grid,
                text=str(pdata["label"]),
                height=34,
                corner_radius=theme.RADIUS_BTN,
                font=ctk.CTkFont(size=12, weight="bold"),
                border_width=1,
                border_color=theme.COLOR_BORDER,
                command=lambda k=pkey: self._select_rule_profile(k),
            )
            btn.grid(row=r, column=c, padx=4, pady=4, sticky="ew")
            self.profile_buttons[pkey] = btn

        self.profile_desc_label = ctk.CTkLabel(
            profile_card,
            text="",
            anchor="w",
            font=ctk.CTkFont(size=12),
            text_color=theme.COLOR_TEXT_SECONDARY,
        )
        self.profile_desc_label.grid(row=2, column=0, padx=18, pady=(2, 12), sticky="w")

        rules_card = build_surface_card(scroll)
        rules_card.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        rules_card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            rules_card,
            text="当前分类规则与自定义编辑",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=theme.COLOR_TEXT,
        ).grid(row=0, column=0, padx=16, pady=(14, 8), sticky="w")

        editor = ctk.CTkFrame(rules_card, fg_color=theme.COLOR_SURFACE_MUTED, corner_radius=theme.RADIUS_ROW)
        editor.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 10))
        editor.grid_columnconfigure(1, weight=1)

        self.custom_cat_entry = ctk.CTkEntry(
            editor, width=140, height=32, corner_radius=theme.RADIUS_INPUT, placeholder_text="分类名，如：发票"
        )
        self.custom_cat_entry.grid(row=0, column=0, padx=(10, 6), pady=10)
        self.custom_ext_entry = ctk.CTkEntry(
            editor,
            height=32,
            corner_radius=theme.RADIUS_INPUT,
            placeholder_text="文件后缀（空格或逗号分隔），如：pdf ofd xlsx",
        )
        self.custom_ext_entry.grid(row=0, column=1, padx=4, pady=10, sticky="ew")
        ctk.CTkButton(
            editor,
            text="添加 / 更新",
            width=96,
            height=32,
            corner_radius=theme.RADIUS_BADGE,
            fg_color=theme.COLOR_PRIMARY,
            hover_color=theme.COLOR_PRIMARY_HOVER,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._add_or_update_custom_rule,
        ).grid(row=0, column=2, padx=(6, 10), pady=10)

        self.rules_list_frame = ctk.CTkFrame(rules_card, fg_color="transparent")
        self.rules_list_frame.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 14))
        self.rules_list_frame.grid_columnconfigure(1, weight=1)

        self.refresh_rules_ui()
        return scroll

    # =========================================================================
    # 标签 3：图书馆映射记忆管理
    # =========================================================================
    def _build_mappings_tab(self) -> ctk.CTkScrollableFrame:
        scroll = ctk.CTkScrollableFrame(self, fg_color="transparent")
        scroll.grid_columnconfigure(0, weight=1)

        head = ctk.CTkFrame(scroll, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        head.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            head,
            text="在「预览与整理」中记住的“分类 → 文件夹”对应关系会保存在这里，下次整理同一文件夹时自动生效。",
            anchor="w",
            font=ctk.CTkFont(size=12),
            text_color=theme.COLOR_TEXT_SECONDARY,
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkButton(
            head,
            text="清空全部记忆",
            width=108,
            height=30,
            corner_radius=theme.RADIUS_BADGE,
            fg_color=theme.BADGE_ERROR_BG,
            hover_color=theme.COLOR_BORDER,
            text_color=theme.BADGE_ERROR_FG,
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._clear_all_library_mappings,
        ).grid(row=0, column=1, sticky="e", padx=(8, 0))

        self.mappings_container = ctk.CTkFrame(scroll, fg_color="transparent")
        self.mappings_container.grid(row=1, column=0, sticky="ew")
        self.mappings_container.grid_columnconfigure(0, weight=1)

        self.refresh_library_mappings_ui()
        return scroll

    # =========================================================================
    # 标签 4：AI 环境配置、连接测试与配置备份
    # =========================================================================
    def _build_env_tab(self) -> ctk.CTkScrollableFrame:
        scroll = ctk.CTkScrollableFrame(self, fg_color="transparent")
        scroll.grid_columnconfigure(0, weight=1)

        settings = self.app_state.user_settings
        self.env_mock_var = ctk.BooleanVar(value=self.config.mock_mode)
        self.env_ai_scope_var = ctk.StringVar(
            value=AI_SCOPE_LABELS.get(settings.ai_scope, AI_SCOPE_LABELS["smart"])
        )
        self.env_cache_var = ctk.BooleanVar(value=settings.ai_enable_cache)

        # ---- 卡片 4A：AI 服务连接与智能整理（保存即生效）----
        env_card = build_surface_card(scroll)
        env_card.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        env_card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            env_card,
            text="AI 服务连接与智能整理（保存后立即生效）",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=theme.COLOR_TEXT,
        ).grid(row=0, column=0, columnspan=3, padx=16, pady=(14, 8), sticky="w")

        ctk.CTkCheckBox(
            env_card,
            text="仅在本地运行（不联网，内置基础智能识别）",
            variable=self.env_mock_var,
            corner_radius=theme.RADIUS_CHECKBOX,
            font=ctk.CTkFont(size=12),
        ).grid(row=1, column=0, columnspan=3, padx=16, pady=(0, 8), sticky="w")

        ctk.CTkLabel(
            env_card, text="API 密钥 (Key)", font=ctk.CTkFont(size=12), text_color=theme.COLOR_TEXT_SECONDARY
        ).grid(row=2, column=0, padx=(16, 10), pady=5, sticky="w")
        self.env_key_entry = ctk.CTkEntry(
            env_card,
            height=32,
            corner_radius=theme.RADIUS_INPUT,
            show="•",
            placeholder_text="填写 AI 服务商提供的 API Key（支持 DeepSeek / OpenAI / 通义等兼容接口）",
        )
        self.env_key_entry.grid(row=2, column=1, padx=4, pady=5, sticky="ew")
        if self.config.ai_api_key:
            self.env_key_entry.insert(0, self.config.ai_api_key)
        self.env_key_toggle_btn = ctk.CTkButton(
            env_card,
            text="显示",
            width=58,
            height=30,
            corner_radius=theme.RADIUS_BADGE,
            fg_color=theme.COLOR_SURFACE_MUTED,
            hover_color=theme.COLOR_BORDER,
            text_color=theme.COLOR_TEXT,
            font=ctk.CTkFont(size=11),
            command=self._toggle_api_key_visibility,
        )
        self.env_key_toggle_btn.grid(row=2, column=2, padx=(4, 16), pady=5)

        ctk.CTkLabel(
            env_card, text="服务地址 (Base URL)", font=ctk.CTkFont(size=12), text_color=theme.COLOR_TEXT_SECONDARY
        ).grid(row=3, column=0, padx=(16, 10), pady=5, sticky="w")
        self.env_url_entry = ctk.CTkEntry(
            env_card,
            height=32,
            corner_radius=theme.RADIUS_INPUT,
            placeholder_text="https://api.deepseek.com",
        )
        self.env_url_entry.grid(row=3, column=1, columnspan=2, padx=(4, 16), pady=5, sticky="ew")
        self.env_url_entry.insert(0, self.config.ai_base_url)

        ctk.CTkLabel(
            env_card, text="模型名称", font=ctk.CTkFont(size=12), text_color=theme.COLOR_TEXT_SECONDARY
        ).grid(row=4, column=0, padx=(16, 10), pady=5, sticky="w")
        self.env_model_entry = ctk.CTkEntry(
            env_card,
            height=32,
            corner_radius=theme.RADIUS_INPUT,
            placeholder_text="deepseek-v4-flash",
        )
        self.env_model_entry.grid(row=4, column=1, columnspan=2, padx=(4, 16), pady=5, sticky="ew")
        self.env_model_entry.insert(0, self.config.ai_model)

        tune_row = ctk.CTkFrame(env_card, fg_color="transparent")
        tune_row.grid(row=5, column=0, columnspan=3, sticky="ew", padx=16, pady=(8, 6))

        ctk.CTkLabel(
            tune_row, text="超时(秒)", font=ctk.CTkFont(size=12), text_color=theme.COLOR_TEXT_SECONDARY
        ).pack(side="left", padx=(0, 6))
        self.env_timeout_entry = ctk.CTkEntry(
            tune_row, width=68, height=30, corner_radius=theme.RADIUS_INPUT
        )
        self.env_timeout_entry.pack(side="left", padx=(0, 14))
        t_val = self.config.ai_timeout_seconds
        self.env_timeout_entry.insert(0, str(int(t_val)) if float(t_val).is_integer() else f"{t_val:g}")

        ctk.CTkLabel(
            tune_row, text="把握度提醒线", font=ctk.CTkFont(size=12), text_color=theme.COLOR_TEXT_SECONDARY
        ).pack(side="left", padx=(0, 6))
        self.env_threshold_entry = ctk.CTkEntry(
            tune_row, width=68, height=30, corner_radius=theme.RADIUS_INPUT
        )
        self.env_threshold_entry.pack(side="left", padx=(0, 14))
        self.env_threshold_entry.insert(0, f"{settings.ai_confidence_threshold:.2f}")

        ctk.CTkLabel(
            tune_row, text="默认 AI 策略", font=ctk.CTkFont(size=12), text_color=theme.COLOR_TEXT_SECONDARY
        ).pack(side="left", padx=(0, 6))
        ctk.CTkOptionMenu(
            tune_row,
            variable=self.env_ai_scope_var,
            values=list(AI_SCOPE_LABELS.values()),
            width=216,
            height=30,
            corner_radius=theme.RADIUS_BTN,
        ).pack(side="left", padx=(0, 14))

        ctk.CTkCheckBox(
            tune_row,
            text="启用本地识别缓存",
            variable=self.env_cache_var,
            corner_radius=theme.RADIUS_CHECKBOX,
            font=ctk.CTkFont(size=12),
        ).pack(side="left")

        act_row = ctk.CTkFrame(env_card, fg_color="transparent")
        act_row.grid(row=6, column=0, columnspan=3, sticky="w", padx=16, pady=(6, 4))
        ctk.CTkButton(
            act_row,
            text="保存 AI 设置",
            width=124,
            height=34,
            corner_radius=theme.RADIUS_BTN,
            fg_color=theme.COLOR_PRIMARY,
            hover_color=theme.COLOR_PRIMARY_HOVER,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._save_env_settings,
        ).pack(side="left", padx=(0, 8))

        self.test_conn_btn = ctk.CTkButton(
            act_row,
            text="测试连接",
            width=96,
            height=34,
            corner_radius=theme.RADIUS_BTN,
            fg_color=theme.NAV_ACTIVE_BG,
            hover_color=theme.COLOR_BORDER,
            text_color=theme.NAV_ACTIVE_FG,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._trigger_test_connection,
        )
        self.test_conn_btn.pack(side="left", padx=(0, 8))

        self.clear_cache_btn = ctk.CTkButton(
            act_row,
            text="清除识别缓存",
            width=108,
            height=34,
            corner_radius=theme.RADIUS_BTN,
            fg_color=theme.BADGE_ERROR_BG,
            hover_color=theme.COLOR_BORDER,
            text_color=theme.BADGE_ERROR_FG,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._trigger_clear_ai_cache,
        )
        self.clear_cache_btn.pack(side="left", padx=(0, 10))

        self.cache_count_label = ctk.CTkLabel(
            act_row,
            text="当前缓存：0 条",
            font=ctk.CTkFont(size=12),
            text_color=theme.COLOR_TEXT_SECONDARY,
        )
        self.cache_count_label.pack(side="left")

        self.conn_status_label = ctk.CTkLabel(
            env_card,
            text="",
            anchor="w",
            font=ctk.CTkFont(size=12),
            text_color=theme.COLOR_TEXT_SECONDARY,
        )
        self.conn_status_label.grid(row=7, column=0, columnspan=3, padx=16, pady=(2, 2), sticky="w")

        ctk.CTkLabel(
            env_card,
            text="隐私承诺：仅发送文件名和文件夹名用于判断归类，绝不读取或上传任何文件内容；密钥仅保存在本机。",
            font=ctk.CTkFont(size=11),
            text_color=theme.COLOR_TEXT_MUTED,
        ).grid(row=8, column=0, columnspan=3, padx=16, pady=(2, 14), sticky="w")

        # ---- 卡片 4B：备份设置与本地数据 ----
        backup_card = build_surface_card(scroll)
        backup_card.grid(row=1, column=0, sticky="ew")
        backup_card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            backup_card,
            text="备份设置与本地数据",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=theme.COLOR_TEXT,
        ).grid(row=0, column=0, columnspan=2, padx=16, pady=(14, 6), sticky="w")
        ctk.CTkLabel(
            backup_card,
            text="可将你的分类方案、跳过文件夹、目录对应记忆和偏好设置导出为备份文件，方便迁移到新电脑。",
            font=ctk.CTkFont(size=12),
            text_color=theme.COLOR_TEXT_SECONDARY,
        ).grid(row=1, column=0, columnspan=2, padx=16, pady=(0, 10), sticky="w")

        b_row = ctk.CTkFrame(backup_card, fg_color="transparent")
        b_row.grid(row=2, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 10))
        ctk.CTkButton(
            b_row,
            text="备份我的设置",
            width=120,
            height=32,
            corner_radius=theme.RADIUS_BTN,
            fg_color=theme.COLOR_PRIMARY,
            hover_color=theme.COLOR_PRIMARY_HOVER,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._export_settings_json,
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            b_row,
            text="恢复备份设置",
            width=120,
            height=32,
            corner_radius=theme.RADIUS_BTN,
            fg_color=theme.NAV_ACTIVE_BG,
            hover_color=theme.COLOR_BORDER,
            text_color=theme.NAV_ACTIVE_FG,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._import_settings_json,
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            b_row,
            text="打开数据文件夹",
            width=124,
            height=32,
            corner_radius=theme.RADIUS_BTN,
            fg_color=theme.COLOR_SURFACE_MUTED,
            hover_color=theme.COLOR_BORDER,
            text_color=theme.COLOR_TEXT,
            command=self._open_data_dir,
        ).pack(side="left")

        path_rows = [
            ("历史记录文件", str(self.config.db_path)),
            ("偏好设置文件", str(self.config.settings_path)),
        ]
        for idx, (label, val) in enumerate(path_rows, start=3):
            ctk.CTkLabel(
                backup_card, text=label, font=ctk.CTkFont(size=12), text_color=theme.COLOR_TEXT_SECONDARY
            ).grid(row=idx, column=0, padx=(16, 10), pady=3, sticky="w")
            ctk.CTkLabel(
                backup_card, text=val, font=ctk.CTkFont(size=12, weight="bold"), text_color=theme.COLOR_TEXT
            ).grid(row=idx, column=1, padx=(4, 16), pady=3, sticky="w")
        ctk.CTkFrame(backup_card, height=10, fg_color="transparent").grid(row=5, column=0)

        self.refresh_env_tab_ui()
        return scroll

    def _toggle_api_key_visibility(self) -> None:
        self._show_api_key = not self._show_api_key
        self.env_key_entry.configure(show="" if self._show_api_key else "•")
        self.env_key_toggle_btn.configure(text="隐藏" if self._show_api_key else "显示")

    def refresh_env_tab_ui(self) -> None:
        """刷新缓存条数与 AI 偏好控件显示。"""
        count = self._get_ai_cache_count() if self._get_ai_cache_count is not None else 0
        self.cache_count_label.configure(text=f"当前缓存：{count} 条")
        settings = self.app_state.user_settings
        self.env_ai_scope_var.set(AI_SCOPE_LABELS.get(settings.ai_scope, AI_SCOPE_LABELS["smart"]))
        self.env_cache_var.set(settings.ai_enable_cache)
        self.env_threshold_entry.delete(0, "end")
        self.env_threshold_entry.insert(0, f"{settings.ai_confidence_threshold:.2f}")

    def _save_env_settings(self) -> None:
        raw_timeout = self.env_timeout_entry.get().strip()
        try:
            timeout = float(raw_timeout)
        except ValueError:
            messagebox.showerror("参数无效", "请求超时必须是大于 0 的数字（单位：秒）。")
            return
        if timeout <= 0:
            messagebox.showerror("参数无效", "请求超时必须大于 0。")
            return

        raw_threshold = self.env_threshold_entry.get().strip()
        try:
            threshold = float(raw_threshold)
        except ValueError:
            messagebox.showerror("参数无效", "把握度提醒线必须是 0.30 到 0.95 之间的数字。")
            return
        if not (0.3 <= threshold <= 0.95):
            messagebox.showerror("参数无效", "把握度提醒线需在 0.30 ~ 0.95 之间。")
            return

        save_env_config(
            mock_mode=bool(self.env_mock_var.get()),
            ai_api_key=self.env_key_entry.get(),
            ai_base_url=self.env_url_entry.get(),
            ai_model=self.env_model_entry.get(),
            ai_timeout_seconds=timeout,
            env_path=self._env_path,
            config=self.config,
        )

        settings = self.app_state.user_settings
        settings.ai_scope = AI_LABEL_TO_SCOPE.get(self.env_ai_scope_var.get(), "smart")  # type: ignore[assignment]
        settings.ai_confidence_threshold = round(threshold, 2)
        settings.ai_enable_cache = bool(self.env_cache_var.get())
        settings.save(self.config.settings_path)

        if self._on_env_config_saved is not None:
            self._on_env_config_saved()
        self._on_settings_changed()
        self.conn_status_label.configure(
            text="已保存并立即生效（无需重启软件）。",
            text_color=theme.BADGE_MATCH_FG,
        )
        messagebox.showinfo("已保存", "AI 设置已保存并立即生效。")

    def _trigger_test_connection(self) -> None:
        if self._on_test_ai_connection is None:
            return
        raw_timeout = self.env_timeout_entry.get().strip()
        try:
            timeout = float(raw_timeout)
        except ValueError:
            timeout = 15.0
        probe_cfg = AppConfig(
            mock_mode=False,
            ai_api_key=self.env_key_entry.get().strip(),
            ai_base_url=self.env_url_entry.get().strip() or "https://api.deepseek.com",
            ai_model=self.env_model_entry.get().strip() or "deepseek-v4-flash",
            ai_timeout_seconds=timeout if timeout > 0 else 15.0,
            data_dir=self.config.data_dir,
        )
        self.test_conn_btn.configure(state="disabled", text="测试中...")
        self.conn_status_label.configure(
            text="正在测试 AI 连接，请稍候...",
            text_color=theme.COLOR_TEXT_SECONDARY,
        )

        def on_done(result: ConnectionTestResult) -> None:
            if not self.winfo_exists():
                return
            self.test_conn_btn.configure(state="normal", text="测试连接")
            color = theme.BADGE_MATCH_FG if result.ok else theme.BADGE_ERROR_FG
            self.conn_status_label.configure(text=result.message, text_color=color)

        self._on_test_ai_connection(probe_cfg, on_done)

    def _trigger_clear_ai_cache(self) -> None:
        if self._on_clear_ai_cache is None:
            return
        if not messagebox.askyesno(
            "清除识别缓存",
            "确定清除本地保存的 AI 识别缓存吗？\n（不会影响任何历史整理记录和你的文件）",
        ):
            return
        cleared = self._on_clear_ai_cache()
        self.refresh_env_tab_ui()
        messagebox.showinfo("已清除", f"已清除 {cleared} 条 AI 识别缓存。")

    # =========================================================================
    # 同步与交互逻辑
    # =========================================================================
    def sync_appearance_var(self, mode: str) -> None:
        self.pref_appearance_var.set(APPEARANCE_LABELS.get(mode, APPEARANCE_LABELS["System"]))

    def _sync_general_widgets(self, settings: UserSettings) -> None:
        self.pref_appearance_var.set(APPEARANCE_LABELS.get(settings.appearance_mode, APPEARANCE_LABELS["System"]))
        self.pref_mode_var.set(ORGANIZE_MODE_LABELS.get(settings.default_organize_mode, ORGANIZE_MODE_LABELS["type"]))
        self.pref_preview_view_var.set(PREVIEW_VIEW_LABELS.get(settings.default_preview_view, PREVIEW_VIEW_LABELS["list"]))
        self.pref_export_var.set(EXPORT_FORMAT_LABELS.get(settings.auto_export_format, EXPORT_FORMAT_LABELS["markdown"]))
        self.pref_dup_policy_var.set(DUPLICATE_KEEP_LABELS.get(settings.duplicate_keep_policy, DUPLICATE_KEEP_LABELS["oldest"]))
        self.pref_conflict_policy_var.set(
            CONFLICT_POLICY_LABELS.get(settings.conflict_policy, CONFLICT_POLICY_LABELS["rename"])
        )
        self.pref_subdirs_var.set(settings.include_subdirs)
        self.pref_dup_var.set(settings.detect_duplicates)
        self.pref_dotfiles_var.set(settings.include_dotfiles)
        self.pref_cleanup_var.set(settings.cleanup_empty_source_dirs)
        self.pref_default_lib_var.set(settings.default_library_mode)
        self.pref_excluded_entry.delete(0, "end")
        if settings.custom_excluded_dirs:
            self.pref_excluded_entry.insert(0, " ".join(settings.custom_excluded_dirs))

    def _save_general_settings(self) -> None:
        settings = self.app_state.user_settings
        settings.appearance_mode = APPEARANCE_LABEL_TO_MODE.get(  # type: ignore[assignment]
            self.pref_appearance_var.get(), "System"
        )
        settings.default_organize_mode = ORGANIZE_LABEL_TO_MODE.get(  # type: ignore[assignment]
            self.pref_mode_var.get(), "type"
        )
        settings.default_preview_view = PREVIEW_LABEL_TO_VIEW.get(  # type: ignore[assignment]
            self.pref_preview_view_var.get(), "list"
        )
        settings.auto_export_format = EXPORT_LABEL_TO_FORMAT.get(  # type: ignore[assignment]
            self.pref_export_var.get(), "markdown"
        )
        settings.duplicate_keep_policy = DUPLICATE_LABEL_TO_KEEP.get(  # type: ignore[assignment]
            self.pref_dup_policy_var.get(), "oldest"
        )
        settings.conflict_policy = CONFLICT_LABEL_TO_POLICY.get(  # type: ignore[assignment]
            self.pref_conflict_policy_var.get(), "rename"
        )
        settings.include_subdirs = bool(self.pref_subdirs_var.get())
        settings.detect_duplicates = bool(self.pref_dup_var.get())
        settings.include_dotfiles = bool(self.pref_dotfiles_var.get())
        settings.cleanup_empty_source_dirs = bool(self.pref_cleanup_var.get())
        settings.default_library_mode = bool(self.pref_default_lib_var.get())
        settings.custom_excluded_dirs = parse_excluded_dirs(self.pref_excluded_entry.get())
        settings.save(self.config.settings_path)
        self._on_settings_changed()
        messagebox.showinfo("已保存", "常规与安全设置已保存。")

    def _reset_all_settings(self) -> None:
        if not messagebox.askyesno(
            "恢复默认",
            "确定将常规设置、跳过文件夹、自定义分类规则和目录对应记忆恢复为默认值吗？",
        ):
            return
        fresh = UserSettings()
        fresh.save(self.config.settings_path)
        self.app_state.user_settings = fresh
        self._sync_general_widgets(fresh)
        self._on_settings_changed()
        self.refresh_rules_ui()
        self.refresh_library_mappings_ui()
        self.refresh_env_tab_ui()
        messagebox.showinfo("已恢复", "已恢复为默认设置。")

    def _select_rule_profile(self, profile_key: str) -> None:
        self.app_state.user_settings.active_profile = profile_key  # type: ignore[assignment]
        self.app_state.user_settings.save(self.config.settings_path)
        self.refresh_rules_ui()

    def _copy_profile_to_custom(self) -> None:
        base_key = self.app_state.user_settings.active_profile
        if base_key == "custom":
            messagebox.showinfo("提示", "当前已在自定义方案模式，可直接编辑下方规则。")
            return
        self.app_state.user_settings.custom_categories = clone_profile_categories(base_key)
        self.app_state.user_settings.active_profile = "custom"
        self.app_state.user_settings.save(self.config.settings_path)
        self.refresh_rules_ui()
        messagebox.showinfo("已复制", f"已将「{RULE_PROFILES[base_key]['label']}」复制到自定义区，你可以自由增删修改。")

    def _add_or_update_custom_rule(self) -> None:
        cat_name = self.custom_cat_entry.get().strip()
        raw_exts = self.custom_ext_entry.get().strip()
        exts = parse_extensions(raw_exts)
        if not exts:
            messagebox.showwarning("提示", "请输入至少一个有效文件后缀（例如：pdf docx 或 .jpg）。")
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
            messagebox.showerror("分类名称无效", str(exc))
            return

        settings.custom_categories = target_map
        settings.active_profile = "custom"
        settings.save(self.config.settings_path)
        self.custom_cat_entry.delete(0, "end")
        self.custom_ext_entry.delete(0, "end")
        self.refresh_rules_ui()

        if migrated:
            detail = "、".join(f"{ext}（原属「{old}」）" for ext, old in migrated)
            messagebox.showinfo(
                "规则已更新（已自动去重）",
                f"已将以下文件后缀归入「{cat_name}」，确保新规则生效：\n{detail}",
            )

    def _load_rule_into_editor(self, cat_name: str, exts: tuple[str, ...]) -> None:
        self.custom_cat_entry.delete(0, "end")
        self.custom_cat_entry.insert(0, cat_name)
        self.custom_ext_entry.delete(0, "end")
        self.custom_ext_entry.insert(0, " ".join(exts))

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
            if key == active_key:
                btn.configure(
                    fg_color=theme.NAV_ACTIVE_BG, text_color=theme.NAV_ACTIVE_FG, border_color=theme.COLOR_PRIMARY
                )
            else:
                btn.configure(
                    fg_color=theme.COLOR_SURFACE_MUTED,
                    text_color=theme.COLOR_TEXT_SECONDARY,
                    border_color=theme.COLOR_BORDER,
                )

        profile = RULE_PROFILES[active_key]
        self.profile_desc_label.configure(text=f"当前方案：{profile['label']} — {profile['description']}")

        for w in self.rules_list_frame.winfo_children():
            w.destroy()

        active_categories = self.app_state.user_settings.get_active_categories()
        for row_idx, (cat, exts) in enumerate(active_categories.items()):
            make_badge(self.rules_list_frame, cat, theme.BADGE_NEUTRAL_BG, theme.BADGE_NEUTRAL_FG).grid(
                row=row_idx, column=0, padx=(0, 8), pady=4, sticky="w"
            )
            ctk.CTkLabel(
                self.rules_list_frame,
                text="  ".join(exts),
                font=ctk.CTkFont(size=12),
                text_color=theme.COLOR_TEXT_SECONDARY,
                anchor="w",
            ).grid(row=row_idx, column=1, padx=4, pady=4, sticky="w")
            ctk.CTkButton(
                self.rules_list_frame,
                text="编辑",
                width=48,
                height=26,
                corner_radius=theme.RADIUS_BADGE,
                fg_color="transparent",
                hover_color=theme.COLOR_SURFACE_MUTED,
                text_color=theme.NAV_ACTIVE_FG,
                font=ctk.CTkFont(size=11),
                command=lambda c=cat, e=exts: self._load_rule_into_editor(c, e),
            ).grid(row=row_idx, column=2, padx=(4, 2), pady=4)
            ctk.CTkButton(
                self.rules_list_frame,
                text="删除",
                width=48,
                height=26,
                corner_radius=theme.RADIUS_BADGE,
                fg_color="transparent",
                hover_color=theme.BADGE_ERROR_BG,
                text_color=theme.BADGE_ERROR_FG,
                font=ctk.CTkFont(size=11),
                command=lambda c=cat: self._delete_custom_rule(c),
            ).grid(row=row_idx, column=3, padx=(2, 0), pady=4)

    def refresh_library_mappings_ui(self) -> None:
        """刷新已记住的图书馆目录映射管理列表。"""
        for w in self.mappings_container.winfo_children():
            w.destroy()

        mappings = self.app_state.user_settings.library_mappings
        if not mappings:
            empty = build_surface_card(self.mappings_container)
            empty.grid(row=0, column=0, sticky="ew")
            ctk.CTkLabel(
                empty,
                text="还没有已记住的目录对应关系。在「预览与整理」中点击一次「绑定并记住」后就会出现在这里。",
                font=ctk.CTkFont(size=13),
                text_color=theme.COLOR_TEXT_SECONDARY,
            ).pack(padx=16, pady=32)
            return

        for card_idx, (lib_key, bucket) in enumerate(sorted(mappings.items())):
            card = build_surface_card(self.mappings_container)
            card.grid(row=card_idx, column=0, sticky="ew", pady=(0, 10))
            card.grid_columnconfigure(1, weight=1)

            ctk.CTkLabel(
                card,
                text=f"📁  {lib_key}",
                anchor="w",
                font=ctk.CTkFont(size=12, weight="bold"),
                text_color=theme.COLOR_TEXT,
            ).grid(row=0, column=0, columnspan=3, padx=16, pady=(12, 6), sticky="w")

            for row_idx, (cat, target_dir) in enumerate(sorted(bucket.items()), start=1):
                make_badge(card, cat, theme.BADGE_NEUTRAL_BG, theme.BADGE_NEUTRAL_FG).grid(
                    row=row_idx, column=0, padx=(16, 6), pady=4, sticky="w"
                )
                ctk.CTkLabel(
                    card,
                    text=f"→   {target_dir}",
                    anchor="w",
                    font=ctk.CTkFont(size=12, weight="bold"),
                    text_color=theme.COLOR_TEXT_SECONDARY,
                ).grid(row=row_idx, column=1, padx=4, pady=4, sticky="w")
                ctk.CTkButton(
                    card,
                    text="删除",
                    width=52,
                    height=26,
                    corner_radius=theme.RADIUS_BADGE,
                    fg_color="transparent",
                    hover_color=theme.BADGE_ERROR_BG,
                    text_color=theme.BADGE_ERROR_FG,
                    font=ctk.CTkFont(size=11),
                    command=lambda k=lib_key, c=cat: self._delete_library_mapping(k, c),
                ).grid(row=row_idx, column=2, padx=(4, 16), pady=4, sticky="e")

            ctk.CTkFrame(card, height=8, fg_color="transparent").grid(row=len(bucket) + 1, column=0)

    def _delete_library_mapping(self, lib_key: str, category: str) -> None:
        if self.app_state.user_settings.remove_library_mapping(lib_key, category):
            self.app_state.user_settings.save(self.config.settings_path)
            self.refresh_library_mappings_ui()

    def _clear_all_library_mappings(self) -> None:
        if not self.app_state.user_settings.library_mappings:
            messagebox.showinfo("提示", "当前没有已记住的目录对应关系。")
            return
        if not messagebox.askyesno("清空记忆", "确定清空所有已记住的目录对应关系吗？"):
            return
        self.app_state.user_settings.clear_library_mappings()
        self.app_state.user_settings.save(self.config.settings_path)
        self.refresh_library_mappings_ui()

    def _export_settings_json(self) -> None:
        chosen = filedialog.asksaveasfilename(
            title="备份 SmarTidy 设置",
            defaultextension=".json",
            initialfile="smartidy_settings_backup.json",
            filetypes=[("设置备份文件", "*.json")],
        )
        if not chosen:
            return
        try:
            self.app_state.user_settings.save(Path(chosen))
            messagebox.showinfo("备份成功", f"设置已备份至：\n{chosen}")
        except OSError as exc:
            messagebox.showerror("备份失败", str(exc))

    def _import_settings_json(self) -> None:
        chosen = filedialog.askopenfilename(
            title="恢复 SmarTidy 设置",
            filetypes=[("设置备份文件", "*.json")],
        )
        if not chosen:
            return
        try:
            imported = UserSettings.import_from_file(Path(chosen))
        except ValueError as exc:
            messagebox.showerror("恢复失败", str(exc))
            return
        imported.save(self.config.settings_path)
        self.app_state.user_settings = imported
        self._sync_general_widgets(imported)
        self._on_settings_changed()
        self.refresh_rules_ui()
        self.refresh_library_mappings_ui()
        messagebox.showinfo("恢复成功", "设置已恢复并立即生效。")

    def _open_data_dir(self) -> None:
        if not open_in_file_manager(self.config.data_dir):
            messagebox.showerror("无法打开", f"文件夹不存在或无法打开：{self.config.data_dir}")
