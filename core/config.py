"""环境变量配置与默认分类规则管理。

文件作用：
- 自动加载项目根目录 `.env` 文件，解析 `MOCK_MODE`、DeepSeek API 与本地数据目录配置。
- 定义默认文件扩展名分类表、扫描时跳过的系统/隐藏目录名，以及重复文件隔离目录名。
- 通过 `get_app_base_dir()` 兼容“源码直接运行”和“`PyInstaller` 打包为 `.exe`”两种路径场景。
"""

from __future__ import annotations

import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

DEFAULT_CATEGORIES: dict[str, tuple[str, ...]] = {
    "文档": (
        ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
        ".txt", ".md", ".csv", ".rtf", ".odt", ".ods", ".odp",
        ".wps", ".et", ".dps", ".ofd",
        ".epub", ".mobi", ".azw3", ".tex", ".bib",
        ".pages", ".key", ".numbers",
    ),
    "图片": (
        ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".svg", ".ico",
        ".heic", ".heif", ".tif", ".tiff", ".psd", ".ai",
        ".raw", ".cr2", ".nef", ".dng",
    ),
    "视频": (
        ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".f4v",
        ".rmvb", ".rm", ".webm", ".m4v", ".mpg", ".mpeg", ".m2ts", ".3gp",
    ),
    "音频": (
        ".mp3", ".wav", ".flac", ".m4a", ".aac", ".m4r", ".amr",
        ".ogg", ".wma", ".ape", ".aiff", ".opus", ".mid", ".midi",
    ),
    "压缩包": (".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz"),
    "安装包": (".exe", ".msi", ".dmg", ".apk", ".iso", ".deb", ".rpm", ".whl"),
    "代码": (
        ".py", ".pyw", ".ipynb", ".js", ".ts", ".jsx", ".tsx",
        ".html", ".htm", ".css", ".scss", ".less", ".vue", ".svelte",
        ".java", ".kt", ".c", ".cpp", ".cc", ".h", ".hpp", ".cs",
        ".go", ".rs", ".php", ".rb", ".swift", ".r", ".m",
        ".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd",
    ),
    "数据与配置": (
        ".json", ".yaml", ".yml", ".toml", ".xml", ".sql",
        ".db", ".sqlite", ".sqlite3", ".mdb", ".accdb", ".parquet", ".dat",
        ".ini", ".cfg", ".conf", ".reg", ".env",
        ".log", ".tmp", ".bak", ".old", ".dmp",
    ),
    "字体": (".ttf", ".ttc", ".otf", ".woff", ".woff2", ".eot", ".fon"),
}

# 无扩展名或点开头常见特例文件名 -> (默认一级类, 默认二级子类)
SPECIAL_FILENAMES: dict[str, tuple[str, str]] = {
    "dockerfile": ("代码", "脚本与工程"),
    "makefile": ("代码", "脚本与工程"),
    "cmakelists.txt": ("代码", "脚本与工程"),
    "procfile": ("代码", "脚本与工程"),
    "vagrantfile": ("代码", "脚本与工程"),
    "jenkinsfile": ("代码", "脚本与工程"),
    "license": ("文档", "文本与笔记"),
    "readme": ("文档", "文本与笔记"),
    ".gitignore": ("数据与配置", "配置文件"),
    ".gitattributes": ("数据与配置", "配置文件"),
    ".editorconfig": ("数据与配置", "配置文件"),
    ".env": ("数据与配置", "配置文件"),
    ".npmrc": ("数据与配置", "配置文件"),
    ".prettierrc": ("数据与配置", "配置文件"),
    ".eslintrc": ("数据与配置", "配置文件"),
}

# 始终跳过的操作系统垃圾文件（即使开启点开头配置文件扫描也跳过）
OS_JUNK_FILES: frozenset[str] = frozenset({
    ".ds_store",
    "thumbs.db",
    "desktop.ini",
})

DEFAULT_EXCLUDED_DIRS: frozenset[str] = frozenset({
    ".git",
    "__pycache__",
    "node_modules",
    ".venv",
    "venv",
    "_重复文件待处理",
})

