"""页面 4：常规偏好、人群画像预设与自定义分类规则视图。"""

from __future__ import annotations

from collections.abc import Callable
from tkinter import messagebox

import customtkinter as ctk

from core.config import AppConfig
from core.settings import (
    RULE_PROFILES,
    UserSettings,
    clone_profile_categories,
    parse_extensions,
    upsert_custom_category,
)
from ui import theme
from ui.components.widgets import (
    APPEARANCE_LABEL_TO_MODE,
    APPEARANCE_LABELS,
    EXPORT_FORMAT_LABELS,
    EXPORT_LABEL_TO_FORMAT,
    ORGANIZE_LABEL_TO_MODE,
    ORGANIZE_MODE_LABELS,
    build_page_header,
    build_surface_card,
    make_badge,
)
from ui.state import AppState


class SettingsView(ctk.CTkFrame):
    """规则与运行环境设置页。"""

    def __init__(
        self,
        parent: ctk.CTkBaseClass,
        state: AppState,
        config: AppConfig,
        *,
        on_settings_changed: Callable[[], None],
    ) -> None:
        super().__init__(parent, fg_color="transparent")
        self.app_state = state
        self.config = config
        self._on_settings_changed = on_settings_changed

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self._build_ui()

    def _build_ui(self) -> None:
        build_page_header(
            self,
            "规则与偏好设置",
            "配置常规软件偏好、选择适合你的人群分类画像，或自由编写专属分类规则。",
        ).grid(row=0, column=0, sticky="ew", pady=(0, 12))

        scroll = ctk.CTkScrollableFrame(self, fg_color="transparent")
        scroll.grid(row=1, column=0, sticky="nsew")
        scroll.grid_columnconfigure(0, weight=1)

        # ---- 卡片 1：常规软件设置 ----
        pref_card = build_surface_card(scroll)
        pref_card.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        pref_card.grid_columnconfigure(1, weight=1)
        pref_card.grid_columnconfigure(3, weight=1)

        ctk.CTkLabel(
            pref_card, text="常规设置", font=ctk.CTkFont(size=14, weight="bold"), text_color=theme.COLOR_TEXT
        ).grid(row=0, column=0, columnspan=4, padx=16, pady=(14, 10), sticky="w")

        settings = self.app_state.user_settings
        self.pref_appearance_var = ctk.StringVar(
            value=APPEARANCE_LABELS.get(settings.appearance_mode, "跟随系统")
        )
        self.pref_mode_var = ctk.StringVar(
            value=ORGANIZE_MODE_LABELS.get(settings.default_organize_mode, "按类型归档")
        )
        self.pref_subdirs_var = ctk.BooleanVar(value=settings.include_subdirs)
        self.pref_dup_var = ctk.BooleanVar(value=settings.detect_duplicates)
        self.pref_dotfiles_var = ctk.BooleanVar(value=settings.include_dotfiles)
        self.pref_cleanup_var = ctk.BooleanVar(value=settings.cleanup_empty_source_dirs)
        self.pref_export_var = ctk.StringVar(
            value=EXPORT_FORMAT_LABELS.get(settings.auto_export_format, "Markdown")
        )

        ctk.CTkLabel(pref_card, text="界面主题", font=ctk.CTkFont(size=12), text_color=theme.COLOR_TEXT_SECONDARY).grid(
            row=1, column=0, padx=(16, 8), pady=6, sticky="w"
        )
        ctk.CTkOptionMenu(
            pref_card,
            variable=self.pref_appearance_var,
            values=list(APPEARANCE_LABELS.values()),
            width=136,
            height=30,
        ).grid(row=1, column=1, padx=4, pady=6, sticky="w")

        ctk.CTkLabel(
            pref_card, text="默认归档方式", font=ctk.CTkFont(size=12), text_color=theme.COLOR_TEXT_SECONDARY
        ).grid(row=1, column=2, padx=(16, 8), pady=6, sticky="w")
        ctk.CTkOptionMenu(
            pref_card,
            variable=self.pref_mode_var,
            values=list(ORGANIZE_MODE_LABELS.values()),
            width=158,
            height=30,
        ).grid(row=1, column=3, padx=(4, 16), pady=6, sticky="w")

        ctk.CTkLabel(
            pref_card, text="报告自动导出", font=ctk.CTkFont(size=12), text_color=theme.COLOR_TEXT_SECONDARY
        ).grid(row=2, column=0, padx=(16, 8), pady=6, sticky="w")
        ctk.CTkOptionMenu(
            pref_card,
            variable=self.pref_export_var,
            values=list(EXPORT_FORMAT_LABELS.values()),
            width=136,
            height=30,
        ).grid(row=2, column=1, padx=4, pady=6, sticky="w")

        ctk.CTkCheckBox(
            pref_card, text="扫描包含子文件夹", variable=self.pref_subdirs_var, font=ctk.CTkFont(size=12)
        ).grid(row=2, column=2, padx=(16, 8), pady=6, sticky="w")
        ctk.CTkCheckBox(
            pref_card, text="自动检测重复文件", variable=self.pref_dup_var, font=ctk.CTkFont(size=12)
        ).grid(row=2, column=3, padx=(4, 16), pady=6, sticky="w")

        ctk.CTkCheckBox(
            pref_card,
            text="扫描点开头配置文件（如 .gitignore）",
            variable=self.pref_dotfiles_var,
            font=ctk.CTkFont(size=12),
        ).grid(row=3, column=0, columnspan=2, padx=16, pady=6, sticky="w")
        ctk.CTkCheckBox(
            pref_card,
            text="移动后清理变空的源子目录（默认关闭）",
            variable=self.pref_cleanup_var,
            font=ctk.CTkFont(size=12),
        ).grid(row=3, column=2, columnspan=2, padx=16, pady=6, sticky="w")

        btn_row = ctk.CTkFrame(pref_card, fg_color="transparent")
        btn_row.grid(row=4, column=0, columnspan=4, sticky="ew", padx=16, pady=(8, 14))
        ctk.CTkButton(
            btn_row,
            text="保存常规设置",
            width=116,
            height=32,
            corner_radius=theme.RADIUS_BTN,
            fg_color=theme.COLOR_PRIMARY,
            hover_color=theme.COLOR_PRIMARY_HOVER,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._save_general_settings,
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            btn_row,
            text="恢复默认设置",
            width=108,
            height=32,
            corner_radius=theme.RADIUS_BTN,
            fg_color=theme.COLOR_SURFACE_MUTED,
            hover_color=theme.COLOR_BORDER,
            text_color=theme.COLOR_TEXT,
            command=self._reset_all_settings,
        ).pack(side="left")

        # ---- 卡片 2：人群画像分类预设 ----
        profile_card = build_surface_card(scroll)
        profile_card.grid(row=1, column=0, sticky="ew", pady=(0, 14))
        profile_card.grid_columnconfigure(0, weight=1)

        p_head = ctk.CTkFrame(profile_card, fg_color="transparent")
        p_head.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 8))
        ctk.CTkLabel(
            p_head, text="人群画像分类预设", font=ctk.CTkFont(size=14, weight="bold"), text_color=theme.COLOR_TEXT
        ).pack(side="left")
        ctk.CTkButton(
            p_head,
            text="复制当前预设到自定义区 →",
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

        # ---- 卡片 3：自定义规则编辑器 ----
        rules_card = build_surface_card(scroll)
        rules_card.grid(row=2, column=0, sticky="ew", pady=(0, 14))
        rules_card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            rules_card,
            text="当前分类规则预览与自定义编辑",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=theme.COLOR_TEXT,
        ).grid(row=0, column=0, padx=16, pady=(14, 8), sticky="w")

        editor = ctk.CTkFrame(rules_card, fg_color=theme.COLOR_SURFACE_MUTED, corner_radius=theme.RADIUS_BTN)
        editor.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 10))
        editor.grid_columnconfigure(1, weight=1)

        self.custom_cat_entry = ctk.CTkEntry(
            editor, width=140, height=32, corner_radius=theme.RADIUS_BADGE, placeholder_text="分类名，如：发票"
        )
        self.custom_cat_entry.grid(row=0, column=0, padx=(10, 6), pady=10)
        self.custom_ext_entry = ctk.CTkEntry(
            editor,
            height=32,
            corner_radius=theme.RADIUS_BADGE,
            placeholder_text="扩展名（空格或逗号分隔），如：pdf ofd xlsx",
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

        # ---- 卡片 4：运行环境（.env 状态，统一使用通用 AI API 表述）----
        env_card = build_surface_card(scroll)
        env_card.grid(row=3, column=0, sticky="ew")
        env_card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            env_card,
            text="AI API 与本地环境（来自 .env）",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=theme.COLOR_TEXT,
        ).grid(row=0, column=0, columnspan=2, padx=16, pady=(14, 10), sticky="w")

        rows = [
            ("离线 Mock 模式", "开启（零外部依赖）" if self.config.mock_mode else "关闭（允许调用 AI API）"),
            ("AI API 地址", self.config.ai_base_url),
            ("模型名称", self.config.ai_model),
            ("API Key 状态", "已配置" if self.config.has_valid_ai_key else "未配置（自动降级本地规则）"),
            ("本地数据库", str(self.config.db_path)),
            ("偏好设置文件", str(self.config.settings_path)),
        ]
        for idx, (label, val) in enumerate(rows, start=1):
            ctk.CTkLabel(
                env_card, text=label, font=ctk.CTkFont(size=12), text_color=theme.COLOR_TEXT_SECONDARY
            ).grid(row=idx, column=0, padx=16, pady=4, sticky="w")
            ctk.CTkLabel(
                env_card, text=val, font=ctk.CTkFont(size=12, weight="bold"), text_color=theme.COLOR_TEXT
            ).grid(row=idx, column=1, padx=16, pady=4, sticky="w")
        ctk.CTkLabel(
            env_card,
            text="提示：修改根目录 .env 并重启软件即可切换任意 OpenAI 兼容 AI API。仅上传文件名元信息，不读取文件内容。",
            font=ctk.CTkFont(size=11),
            text_color=theme.COLOR_TEXT_MUTED,
        ).grid(row=len(rows) + 1, column=0, columnspan=2, padx=16, pady=(6, 14), sticky="w")

        self.refresh_rules_ui()

    def sync_appearance_var(self, mode: str) -> None:
        self.pref_appearance_var.set(APPEARANCE_LABELS.get(mode, "跟随系统"))

    def _save_general_settings(self) -> None:
        settings = self.app_state.user_settings
        settings.appearance_mode = APPEARANCE_LABEL_TO_MODE.get(  # type: ignore[assignment]
            self.pref_appearance_var.get(), "System"
        )
        settings.default_organize_mode = ORGANIZE_LABEL_TO_MODE.get(  # type: ignore[assignment]
            self.pref_mode_var.get(), "type"
        )
        settings.include_subdirs = bool(self.pref_subdirs_var.get())
        settings.detect_duplicates = bool(self.pref_dup_var.get())
        settings.include_dotfiles = bool(self.pref_dotfiles_var.get())
        settings.cleanup_empty_source_dirs = bool(self.pref_cleanup_var.get())
        settings.auto_export_format = EXPORT_LABEL_TO_FORMAT.get(  # type: ignore[assignment]
            self.pref_export_var.get(), "markdown"
        )
        settings.save(self.config.settings_path)
        self._on_settings_changed()
        messagebox.showinfo("已保存", "常规设置已保存到本地。")

    def _reset_all_settings(self) -> None:
        if not messagebox.askyesno("恢复默认", "确定将常规设置和自定义规则恢复为默认值吗？"):
            return
        fresh = UserSettings()
        fresh.save(self.config.settings_path)
        self.app_state.user_settings = fresh
        self.pref_appearance_var.set(APPEARANCE_LABELS.get(fresh.appearance_mode, "跟随系统"))
        self.pref_mode_var.set(ORGANIZE_MODE_LABELS.get(fresh.default_organize_mode, "按类型（一级）"))
        self.pref_subdirs_var.set(fresh.include_subdirs)
        self.pref_dup_var.set(fresh.detect_duplicates)
        self.pref_dotfiles_var.set(fresh.include_dotfiles)
        self.pref_cleanup_var.set(fresh.cleanup_empty_source_dirs)
        self.pref_export_var.set(EXPORT_FORMAT_LABELS.get(fresh.auto_export_format, "Markdown"))
        self._on_settings_changed()
        self.refresh_rules_ui()
        messagebox.showinfo("已恢复", "已恢复为默认设置。")

    def _select_rule_profile(self, profile_key: str) -> None:
        self.app_state.user_settings.active_profile = profile_key  # type: ignore[assignment]
        self.app_state.user_settings.save(self.config.settings_path)
        self.refresh_rules_ui()

    def _copy_profile_to_custom(self) -> None:
        base_key = self.app_state.user_settings.active_profile
        if base_key == "custom":
            messagebox.showinfo("提示", "当前已在自定义规则模式，可直接编辑下方规则。")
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
            messagebox.showwarning("提示", "请输入至少一个有效扩展名（例如：pdf docx 或 .jpg）。")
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
                f"已将以下扩展名迁移到「{cat_name}」以确保新规则生效：\n{detail}",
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
        self.profile_desc_label.configure(text=f"当前画像：{profile['label']} — {profile['description']}")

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
                height=24,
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
                height=24,
                corner_radius=theme.RADIUS_BADGE,
                fg_color="transparent",
                hover_color=theme.BADGE_ERROR_BG,
                text_color=theme.BADGE_ERROR_FG,
                font=ctk.CTkFont(size=11),
                command=lambda c=cat: self._delete_custom_rule(c),
            ).grid(row=row_idx, column=3, padx=(2, 0), pady=4)
