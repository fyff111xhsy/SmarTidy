"""用户偏好设置、人群画像分类预设与自定义规则持久化模块。

文件作用：
- 基于常见办公与学习人群习惯，内置 5 套离线分类规则画像：
  `default`（通用默认）、`developer`（程序员）、`office`（普通白领）、
  `student`（学生科研）、`designer`（设计师/自媒体），并支持 `custom`（完全自定义）。
- 使用 `UserSettings` 将常规软件设置项与自定义分类规则保存到本地 JSON
  （默认 `data/user_settings.json`，已被 `.gitignore` 忽略）。
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal

from core.config import DEFAULT_CATEGORIES, DEFAULT_EXCLUDED_DIRS

AppearanceMode = Literal["System", "Light", "Dark"]
OrganizeMode = Literal["type", "type_sub", "month", "hybrid"]
ExportFormat = Literal["markdown", "csv", "both", "none"]
ProfileKey = Literal["default", "developer", "office", "student", "designer", "custom"]
DuplicateKeepPolicy = Literal["oldest", "newest", "shortest_name"]
ConflictPolicy = Literal["rename", "skip"]
PreviewViewMode = Literal["list", "grouped"]
AIScope = Literal["off", "smart", "full"]

# 预设人群画像分类规则（参考业界常见目录管理规范与典型/偏门文件后缀分布，视频与音频彻底分离）
RULE_PROFILES: dict[str, dict[str, object]] = {
    "default": {
        "label": "通用默认",
        "description": "9 大清晰类别，视频与音频分离，区分代码、数据与配置、字体等日常与常见格式。",
        "categories": {k: list(v) for k, v in DEFAULT_CATEGORIES.items()},
    },
    "developer": {
        "label": "程序员 / 开发者",
        "description": "覆盖最全最细：源码脚本、前端样式、配置文件、数据库数据、日志备份、文档与音视频。",
        "categories": {
            "源码与脚本": [
                ".py", ".pyw", ".ipynb", ".java", ".kt", ".scala",
                ".c", ".cpp", ".cc", ".h", ".hpp", ".cs", ".go", ".rs",
                ".php", ".rb", ".swift", ".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd",
                "dockerfile", "makefile", "cmakelists.txt", "procfile", "vagrantfile", "jenkinsfile",
            ],
            "前端与样式": [
                ".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs",
                ".html", ".htm", ".css", ".scss", ".sass", ".less", ".vue", ".svelte",
            ],
            "配置文件": [
                ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".xml", ".reg",
                ".env", ".gitignore", ".gitattributes", ".editorconfig", ".npmrc", ".prettierrc", ".eslintrc",
            ],
            "数据库与数据": [
                ".sql", ".db", ".sqlite", ".sqlite3", ".mdb", ".accdb",
                ".csv", ".tsv", ".parquet", ".feather", ".dat", ".arrow",
            ],
            "日志与备份": [".log", ".tmp", ".bak", ".old", ".dmp", ".swp"],
            "技术文档": [".md", ".rst", ".txt", ".pdf", ".doc", ".docx", ".tex", "readme", "license"],
            "压缩归档": [".zip", ".tar", ".gz", ".tgz", ".7z", ".rar", ".bz2", ".xz"],
            "安装与镜像": [".exe", ".msi", ".dmg", ".iso", ".whl", ".apk", ".deb", ".rpm"],
            "图片与截图": [".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".bmp", ".psd"],
            "字体": [".ttf", ".ttc", ".otf", ".woff", ".woff2", ".eot"],
            "视频": [".mp4", ".mov", ".mkv", ".avi", ".wmv", ".rmvb", ".flv", ".webm", ".m4v", ".m2ts"],
            "音频": [".mp3", ".wav", ".flac", ".m4a", ".aac", ".m4r", ".amr", ".ogg", ".wma", ".opus"],
        },
    },
    "office": {
        "label": "普通白领 / 办公族",
        "description": "大类精简直观，强化国产办公文档（WPS/OFD）、表格财务、PPT 汇报、邮件与录音。",
        "categories": {
            "文档与报告": [".pdf", ".doc", ".docx", ".wps", ".ofd", ".rtf", ".txt", ".md", ".odt", ".pages"],
            "表格与财务": [".xls", ".xlsx", ".et", ".csv", ".ods", ".numbers"],
            "演示汇报": [".ppt", ".pptx", ".dps", ".key", ".odp"],
            "图片与扫描件": [".jpg", ".jpeg", ".png", ".bmp", ".webp", ".heic", ".heif", ".tif", ".tiff", ".gif"],
            "视频": [".mp4", ".avi", ".mov", ".wmv", ".mkv", ".rmvb", ".flv", ".webm"],
            "音频与录音": [".mp3", ".m4a", ".aac", ".amr", ".wav", ".wma", ".ogg", ".m4r"],
            "邮件与压缩": [".eml", ".msg", ".zip", ".rar", ".7z"],
            "数据与配置": [".json", ".xml", ".ini", ".log", ".bak", ".tmp"],
            "软件工具": [".exe", ".msi", ".dmg", ".apk"],
        },
    },
    "student": {
        "label": "学生 / 科研党",
        "description": "突出学术文献（CAJ/TeX/EPUB）、作业笔记、实验数据、代码笔记本与网课/听力分离。",
        "categories": {
            "文献与电子书": [".pdf", ".caj", ".nh", ".kdh", ".epub", ".mobi", ".azw3", ".tex", ".bib", ".ris"],
            "作业与笔记": [".doc", ".docx", ".wps", ".md", ".txt", ".rtf", ".xmind", ".odt", ".pages"],
            "课件PPT": [".ppt", ".pptx", ".dps", ".key", ".odp"],
            "实验数据": [".xlsx", ".xls", ".csv", ".tsv", ".sav", ".mat", ".dat", ".parquet", ".db", ".sqlite"],
            "代码与笔记本": [
                ".py", ".ipynb", ".r", ".m", ".java", ".c", ".cpp", ".h", ".hpp",
                ".html", ".css", ".js", ".ts", ".sh", ".json", ".yaml", ".yml", "dockerfile", "makefile",
            ],
            "图片与图表": [".png", ".jpg", ".jpeg", ".svg", ".webp", ".gif", ".tif", ".tiff", ".bmp", ".eps"],
            "网课视频": [".mp4", ".mkv", ".avi", ".mov", ".wmv", ".rmvb", ".flv", ".webm", ".m2ts"],
            "听力音频": [".mp3", ".m4a", ".aac", ".amr", ".ogg", ".wav", ".flac", ".wma", ".m4r"],
            "压缩资料包": [".zip", ".rar", ".7z", ".tar", ".gz", ".bz2"],
            "学习软件": [".exe", ".msi", ".dmg", ".apk", ".iso"],
            "字体与配置": [".ttf", ".ttc", ".otf", ".ini", ".cfg", ".log", ".bak"],
        },
    },
    "designer": {
        "label": "设计师 / 自媒体",
        "description": "区分平面/UI 源文件、3D/剪辑工程、相机 RAW 原片、矢量字体、视频与音频配乐。",
        "categories": {
            "平面与UI源文件": [".psd", ".psb", ".ai", ".indd", ".cdr", ".fig", ".sketch", ".xd", ".kra", ".clip"],
            "3D与剪辑工程": [".blend", ".c4d", ".max", ".fbx", ".obj", ".prproj", ".aep", ".drp", ".fcpxml"],
            "成品与原片图片": [
                ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".heic", ".heif",
                ".tif", ".tiff", ".raw", ".cr2", ".nef", ".arw", ".dng",
            ],
            "矢量与图标": [".svg", ".eps", ".ico", ".icns"],
            "字体素材": [".ttf", ".ttc", ".otf", ".woff", ".woff2", ".eot"],
            "视频素材": [".mp4", ".mov", ".mkv", ".avi", ".wmv", ".rmvb", ".flv", ".webm", ".m4v", ".m2ts"],
            "音频与配乐": [".mp3", ".wav", ".flac", ".aac", ".m4a", ".m4r", ".amr", ".ogg", ".opus", ".aiff", ".ape"],
            "需求与交付文档": [".pdf", ".doc", ".docx", ".ppt", ".pptx", ".txt", ".md", ".rtf", ".xlsx"],
            "压缩素材包": [".zip", ".rar", ".7z", ".tar", ".gz"],
            "软件与插件": [".exe", ".msi", ".dmg", ".apk"],
        },
    },
    "custom": {
        "label": "自定义规则",
        "description": "由你自由增删分类名称与文件后缀，立即生效并自动保存到本地。",
        "categories": {},
    },
}


_WINDOWS_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)
_ILLEGAL_WIN_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def validate_category_name(name: str) -> str:
    """校验自定义分类名称是否可安全用作单层文件夹名，非法时抛出 ValueError。"""
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("分类名称不能为空。")
    if cleaned in {".", ".."} or ".." in cleaned:
        raise ValueError("分类名称不能包含路径穿越符号（..）。")
    if "/" in cleaned or "\\" in cleaned or _ILLEGAL_WIN_CHARS_RE.search(cleaned):
        raise ValueError('分类名称不能包含非法路径字符（< > : " / \\ | ? *）。')
    if cleaned.endswith((".", " ")):
        raise ValueError("分类名称不能以句号或空格结尾。")
    stem = cleaned.split(".")[0].upper()
    if stem in _WINDOWS_RESERVED_NAMES:
        raise ValueError(f"分类名称不能使用 Windows 系统保留名（{stem}）。")
    return cleaned


def upsert_custom_category(
    categories: dict[str, list[str]],
    category_name: str,
    extensions: list[str],
) -> list[tuple[str, str]]:
    """新增或更新自定义分类规则，自动将冲突扩展名从其他旧分类中迁出。

    返回迁移记录列表：`[(扩展名, 原分类名), ...]`，供 UI 提示用户。
    """
    clean_name = validate_category_name(category_name)
    ext_set = {e.lower() for e in extensions}
    migrated: list[tuple[str, str]] = []
    empty_cats: list[str] = []

    for existing_cat, existing_exts in list(categories.items()):
        if existing_cat == clean_name:
            continue
        remaining: list[str] = []
        for ext in existing_exts:
            if ext.lower() in ext_set:
                migrated.append((ext, existing_cat))
            else:
                remaining.append(ext)
        if remaining:
            categories[existing_cat] = remaining
        else:
            empty_cats.append(existing_cat)

    for old_cat in empty_cats:
        categories.pop(old_cat, None)

    categories[clean_name] = list(extensions)
    return migrated


def parse_extensions(raw_text: str) -> list[str]:
    """将用户输入的扩展名字符串规范化为去重后的小写列表（自动补全前导点号）。"""
    tokens = [t.strip().lower() for t in re.split(r"[,，;；\s]+", raw_text) if t.strip()]
    normalized: list[str] = []
    seen: set[str] = set()
    for token in tokens:
        ext = token if token.startswith(".") else f".{token}"
        if len(ext) < 2 or ext in seen:
            continue
        seen.add(ext)
        normalized.append(ext)
    return normalized


def parse_excluded_dirs(raw_text: str) -> list[str]:
    """将用户输入的忽略目录字符串拆分为去重后的单层目录名列表。"""
    tokens = [t.strip() for t in re.split(r"[,，;；\r\n]+|\s{2,}|\s+", raw_text) if t.strip()]
    result: list[str] = []
    seen: set[str] = set()
    for token in tokens:
        name = token.replace("\\", "/").strip("/").split("/")[-1].strip()
        if not name or name in {".", ".."}:
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(name)
    return result


def clone_profile_categories(profile_key: str) -> dict[str, list[str]]:
    """复制某个预设画像的分类规则，避免直接修改全局常量。"""
    profile = RULE_PROFILES.get(profile_key) or RULE_PROFILES["default"]
    cats = profile["categories"]
    assert isinstance(cats, dict)
    return {name: list(exts) for name, exts in cats.items()}


@dataclass(slots=True)
class UserSettings:
    """应用常规偏好设置与分类规则配置（持久化到 data/user_settings.json）。"""

    appearance_mode: AppearanceMode = "System"
    default_organize_mode: OrganizeMode = "type"
    include_subdirs: bool = True
    detect_duplicates: bool = True
    include_dotfiles: bool = False
    cleanup_empty_source_dirs: bool = False
    duplicate_keep_policy: DuplicateKeepPolicy = "oldest"
    conflict_policy: ConflictPolicy = "rename"
    default_preview_view: PreviewViewMode = "list"
    default_library_mode: bool = False
    custom_excluded_dirs: list[str] = field(default_factory=list)
    auto_export_format: ExportFormat = "markdown"
    active_profile: ProfileKey = "default"
    custom_categories: dict[str, list[str]] = field(
        default_factory=lambda: clone_profile_categories("default")
    )
    last_source_dir: str = ""
    last_target_dir: str = ""
    library_mappings: dict[str, dict[str, str]] = field(default_factory=dict)
    ai_scope: AIScope = "smart"
    ai_confidence_threshold: float = 0.65
    ai_custom_instruction: str = ""
    ai_enable_cache: bool = True

    def effective_excluded_dirs(self) -> frozenset[str]:
        """返回内置排除目录与用户自定义忽略目录的并集。"""
        return DEFAULT_EXCLUDED_DIRS | frozenset(self.custom_excluded_dirs)

    @staticmethod
    def _library_key(library_root: Path) -> str:
        return str(library_root.expanduser().resolve()).casefold()

    def get_library_mapping(self, library_root: Path) -> dict[str, str]:
        """返回指定图书馆根目录已记住的 `{分类名: 现有目录名}` 映射副本。"""
        return dict(self.library_mappings.get(self._library_key(library_root), {}))

    def set_library_mapping(
        self,
        library_root: Path,
        category: str,
        existing_dir_name: str,
    ) -> None:
        """记住某图书馆下“规则分类名 → 现有目录名”的映射关系。"""
        clean_cat = category.strip()
        clean_dir = existing_dir_name.strip()
        if not clean_cat or not clean_dir:
            return
        key = self._library_key(library_root)
        bucket = self.library_mappings.setdefault(key, {})
        bucket[clean_cat] = clean_dir

    def remove_library_mapping(self, library_key: str, category: str) -> bool:
        """删除指定图书馆的某条映射；若该图书馆映射清空则一并移除键。"""
        bucket = self.library_mappings.get(library_key)
        if not bucket or category not in bucket:
            return False
        bucket.pop(category, None)
        if not bucket:
            self.library_mappings.pop(library_key, None)
        return True

    def clear_library_mappings(self, library_key: str | None = None) -> int:
        """清空指定图书馆或全部图书馆的已记住映射，返回移除条数。"""
        if library_key is not None:
            bucket = self.library_mappings.pop(library_key, None)
            return len(bucket) if bucket else 0
        total = sum(len(bucket) for bucket in self.library_mappings.values())
        self.library_mappings.clear()
        return total

    def get_active_categories(self) -> dict[str, tuple[str, ...]]:
        """返回当前生效的 `{分类名: (扩展名元组...)}` 规则表。"""
        if self.active_profile == "custom":
            source = self.custom_categories or clone_profile_categories("default")
        else:
            source = clone_profile_categories(self.active_profile)
        return {name: tuple(exts) for name, exts in source.items() if exts}

    def save(self, settings_path: Path) -> Path:
        """将设置保存为 UTF-8 JSON 文件。"""
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        settings_path.write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return settings_path

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> UserSettings:
        """从字典安全解析 `UserSettings`（向后兼容旧版缺失字段）。"""
        appearance = data.get("appearance_mode", "System")
        if appearance not in ("System", "Light", "Dark"):
            appearance = "System"

        org_mode = data.get("default_organize_mode", "type")
        if org_mode not in ("type", "type_sub", "month", "hybrid"):
            org_mode = "type"

        export_fmt = data.get("auto_export_format", "markdown")
        if export_fmt not in ("markdown", "csv", "both", "none"):
            export_fmt = "markdown"

        dup_policy = data.get("duplicate_keep_policy", "oldest")
        if dup_policy not in ("oldest", "newest", "shortest_name"):
            dup_policy = "oldest"

        conflict_policy = data.get("conflict_policy", "rename")
        if conflict_policy not in ("rename", "skip"):
            conflict_policy = "rename"

        preview_view = data.get("default_preview_view", "list")
        if preview_view not in ("list", "grouped"):
            preview_view = "list"

        profile = data.get("active_profile", "default")
        if profile not in RULE_PROFILES:
            profile = "default"

        raw_excluded = data.get("custom_excluded_dirs")
        excluded_dirs: list[str] = []
        if isinstance(raw_excluded, list):
            excluded_dirs = parse_excluded_dirs(",".join(str(x) for x in raw_excluded))
        elif isinstance(raw_excluded, str):
            excluded_dirs = parse_excluded_dirs(raw_excluded)

        raw_custom = data.get("custom_categories")
        custom_cats: dict[str, list[str]] = {}
        if isinstance(raw_custom, dict):
            for name, exts in raw_custom.items():
                if isinstance(name, str) and name.strip() and isinstance(exts, list):
                    parsed = parse_extensions(" ".join(str(x) for x in exts))
                    if parsed:
                        custom_cats[name.strip()] = parsed
        if not custom_cats:
            custom_cats = clone_profile_categories("default")

        last_source = data.get("last_source_dir", "")
        last_target = data.get("last_target_dir", "")

        raw_lib_mappings = data.get("library_mappings")
        lib_mappings: dict[str, dict[str, str]] = {}
        if isinstance(raw_lib_mappings, dict):
            for lib_key, mapping in raw_lib_mappings.items():
                if not isinstance(lib_key, str) or not isinstance(mapping, dict):
                    continue
                cleaned_bucket = {
                    str(cat).strip(): str(target).strip()
                    for cat, target in mapping.items()
                    if isinstance(cat, str)
                    and isinstance(target, str)
                    and cat.strip()
                    and target.strip()
                }
                if cleaned_bucket:
                    lib_mappings[lib_key.casefold()] = cleaned_bucket

        raw_ai_scope = data.get("ai_scope", "smart")
        ai_scope = raw_ai_scope if raw_ai_scope in ("off", "smart", "full") else "smart"

        raw_threshold = data.get("ai_confidence_threshold", 0.65)
        try:
            ai_threshold = float(raw_threshold)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            ai_threshold = 0.65
        ai_threshold = min(0.95, max(0.3, ai_threshold))

        raw_instruction = data.get("ai_custom_instruction", "")
        if isinstance(raw_instruction, str):
            ai_instruction = raw_instruction.replace("\r", " ").replace("\n", " ").strip()[:200]
        else:
            ai_instruction = ""

        return cls(
            appearance_mode=appearance,  # type: ignore[arg-type]
            default_organize_mode=org_mode,  # type: ignore[arg-type]
            include_subdirs=bool(data.get("include_subdirs", True)),
            detect_duplicates=bool(data.get("detect_duplicates", True)),
            include_dotfiles=bool(data.get("include_dotfiles", False)),
            cleanup_empty_source_dirs=bool(data.get("cleanup_empty_source_dirs", False)),
            duplicate_keep_policy=dup_policy,  # type: ignore[arg-type]
            conflict_policy=conflict_policy,  # type: ignore[arg-type]
            default_preview_view=preview_view,  # type: ignore[arg-type]
            default_library_mode=bool(data.get("default_library_mode", False)),
            custom_excluded_dirs=excluded_dirs,
            auto_export_format=export_fmt,  # type: ignore[arg-type]
            active_profile=profile,  # type: ignore[arg-type]
            custom_categories=custom_cats,
            last_source_dir=last_source if isinstance(last_source, str) else "",
            last_target_dir=last_target if isinstance(last_target, str) else "",
            library_mappings=lib_mappings,
            ai_scope=ai_scope,  # type: ignore[arg-type]
            ai_confidence_threshold=ai_threshold,
            ai_custom_instruction=ai_instruction,
            ai_enable_cache=bool(data.get("ai_enable_cache", True)),
        )

    @classmethod
    def load(cls, settings_path: Path) -> UserSettings:
        """从 JSON 文件加载设置；文件不存在或损坏时安全回退到默认值。"""
        if not settings_path.exists():
            return cls()
        try:
            data = json.loads(settings_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls()
        if not isinstance(data, dict):
            return cls()
        return cls.from_dict(data)

    @classmethod
    def import_from_file(cls, source_path: Path) -> UserSettings:
        """从指定 JSON 文件导入配置；文件非法或不是 JSON 对象时抛出 ValueError。"""
        try:
            raw_text = source_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ValueError(f"无法读取配置文件：{exc}") from exc
        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"配置文件不是有效的 JSON：{exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("配置文件顶层必须是 JSON 对象。")  # noqa: TRY004
        return cls.from_dict(data)