DUPLICATE_QUARANTINE_DIR = "_重复文件待处理"
OTHER_CATEGORY = "其他"


def get_app_base_dir() -> Path:
    """获取程序运行基准目录（兼容源码运行与 PyInstaller 打包）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


@dataclass(slots=True)
class AppConfig:
    """应用运行时配置。"""

    mock_mode: bool
    ai_api_key: str
    ai_base_url: str
    ai_model: str
    ai_timeout_seconds: float
    data_dir: Path

    @property
    def db_path(self) -> Path:
        return self.data_dir / "smarttidy.db"

    @property
    def settings_path(self) -> Path:
        return self.data_dir / "user_settings.json"

    @property
    def has_valid_ai_key(self) -> bool:
        key = self.ai_api_key.strip()
        return bool(key) and not key.startswith("your_")

    @classmethod
    def from_env(cls) -> AppConfig:
        mock_raw = os.getenv("MOCK_MODE", "true").strip().lower()
        mock_mode = mock_raw in {"1", "true", "yes", "on"}
        data_dir_raw = (os.getenv("SMARTIDY_DATA_DIR") or os.getenv("SMARTTIDY_DATA_DIR") or "data").strip() or "data"
        data_dir = Path(data_dir_raw)
        if not data_dir.is_absolute():
            data_dir = get_app_base_dir() / data_dir
        data_dir.mkdir(parents=True, exist_ok=True)

        try:
            timeout = float(os.getenv("AI_TIMEOUT_SECONDS", "15"))
        except ValueError:
            timeout = 15.0

        return cls(
            mock_mode=mock_mode,
            ai_api_key=os.getenv("AI_API_KEY", "").strip(),
            ai_base_url=os.getenv("AI_BASE_URL", "https://api.deepseek.com").strip(),
            ai_model=os.getenv("AI_MODEL", "deepseek-v4-flash").strip(),
            ai_timeout_seconds=timeout,
            data_dir=data_dir,
        )


def get_env_file_path(env_path: Path | None = None) -> Path:
    """返回 `.env` 配置文件路径（默认位于项目根目录或 exe 同级目录）。"""
    return env_path if env_path is not None else (get_app_base_dir() / ".env")


def _sanitize_env_value(value: str) -> str:
    """清理环境变量值中的换行字符，防止写入 `.env` 时注入额外配置行。"""
    return value.replace("\r", "").replace("\n", "").strip()


@dataclass(slots=True)
class ConnectionTestResult:
    """AI API 连通性探测结果。"""

    ok: bool
    message: str
    latency_ms: int = 0


def save_env_config(
    *,
    mock_mode: bool,
    ai_api_key: str,
    ai_base_url: str,
    ai_model: str,
    ai_timeout_seconds: float,
    env_path: Path | None = None,
    config: AppConfig | None = None,
) -> Path:
    """安全写入/原地更新 `.env` 配置（保留原有注释与无关键），并可选热更新内存 `AppConfig`。"""
    target_path = get_env_file_path(env_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)

    clean_key = _sanitize_env_value(ai_api_key)
    clean_url = _sanitize_env_value(ai_base_url) or "https://api.deepseek.com"
    clean_model = _sanitize_env_value(ai_model) or "deepseek-v4-flash"
    timeout = ai_timeout_seconds if ai_timeout_seconds > 0 else 15.0
    timeout_str = str(int(timeout)) if timeout.is_integer() else f"{timeout:g}"

    updates = {
        "MOCK_MODE": "true" if mock_mode else "false",
        "AI_API_KEY": clean_key,
        "AI_BASE_URL": clean_url,
        "AI_MODEL": clean_model,
        "AI_TIMEOUT_SECONDS": timeout_str,
    }

    existing_lines: list[str] = []
    if target_path.exists():
        existing_lines = target_path.read_text(encoding="utf-8").splitlines()

    updated_keys: set[str] = set()
    new_lines: list[str] = []
    for line in existing_lines:
        stripped = line.lstrip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            new_lines.append(line)
            continue
        key = stripped.split("=", 1)[0].strip()
        if key in updates:
            new_lines.append(f"{key}={updates[key]}")
            updated_keys.add(key)
        else:
            new_lines.append(line)

    for key, val in updates.items():
        if key not in updated_keys:
            new_lines.append(f"{key}={val}")

    target_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")

    # 同步进程环境变量与可选的内存配置对象（无需重启立即生效）
    for key, val in updates.items():
        os.environ[key] = val
    if config is not None:
        config.mock_mode = mock_mode
        config.ai_api_key = clean_key
        config.ai_base_url = clean_url
        config.ai_model = clean_model
        config.ai_timeout_seconds = timeout

    return target_path


def _extract_http_status(exc: Exception) -> int | None:
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return status
    response = getattr(exc, "response", None)
    resp_status = getattr(response, "status_code", None)
    if isinstance(resp_status, int):
        return resp_status
    return None


def build_disable_thinking_extra_body(model: str) -> dict[str, object] | None:
    """按模型家族返回关闭思考模式的 `extra_body` 参数（避免向严格网关发送不兼容字段）。"""
    lower = model.strip().lower()
    if "deepseek" in lower:
        return {"thinking": {"type": "disabled"}}
    if "qwen3" in lower:
        return {"chat_template_kwargs": {"enable_thinking": False}}
    return None


def test_ai_connection(config: AppConfig) -> ConnectionTestResult:
    """发起一次极短的 AI API 连通性探测，返回耗时或友好中文诊断信息（不抛异常）。"""
    if not config.has_valid_ai_key:
        return ConnectionTestResult(ok=False, message="未检测到有效的 AI API Key，请先填写后再测试。")
    base_url = config.ai_base_url.strip()
    model = config.ai_model.strip()
    if not base_url:
        return ConnectionTestResult(ok=False, message="AI API 地址（Base URL）不能为空。")
    if not model:
        return ConnectionTestResult(ok=False, message="模型名称不能为空。")

    try:
        from openai import OpenAI

        timeout = min(max(config.ai_timeout_seconds, 5.0), 30.0)
        client = OpenAI(
            api_key=config.ai_api_key.strip(),
            base_url=base_url,
            timeout=timeout,
            max_retries=0,
        )
        req_kwargs: dict[str, object] = {
            "model": model,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 16,
        }
        extra_body = build_disable_thinking_extra_body(model)
        if extra_body is not None:
            req_kwargs["extra_body"] = extra_body
        start = time.perf_counter()
        client.chat.completions.create(**req_kwargs)
        latency_ms = int((time.perf_counter() - start) * 1000)
        return ConnectionTestResult(
            ok=True,
            message=f"连接成功！模型 {model} 响应正常（耗时 {latency_ms} ms）。",
            latency_ms=latency_ms,
        )
    except Exception as exc:  # noqa: BLE001 - 探测接口需捕获所有异常并转化为中文提示
        status = _extract_http_status(exc)
        if status == 401:
            msg = "认证失败（HTTP 401）：API Key 无效或已过期。"
        elif status == 402:
            msg = "账户余额不足（HTTP 402）：请检查服务商额度。"
        elif status == 404:
            msg = f"接口或模型不存在（HTTP 404）：请核对 Base URL 与模型名「{model}」。"
        elif status == 429:
            detail = str(exc).replace("\r", " ").replace("\n", " ").strip()[:80]
            msg = f"服务器繁忙或限流（HTTP 429，说明地址与 Key 已连通）：{detail}，请稍后再试。"
        else:
            exc_name = type(exc).__name__.lower()
            if isinstance(exc, TimeoutError) or "timeout" in exc_name:
                msg = "连接超时：请检查网络状况或代理设置。"
            elif "connection" in exc_name:
                msg = f"网络连接失败：无法访问 {base_url}。"
            else:
                msg = f"连接失败：{exc}"
        return ConnectionTestResult(ok=False, message=msg)
