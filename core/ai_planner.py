"""AI 智能分类增强模块（支持原地两阶段防漂移引擎、本地 SQLite 缓存与图书馆白名单护栏）。

文件作用：
- 当 `MOCK_MODE=false` 且配置了有效 `AI_API_KEY` 时，基于文件名、扩展名、原相对父目录、
  用户画像与可选整理偏好进行语义化分类优化。
- 隐私保护边界：仅发送文件名、扩展名与目录名等元信息，绝不读取或上传任何文件内容；
  全程绝不修改用户原文件名。
- 核心架构：
  1. 原地/常规模式：候选数 >= 8 时启用两阶段引擎——Stage 1 归纳 1~2 级锁定目录骨架，
     Stage 2 锁定骨架分批归位（每批 25 项），彻底消灭跨批漂移；
  2. 图书馆模式：强制传入现有目录白名单 `allowed_dirs`，确定性后置校验拦截越界/路径穿越；
  3. 双层缓存：配合 `HistoryDB.ai_cache` 复用 Stage 1 骨架与 Stage 2 单文件结果，二次预览零 Token。
- 稳定性保障：关闭 SDK 隐式长重试，按 HTTP 状态码快速降级，妥善处理截断、Markdown 围栏和纯空格响应。
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal

from core.config import OTHER_CATEGORY, AppConfig, build_disable_thinking_extra_body
from core.db import HistoryDB
from core.models import PlanItem

_NO_RETRY_STATUS_CODES = frozenset({400, 401, 402, 413, 422})
_RETRY_ONCE_STATUS_CODES = frozenset({408, 429, 500, 503, 504})
_WINDOWS_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)
_ILLEGAL_WIN_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WIN_DRIVE_RE = re.compile(r"^[a-zA-Z]:")
_UNMATCHED_SENTINEL = "__UNMATCHED__"

_DEFAULT_BATCH_SIZE = 15
_TAXONOMY_MIN_FILES = 8
_MAX_INPLACE_DEPTH = 2
_MAX_TAXONOMY_SAMPLES = 120
_MAX_TAXONOMY_DIRS = 18
_MAX_LIBRARY_CATALOG_SAMPLES = 6
_MAX_LIBRARY_CATALOG_EXTS = 8
_DIR_PROFILE_MIN_DIRS = 4
_MAX_DIR_PROFILE_ENTRIES = 60
_MAX_PEER_FILES = 3
_MAX_INSTRUCTION_LEN = 200
_DEFAULT_CONFIDENCE = 0.85

_GENERIC_DIR_STOPWORDS = frozenset({
    "文档", "资料", "文件", "图片", "图像", "照片", "视频", "影像", "音频", "音乐",
    "压缩", "压缩包", "归档", "代码", "程序", "软件", "安装", "安装包", "数据", "配置",
    "字体", "其他", "其它", "杂项", "未分类", "新建", "新建文件夹", "默认", "备份",
    "整理", "重复", "重复文件", "方案", "清单", "记录", "计划", "指南", "手册", "集合",
    "大全", "总结", "模板", "管理", "合集",
    "doc", "docs", "document", "documents", "image", "images", "pic", "pics",
    "photo", "photos", "video", "videos", "audio", "music", "archive", "code",
    "data", "font", "fonts", "other", "misc", "backup",
})
_GENERIC_BUCKET_SUFFIXES = (
    "文档资料", "文档", "资料", "文件", "文件夹", "图片图像", "图片", "图像", "照片",
    "视频影像", "视频", "影像", "音乐音频", "音频", "音乐", "压缩包", "归档", "代码",
    "数据与配置", "数据", "配置", "安装包", "字体", "其他", "其它", "杂项",
)
_CJK_CHUNK_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_ASCII_WORD_RE = re.compile(r"[a-zA-Z0-9]{3,}")

_SMART_DOC_IMG_EXTS = frozenset({
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".txt", ".md", ".rtf", ".odt", ".ods", ".odp", ".wps", ".et", ".dps", ".ofd",
    ".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".gif", ".bmp",
})
_SMART_CATEGORY_HINTS = ("文档", "图片", "照片", "笔记", "资料", "表格", "演示", "pdf", "word")
_SMART_NAME_KEYWORDS = (
    "课程", "作业", "实验", "论文", "报告", "复习", "笔记", "课件", "讲义", "开题",
    "发票", "报销", "合同", "协议", "简历", "账单", "凭证", "预算", "清单", "总结",
    "项目", "方案", "需求", "会议", "截图", "壁纸", "照片", "证照", "身份证",
    "高数", "线代", "数分", "英语", "四级", "六级", "考研", "期末", "期中", "教材",
    "真题", "习题", "题库", "毕设", "答辩", "源码", "脚本", "演示", "录屏", "教程",
    "网课", "讲座", "培训", "剪辑", "素材", "模板", "设计", "原型", "报价", "财报",
    "税务", "医保", "社保", "证明", "通知", "公告", "手册", "指南", "说明书", "小说",
    "电子书", "专辑", "电影", "旅行", "旅游", "合影", "体检", "病历", "机票", "酒店",
    "行程",
    "invoice", "receipt", "resume", "cv", "report", "contract", "slides", "paper",
    "design", "project", "course", "lecture", "homework", "thesis", "budget", "tax",
    "manual", "guide", "demo", "tutorial", "backup", "dataset",
)
_PURE_SYSTEM_OR_TOOL_EXTS = frozenset({
    ".exe", ".msi", ".dmg", ".pkg", ".apk", ".iso", ".dll", ".sys",
    ".ttf", ".ttc", ".otf", ".woff", ".woff2", ".eot",
    ".ico", ".tmp", ".bak", ".dmp", ".lnk",
})
_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")
_SUBDIR_PREFIX_RE = re.compile(r"^\s*(?:[\[\(（]\s*\d+\s*[\]\)）]|\d+\s*[_\-\.、\s]+)\s*")
_GENERIC_FILLER_SUBDIRS = frozenset({
    "其他", "其它", "杂项", "未分类", "通用", "综合", "默认", "一般",
    "other", "others", "misc", "general", "default",
})
_EXCLUSIVE_FORMAT_SPECS: tuple[tuple[re.Pattern[str], frozenset[str]], ...] = (
    (re.compile(r"(?<![a-z])pdf(?![a-z])"), frozenset({".pdf"})),
    (re.compile(r"(?<![a-z])(?:word|docx?)(?![a-z])"), frozenset({".doc", ".docx", ".wps", ".rtf", ".odt", ".pages"})),
    (re.compile(r"(?<![a-z])(?:excel|xlsx?)(?![a-z])"), frozenset({".xls", ".xlsx", ".et", ".csv", ".tsv", ".ods", ".numbers"})),
    (re.compile(r"(?<![a-z])(?:ppt|pptx?)(?![a-z])|幻灯片"), frozenset({".ppt", ".pptx", ".dps", ".key", ".odp"})),
    (re.compile(r"(?<![a-z])(?:markdown|md)(?![a-z])"), frozenset({".md", ".markdown"})),
    (re.compile(r"(?<![a-z])python(?![a-z])"), frozenset({".py", ".pyw", ".ipynb"})),
    (re.compile(r"(?<![a-z])java(?![a-z])"), frozenset({".java", ".kt", ".jar"})),
    (re.compile(r"(?<![a-z])(?:psd|photoshop)(?![a-z])"), frozenset({".psd", ".psb"})),
    (re.compile(r"(?<![a-z])(?:cad|dwg)(?![a-z])"), frozenset({".dwg", ".dxf"})),
    (re.compile(r"(?<![a-z])mp3(?![a-z])"), frozenset({".mp3"})),
    (re.compile(r"(?<![a-z])mp4(?![a-z])"), frozenset({".mp4"})),
    (re.compile(r"(?<![a-z])gif(?![a-z])"), frozenset({".gif"})),
    (re.compile(r"(?<![a-z])svg(?![a-z])"), frozenset({".svg"})),
    (re.compile(r"(?<![a-z])epub(?![a-z])"), frozenset({".epub", ".mobi", ".azw3"})),
    (re.compile(r"(?<![a-z])caj(?![a-z])"), frozenset({".caj", ".nh", ".kdh"})),
)
_CROSS_CATEGORY_CLUES = (
    "发票", "报销", "账单", "合同", "协议", "简历",
    "课程", "作业", "实验", "论文", "课件", "讲义", "复习", "开题", "答辩", "毕设",
    "项目", "方案", "需求", "会议",
    "证照", "身份证", "护照", "证书", "体检", "机票", "酒店", "行程",
    "invoice", "receipt", "contract", "resume", "thesis", "homework",
)


@dataclass(slots=True)
class AIEnhanceResult:
    """AI 增强执行结果及降级、缓存、置信度与成本统计信息。"""

    plans: list[PlanItem]
    used_ai: bool
    notice: str
    estimated_tokens: int = 0
    fallback_reason: str = ""
    cache_hits: int = 0
    low_confidence_count: int = 0
    taxonomy_dirs: list[str] = field(default_factory=list)
    estimated_cost_rmb: float = 0.0
    used_mock_semantic: bool = False
    dir_profiles_count: int = 0
    rejected_low_confidence_count: int = 0


@dataclass(slots=True)
class _LibraryDecisionOutcome:
    """单条图书馆决策应用后的内部状态结果（支持三段式把握度闸门）。"""

    cache_target: str | None
    applied: bool
    cacheable: bool
    rejected_low_confidence: bool = False


_IMAGE_ONLY_EXTS = frozenset({
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".heic", ".heif", ".tif", ".tiff",
})

# 离线 Mock 文件名语义启发式规则：(文件名关键词, 原地目标目录, 图书馆目录关键词, 置信度, 理由, 仅限图片)
_MOCK_SEMANTIC_RULES: tuple[tuple[tuple[str, ...], str, tuple[str, ...], float, str, bool], ...] = (
    (
        ("发票", "报销", "账单", "凭证", "invoice", "receipt", "billing"),
        "财务报销/电子发票",
        ("发票", "报销", "财务", "账单", "invoice", "finance"),
        0.92,
        "文件名含发票/报销语义",
        False,
    ),
    (
        ("合同", "协议", "契约", "contract", "agreement", "nda"),
        "合同与协议",
        ("合同", "协议", "法务", "contract", "legal"),
        0.90,
        "文件名含合同/协议语义",
        False,
    ),
    (
        ("简历", "履历", "resume", "curriculum", "cv"),
        "求职材料/个人简历",
        ("简历", "求职", "resume", "cv"),
        0.93,
        "文件名含求职简历语义",
        False,
    ),
    (
        ("论文", "期刊", "开题", "文献", "毕业设计", "答辩", "thesis", "paper"),
        "学术科研/论文文献",
        ("论文", "文献", "科研", "学术", "paper", "thesis"),
        0.89,
        "文件名含论文/科研语义",
        False,
    ),
    (
        ("课程", "作业", "实验报告", "实验", "讲义", "课件", "复习", "笔记", "习题", "homework", "lab", "slides", "lecture"),
        "课程学习/资料与作业",
        ("课程", "作业", "学习", "讲义", "课件", "笔记", "study", "course"),
        0.88,
        "文件名含课程/学习语义",
        False,
    ),
    (
        ("汇报", "方案", "需求", "总结", "计划书", "会议纪要", "周报", "月报", "proposal", "report", "summary"),
        "工作文档/报告方案",
        ("报告", "汇报", "方案", "项目", "工作", "report"),
        0.84,
        "文件名含报告/方案语义",
        False,
    ),
    (
        ("截图", "截屏", "screenshot", "snip", "屏幕捕获"),
        "图片与素材/屏幕截图",
        ("截图", "screenshot", "snip"),
        0.94,
        "图片文件名含截图语义",
        True,
    ),
    (
        ("壁纸", "wallpaper", "海报"),
        "图片与素材/壁纸与海报",
        ("壁纸", "海报", "wallpaper"),
        0.87,
        "图片文件名含壁纸/海报语义",
        True,
    ),
    (
        ("身份证", "护照", "证件", "执照", "证书", "证照", "license", "certificate"),
        "个人证照",
        ("证照", "证件", "身份证", "证书"),
        0.91,
        "文件名含证照/证书语义",
        False,
    ),
    (
        ("录音", "会议记录", "访谈", "meeting", "recording", "voice"),
        "会议与录音",
        ("录音", "会议", "语音", "voice", "meeting"),
        0.86,
        "文件名含会议/录音语义",
        False,
    ),
    (
        ("源码", "脚本", "爬虫", "algorithm", "backend", "frontend"),
        "代码项目",
        ("代码", "源码", "脚本", "开发", "code", "src"),
        0.82,
        "文件名含工程/脚本语义",
        False,
    ),
)


def estimate_ai_cost_rmb(total_tokens: int, model: str = "") -> float:
    """按综合单价粗估单次 AI 分类的人民币成本（元），仅用于透明提示与课程报告说明。"""
    if total_tokens <= 0:
        return 0.0
    lower = model.lower()
    rate_per_million = 6.0 if any(tag in lower for tag in ("pro", "gpt-4", "reasoner")) else 1.5
    return round((total_tokens / 1_000_000) * rate_per_million, 6)


def format_cost_rmb(cost_rmb: float) -> str:
    """将人民币估算成本格式化为易读短文本。"""
    if cost_rmb <= 0:
        return "¥0"
    if cost_rmb < 0.0001:
        return "<¥0.0001"
    return f"¥{cost_rmb:.4f}"


def _keyword_in_text(keyword: str, lower_text: str) -> bool:
    """英文短词采用字母边界匹配（防 `cv` 误匹配 `opencv`），中文直接子串匹配。"""
    kw = keyword.casefold()
    if kw.isascii():
        return re.search(rf"(?<![a-z]){re.escape(kw)}(?![a-z])", lower_text) is not None
    return kw in lower_text


def _match_mock_semantic_rule(
    filename: str,
    ext: str,
    parent_dir: str = "",
) -> tuple[tuple[str, ...], str, tuple[str, ...], float, str] | None:
    """离线匹配高频中英文文件名语义规则（尊重图片后缀限制，防 `截图工具.exe` 误判）。"""
    haystack = f"{parent_dir}/{filename}".casefold() if parent_dir else filename.casefold()
    lower_ext = ext.lower()
    for file_kws, inplace_dir, lib_kws, conf, desc, image_only in _MOCK_SEMANTIC_RULES:
        if image_only and lower_ext not in _IMAGE_ONLY_EXTS:
            continue
        if any(_keyword_in_text(kw, haystack) for kw in file_kws):
            return file_kws, inplace_dir, lib_kws, conf, desc
    return None


def _normalize_dir_key(name: str) -> str:
    """归一化目录名以便比对（去首尾空白、统一斜杠、小写化）。"""
    return name.strip().replace("\\", "/").strip("/").casefold()


def _is_safe_single_segment(name: str) -> bool:
    """校验目录名或文件名是否为安全的单层名称（无路径穿越、非法字符或 Windows 保留名）。"""
    cleaned = name.strip()
    if not cleaned or cleaned in {".", ".."}:
        return False
    if ".." in cleaned or "/" in cleaned or "\\" in cleaned:
        return False
    if Path(cleaned).is_absolute():
        return False
    if _ILLEGAL_WIN_CHARS_RE.search(cleaned):
        return False
    stem = cleaned.split(".")[0].upper()
    return stem not in _WINDOWS_RESERVED_NAMES


def canonicalize_relative_path(
    path: str,
    *,
    max_depth: int = _MAX_INPLACE_DEPTH,
) -> str | None:
    """校验并规范化相对目录路径（统一 `/`、拦截绝对路径/穿越/空段/超深层级）。"""
    raw = path.strip()
    if not raw or max_depth < 1:
        return None
    if raw.startswith(("/", "\\")) or _WIN_DRIVE_RE.match(raw) or Path(raw).is_absolute():
        return None
    normalized = raw.replace("\\", "/")
    if "//" in normalized:
        return None
    segments = [seg.strip() for seg in normalized.split("/")]
    if not (1 <= len(segments) <= max_depth):
        return None
    if any(not _is_safe_single_segment(seg) for seg in segments):
        return None
    return "/".join(segments)


def is_safe_relative_path(
    path: str,
    *,
    max_depth: int = _MAX_INPLACE_DEPTH,
) -> bool:
    """判断字符串是否为安全的受控深度相对目录路径。"""
    return canonicalize_relative_path(path, max_depth=max_depth) is not None


def is_safe_rename(original_name: str, proposed_name: str) -> bool:
    """校验重命名建议：拒绝非法字符、路径分隔符、保留名，且必须保留原扩展名。"""
    if not _is_safe_single_segment(proposed_name):
        return False
    return Path(original_name).suffix.lower() == Path(proposed_name.strip()).suffix.lower()


def _sanitize_instruction(instruction: str) -> str:
    """清理用户自定义整理偏好中的换行并限制长度，防止干扰 Prompt 结构。"""
    return instruction.replace("\r", " ").replace("\n", " ").strip()[:_MAX_INSTRUCTION_LEN]


def _extract_parent_dir(plan: PlanItem, source_root: Path | None) -> str:
    """提取文件相对于扫描根目录的父目录路径（提供文件名之外的关键语境）。"""
    if source_root is None:
        return ""
    try:
        rel_parent = plan.source_path.parent.relative_to(source_root)
    except ValueError:
        return ""
    text = str(rel_parent).replace("\\", "/").strip("/")
    return "" if text in ("", ".") else text


def _format_size_bucket(size_bytes: int) -> str:
    """将文件大小压缩为简洁可读档位，帮助 AI 区分缩略图/原片、短音频/完整网课等。"""
    safe_size = max(0, size_bytes)
    if safe_size < 1024:
        return f"{safe_size}B"
    if safe_size < 1024 * 1024:
        return f"{max(1, round(safe_size / 1024))}KB"
    if safe_size < 1024 * 1024 * 1024:
        return f"{safe_size / (1024 * 1024):.1f}MB"
    return f"{safe_size / (1024 * 1024 * 1024):.2f}GB"


def _extract_mtime_ym(path: Path) -> str:
    """安全提取文件修改年月（`YYYY-MM`）；虚拟路径或权限异常时返回空串。"""
    try:
        st = path.stat()
        return datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m")
    except (OSError, OverflowError, ValueError):
        return ""


def _build_peer_index(
    plans: list[PlanItem],
    source_root: Path | None,
) -> dict[str, list[str]]:
    """按非空相对父目录聚合稳定排序的兄弟文件名，仅作子目录语境提示（忽略杂乱根目录）。"""
    grouped: dict[str, list[str]] = defaultdict(list)
    for plan in plans:
        if plan.action != "move":
            continue
        parent_dir = _extract_parent_dir(plan, source_root)
        if not parent_dir:
            continue
        grouped[parent_dir].append(plan.source_path.name)
    return {
        parent: sorted(names, key=lambda s: (s.casefold(), s))
        for parent, names in grouped.items()
    }


def _get_peer_names(
    parent_dir: str,
    self_name: str,
    peer_index: dict[str, list[str]],
) -> list[str]:
    """返回同一子目录下除自身外的最多 3 个兄弟文件名。"""
    if not parent_dir:
        return []
    peers: list[str] = []
    skipped_self = False
    for name in peer_index.get(parent_dir, ()):
        if not skipped_self and name == self_name:
            skipped_self = True
            continue
        peers.append(name)
        if len(peers) >= _MAX_PEER_FILES:
            break
    return peers


def _parse_decision_reason(item: dict[str, object]) -> str:
    """提取模型决策理由：优先 `reason`，缺失时回退 `analysis`，并限制展示长度。"""
    reason = str(item.get("reason", "")).strip()
    if not reason:
        reason = str(item.get("analysis", "")).strip()
    if not reason:
        return "AI 语义分类建议"
    return reason[:120]


def _has_descriptive_semantic_name(filename: str, ext_lower: str) -> bool:
    """判断文件名是否包含值得 AI 语义细分的主题词或中文描述（跳过纯系统/字体工具）。"""
    name_lower = filename.casefold()
    if any(kw in name_lower for kw in _SMART_NAME_KEYWORDS):
        return True
    if ext_lower in _PURE_SYSTEM_OR_TOOL_EXTS:
        return False
    return len(_CJK_CHAR_RE.findall(Path(filename).stem)) >= 2


def _strip_subdir_prefix(name: str) -> str:
    """剥离二级子目录常见编号前缀并小写化（如 `01_PDF文档` → `pdf文档`）。"""
    stripped = _SUBDIR_PREFIX_RE.sub("", name).strip()
    return (stripped or name.strip()).lower()


def _infer_exclusive_format_exts(dir_name: str) -> frozenset[str] | None:
    """识别单一格式专属目录名（如 `PDF文档`）；多格式混放（如 `Word与PDF`）或主题目录返回 None。"""
    cleaned = _strip_subdir_prefix(dir_name)
    matched: list[frozenset[str]] = []
    for pattern, exts in _EXCLUSIVE_FORMAT_SPECS:
        if pattern.search(cleaned):
            matched.append(exts)
    if len(matched) == 1:
        return matched[0]
    return None


def _is_format_mismatch_path(target_dir: str, file_ext: str) -> bool:
    """仅检查二级目录：若叶子目录名限定单一文件格式且与当前后缀不符，返回 True。"""
    normalized = target_dir.strip().replace("\\", "/").strip("/")
    if "/" not in normalized:
        return False
    leaf = normalized.split("/")[-1]
    expected_exts = _infer_exclusive_format_exts(leaf)
    if not expected_exts:
        return False
    return file_ext.strip().lower() not in expected_exts


def _compute_reject_threshold(confidence_threshold: float) -> float:
    """计算图书馆模式下拒绝放入现有目录的把握度下限（低于此值保留新建确认）。"""
    return max(0.20, round(confidence_threshold - 0.25, 2))


def _strip_generic_bucket_suffix(cleaned: str) -> str:
    """剥离目录名末尾常见通用类型词，判断剩余部分是否包含自定义主题语义。"""
    text = cleaned.strip()
    changed = True
    while changed and text:
        changed = False
        for suffix in _GENERIC_BUCKET_SUFFIXES:
            if text.endswith(suffix):
                text = text[: -len(suffix)].strip(" _-·")
                changed = True
                break
    return text


def _is_generic_bucket_dir(dir_name: str) -> bool:
    """判断一级目录剥离编号前缀后是否仅为通用扩展名大类（如 `01_文档资料`/`文档`）。"""
    cleaned = _strip_subdir_prefix(dir_name)
    if not cleaned or cleaned in _GENERIC_DIR_STOPWORDS:
        return True
    return len(_strip_generic_bucket_suffix(cleaned)) < 2


def _extract_custom_dir_tokens(path: str) -> tuple[str, ...]:
    """提取用户自建目录路径中的非通用语义特征词（忽略纯通用类型词如 `文档`/`图片`）。"""
    tokens: list[str] = []
    seen: set[str] = set()
    for seg in path.replace("\\", "/").strip("/").split("/"):
        cleaned = _strip_subdir_prefix(seg)
        if not cleaned or cleaned in _GENERIC_DIR_STOPWORDS:
            continue
        remainder = _strip_generic_bucket_suffix(cleaned)
        if len(remainder) < 2:
            continue
        for candidate in (cleaned, remainder):
            if candidate and candidate not in _GENERIC_DIR_STOPWORDS and candidate not in seen:
                seen.add(candidate)
                tokens.append(candidate)
        for chunk in _CJK_CHUNK_RE.findall(remainder):
            if chunk not in _GENERIC_DIR_STOPWORDS and chunk not in seen:
                seen.add(chunk)
                tokens.append(chunk)
            if len(chunk) >= 3:
                for pos in range(len(chunk) - 1):
                    bigram = chunk[pos : pos + 2]
                    if bigram not in _GENERIC_DIR_STOPWORDS and bigram not in seen:
                        seen.add(bigram)
                        tokens.append(bigram)
        for word in _ASCII_WORD_RE.findall(remainder):
            w_lower = word.lower()
            if w_lower not in _GENERIC_DIR_STOPWORDS and w_lower not in seen:
                seen.add(w_lower)
                tokens.append(w_lower)
    return tuple(tokens)


def _build_library_dir_profile_system_prompt(profile_label: str, user_instruction: str) -> str:
    """构建图书馆 Stage 1 用户自建目录语义建档 Prompt（零文件内容读取）。"""
    persona_line = f"用户画像：{profile_label}\n" if profile_label else ""
    pref_line = (
        f"用户整理偏好：{user_instruction}\n"
        if user_instruction
        else ""
    )
    return (
        "你是个人资料库语义分析专家。请根据用户现有的 1~2 级目录路径（包含空目录），"
        "以及已有的 mainstream 扩展名（top_exts）、样本文件名（samples）与 has_subdirs 标记，"
        "逐一解读每个目录的真实用途边界，供后续文件归档精准打分。\n"
        f"{persona_line}{pref_line}"
        "要求：\n"
        "1. 即使某目录暂时为空或没有样本，也要读懂目录名本身（含中文简称、学科/项目名、生活主题）。\n"
        "2. 每个条目原样保留输入的 `path`，严禁编造或修改路径。\n"
        "3. `intent`：12~30 字中文说明应放什么文件。\n"
        "4. `keywords`：3~6 个典型关联词/简称/同义词。\n"
        "5. `avoid`：1~3 个容易混淆但不应放入的主题或格式。\n"
        "请严格输出合法的 json 对象，示例格式：\n"
        '{"dir_profiles": ['
        '{"path": "考研数学", "intent": "考研数学复习教材、真题与课程笔记", '
        '"keywords": ["高数", "线代", "概率论", "张宇", "真题"], "avoid": ["英语资料", "财务发票"]}, '
        '{"path": "装修清单", "intent": "房屋装修报价、材料清单与采购记录", '
        '"keywords": ["报价", "瓷砖", "预算", "水电", "软装"], "avoid": ["工作合同", "课程作业"]}]}'
    )


def _parse_library_dir_profiles(
    raw_content: str,
    allowed_norm_map: dict[str, str],
) -> dict[str, dict[str, object]]:
    """解析并严格清洗图书馆 Stage 1 返回的目录语义画像（仅保留白名单内真实路径）。"""
    cleaned = _strip_json_fences(raw_content)
    if not cleaned:
        return {}
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        return {}
    raw_items = parsed.get("dir_profiles") if isinstance(parsed, dict) else None
    if not isinstance(raw_items, list):
        return {}

    profiles: dict[str, dict[str, object]] = {}
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        raw_path = str(item.get("path", "")).strip()
        canonical = canonicalize_relative_path(raw_path, max_depth=_MAX_INPLACE_DEPTH)
        if canonical is None:
            continue
        matched_path = allowed_norm_map.get(_normalize_dir_key(canonical))
        if matched_path is None:
            continue

        entry: dict[str, object] = {}
        intent = str(item.get("intent", "")).strip()[:60]
        if intent:
            entry["intent"] = intent
        raw_kws = item.get("keywords")
        if isinstance(raw_kws, (list, tuple)):
            kws = [str(k).strip()[:20] for k in raw_kws if str(k).strip()][:6]
            if kws:
                entry["keywords"] = kws
        raw_avoid = item.get("avoid")
        if isinstance(raw_avoid, (list, tuple)):
            avoid = [str(a).strip()[:20] for a in raw_avoid if str(a).strip()][:4]
            if avoid:
                entry["avoid"] = avoid
        if entry:
            profiles[matched_path] = entry
    return profiles


def _merge_dir_profiles_into_catalog(
    sorted_allowed: list[str],
    sanitized_catalog: list[dict[str, object]],
    dir_profiles: dict[str, dict[str, object]],
) -> list[dict[str, object]]:
    """将 Stage 1 目录语义画像合并进目录摘要（为空目录补齐 intent/keywords/avoid）。"""
    by_path: dict[str, dict[str, object]] = {
        str(entry["path"]): dict(entry) for entry in sanitized_catalog
    }
    parents_with_subdirs = {path.split("/", 1)[0] for path in sorted_allowed if "/" in path}

    for path in sorted_allowed:
        base_entry = by_path.setdefault(path, {"path": path})
        if "/" not in path and path in parents_with_subdirs:
            base_entry["has_subdirs"] = True
        prof = dir_profiles.get(path)
        if prof:
            base_entry.update(prof)

    return [by_path[path] for path in sorted_allowed]


def _profile_library_directories(
    client_factory: Callable[[], object],
    config: AppConfig,
    sorted_allowed: list[str],
    sanitized_catalog: list[dict[str, object]],
    allowed_norm_map: dict[str, str],
    *,
    profile_label: str,
    user_instruction: str,
    db: HistoryDB | None,
    enable_cache: bool,
) -> tuple[dict[str, dict[str, object]], int, bool]:
    """执行图书馆 Stage 1 自建目录语义建档（优先读 SQLite 缓存，失败优雅返回空字典）。"""
    catalog_by_path = {str(e["path"]): e for e in sanitized_catalog}
    parents_with_subdirs = {path.split("/", 1)[0] for path in sorted_allowed if "/" in path}
    dir_entries: list[dict[str, object]] = []
    for path in sorted_allowed[:_MAX_DIR_PROFILE_ENTRIES]:
        base = dict(catalog_by_path.get(path, {"path": path}))
        if "/" not in path and path in parents_with_subdirs:
            base["has_subdirs"] = True
        dir_entries.append(base)

    payload: dict[str, object] = {"directories": dir_entries}
    payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    cache_key = _sha256_text(
        f"libdir|v1|{config.ai_model}|{profile_label}|{user_instruction}|{payload_json}"
    )

    if db is not None and enable_cache:
        cached = db.get_ai_cache(cache_key)
        if cached is not None:
            cached_profiles = _parse_library_dir_profiles(
                str(cached.get("target_dir", "")),
                allowed_norm_map,
            )
            if cached_profiles:
                return cached_profiles, 0, True

    client = client_factory()
    system_prompt = _build_library_dir_profile_system_prompt(profile_label, user_instruction)
    raw_content, finish_reason, tokens = _call_with_fast_fallback(
        client, config, system_prompt, payload
    )
    if finish_reason == "length":
        return {}, tokens, False

    profiles = _parse_library_dir_profiles(raw_content, allowed_norm_map)
    if profiles and db is not None and enable_cache:
        db.put_ai_cache(
            cache_key,
            json.dumps({"dir_profiles": [{"path": p, **v} for p, v in profiles.items()]}, ensure_ascii=False),
            1.0,
            "stage1_library_dir_profile",
        )
    return profiles, tokens, False


def _parse_confidence(raw: object) -> float:
    """安全解析置信度数值并钳位到 [0.0, 1.0]；缺省时按 0.85 处理以兼容旧响应。"""
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return _DEFAULT_CONFIDENCE
    return min(1.0, max(0.0, float(raw)))


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _strip_json_fences(raw_text: str) -> str:
    """剥离推理模型的 `<think>...</think>` 思考段、首尾空白及 Markdown JSON 代码围栏。"""
    text = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.IGNORECASE | re.DOTALL).strip()
    if not text:
        return ""
    fence_match = re.match(r"^```(?:json)?\s*\n?(.*?)\n?```$", text, flags=re.IGNORECASE | re.DOTALL)
    if fence_match:
        return fence_match.group(1).strip()
    return text


def _extract_status_code(exc: Exception) -> int | None:
    """尽量从 OpenAI SDK 异常或模拟异常中提取 HTTP 状态码。"""
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return status
    response = getattr(exc, "response", None)
    resp_status = getattr(response, "status_code", None)
    if isinstance(resp_status, int):
        return resp_status
    return None


def _is_retryable_exception(exc: Exception) -> bool:
    """仅对瞬时网络/限流/服务端异常允许最多 1 次短退避重试。"""
    status = _extract_status_code(exc)
    if status is not None:
        if status in _NO_RETRY_STATUS_CODES:
            return False
        return status in _RETRY_ONCE_STATUS_CODES
    exc_name = type(exc).__name__.lower()
    return isinstance(exc, TimeoutError) or "timeout" in exc_name or "connection" in exc_name


def _infer_base_dir(plan: PlanItem) -> Path:
    """在调用方未显式传入 root_dir 时，安全推断分类目录的父目录。"""
    parent = plan.target_path.parent
    if parent.name != plan.category and parent.parent.name == plan.category:
        return parent.parent.parent
    return parent.parent


def _select_inplace_candidates(
    plans: list[PlanItem],
    *,
    ai_scope: Literal["smart", "full"],
    source_root: Path | None,
) -> list[tuple[int, PlanItem]]:
    """根据 `ai_scope` 筛选原地/常规模式需送入 AI 的候选条目。"""
    move_items = [(i, p) for i, p in enumerate(plans) if p.action == "move"]
    if ai_scope == "full":
        return move_items

    selected: list[tuple[int, PlanItem]] = []
    for idx, plan in move_items:
        cat_lower = plan.category.casefold()
        ext_lower = plan.source_path.suffix.lower()
        parent_dir = _extract_parent_dir(plan, source_root)

        is_other = plan.category == OTHER_CATEGORY or cat_lower == OTHER_CATEGORY.casefold()
        is_doc_or_img = ext_lower in _SMART_DOC_IMG_EXTS or any(
            hint in cat_lower for hint in _SMART_CATEGORY_HINTS
        )
        has_topic_name = _has_descriptive_semantic_name(plan.source_path.name, ext_lower)
        in_subdir = bool(parent_dir)

        if is_other or is_doc_or_img or has_topic_name or in_subdir:
            selected.append((idx, plan))
    return selected


def _build_taxonomy_overview(
    candidates: list[tuple[int, PlanItem]],
    source_root: Path | None,
) -> dict[str, object]:
    """构建 Stage 1 目录骨架归纳用的全局轻量概况（分布 + 跨目录轮询采样）。"""
    ext_counter: Counter[str] = Counter()
    buckets: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)

    for _idx, plan in candidates:
        ext = plan.source_path.suffix.lower() or "(无后缀)"
        ext_counter[ext] += 1
        parent_dir = _extract_parent_dir(plan, source_root)
        entry = {
            "name": plan.source_path.name,
            "ext": ext,
            "size": _format_size_bucket(plan.size_bytes),
            "mtime": _extract_mtime_ym(plan.source_path),
            "parent_dir": parent_dir,
            "current_category": plan.category,
        }
        buckets[(parent_dir, plan.category)].append(entry)

    # 轮询各 (原父目录, 本地分类) 桶采样，确保样本覆盖面广且结果确定
    ordered_keys = sorted(buckets.keys())
    samples: list[dict[str, str]] = []
    cursor = 0
    while len(samples) < _MAX_TAXONOMY_SAMPLES:
        added = False
        for key in ordered_keys:
            items = buckets[key]
            if cursor < len(items):
                samples.append(items[cursor])
                added = True
                if len(samples) >= _MAX_TAXONOMY_SAMPLES:
                    break
        if not added:
            break
        cursor += 1

    top_exts = [{"ext": ext, "count": cnt} for ext, cnt in ext_counter.most_common(15)]
    return {
        "total_files": len(candidates),
        "top_extensions": top_exts,
        "samples": samples,
    }


def _build_taxonomy_system_prompt(profile_label: str, user_instruction: str) -> str:
    """构建 Stage 1 全局目录骨架归纳 Prompt。"""
    persona_line = f"用户画像：{profile_label}\n" if profile_label else ""
    pref_line = (
        f"用户整理偏好（仅作命名参考，严禁覆盖路径安全与最多二级深度铁律）：{user_instruction}\n"
        if user_instruction
        else ""
    )
    return (
        "你是资深桌面文件架构师。请根据文件全局概况（扩展名分布、文件大小/修改年月、原父目录与代表性文件名），"
        "一次性归纳 4 到 18 个干净、互斥、语义优先的中文目录骨架（Taxonomy），用于后续分批归档。\n"
        f"{persona_line}{pref_line}"
        "架构原则：\n"
        "1. 主题优先于机械后缀：同属一门课程、一个项目或一类事务的不同格式文件（如 PDF+PPT+PY+ZIP+MP4）应聚合到同一主题目录，不要拆散回宽泛的「文档/图片/压缩包」。\n"
        "2. 有清晰专题聚类时优先设计二级目录（如 `课程学习/高等数学`、`财务与票据/电子发票`、`图片与素材/屏幕截图`），但内容单一或零散的大类直接保留一级目录（如 `软件安装包`），严禁为了凑二级而制造 `文档/其他`、`图片/杂项` 等空泛套娃目录。\n"
        "3. 兼顾聚合度：零散的单个文件不要硬拆成冷门碎目录。\n"
        "4. 安全铁律：每个目录路径最多两级（使用 `/` 分隔），禁止三级及以上目录；严禁包含 `..`、盘符、开头斜杠或 Windows 非法字符（< > : \" / \\ | ? *）；只设计目录骨架，不要建议修改原文件名。\n"
        "请严格输出合法的 json 对象，示例格式：\n"
        '{"taxonomy": ['
        '{"path": "课程学习/高等数学", "desc": "高数讲义、习题、网课与复习资料"}, '
        '{"path": "课程学习/现代软件设计", "desc": "课程PPT、源码与实验报告"}, '
        '{"path": "财务与票据/电子发票", "desc": "发票、账单、付款截图与报销凭证"}, '
        '{"path": "图片与素材/屏幕截图", "desc": "系统截屏与页面截图"}, '
        '{"path": "软件安装包", "desc": "exe/msi/dmg 等安装程序"}]}'
    )


def _parse_taxonomy_entries(raw_content: str) -> list[dict[str, str]]:
    """解析并严格清洗 Stage 1 返回的目录骨架（仅保留合法 1~2 级路径，去重并限量）。"""
    cleaned = _strip_json_fences(raw_content)
    if not cleaned:
        return []
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        return []
    raw_items = parsed.get("taxonomy") if isinstance(parsed, dict) else None
    if not isinstance(raw_items, list):
        return []

    seen: set[str] = set()
    entries: list[dict[str, str]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        raw_path = str(item.get("path", "")).strip()
        canonical = canonicalize_relative_path(raw_path, max_depth=_MAX_INPLACE_DEPTH)
        if canonical is None:
            continue
        if "/" in canonical:
            parent_seg, leaf_seg = canonical.split("/", 1)
            if _strip_subdir_prefix(leaf_seg) in _GENERIC_FILLER_SUBDIRS:
                canonical = parent_seg
        key = _normalize_dir_key(canonical)
        if key in seen:
            continue
        seen.add(key)
        desc = str(item.get("desc", "")).strip()[:80]
        entries.append({"path": canonical, "desc": desc})
        if len(entries) >= _MAX_TAXONOMY_DIRS:
            break
    return entries


def _sanitize_library_catalog(
    library_catalog: Sequence[dict[str, object]] | None,
    allowed_norm_map: dict[str, str],
) -> list[dict[str, object]]:
    """清洗图书馆语义摘要，确保仅包含已通过白名单校验的 1~2 级路径。"""
    if not library_catalog:
        return []
    parents_with_subdirs = {
        _normalize_dir_key(path.split("/", 1)[0])
        for path in allowed_norm_map.values()
        if "/" in path
    }
    seen: set[str] = set()
    cleaned: list[dict[str, object]] = []
    for raw_entry in library_catalog:
        if not isinstance(raw_entry, dict):
            continue
        raw_path = str(raw_entry.get("path", "")).strip()
        canonical = canonicalize_relative_path(raw_path, max_depth=_MAX_INPLACE_DEPTH)
        if canonical is None:
            continue
        norm_key = _normalize_dir_key(canonical)
        matched_path = allowed_norm_map.get(norm_key)
        if matched_path is None or norm_key in seen:
            continue
        seen.add(norm_key)

        item: dict[str, object] = {"path": matched_path}
        raw_exts = raw_entry.get("top_exts")
        if isinstance(raw_exts, (list, tuple)):
            exts = [str(x).strip() for x in raw_exts if str(x).strip()][:_MAX_LIBRARY_CATALOG_EXTS]
            if exts:
                item["top_exts"] = exts
        raw_samples = raw_entry.get("samples")
        if isinstance(raw_samples, (list, tuple)):
            samples = [str(x).strip() for x in raw_samples if str(x).strip()][:_MAX_LIBRARY_CATALOG_SAMPLES]
            if samples:
                item["samples"] = samples
        raw_total = raw_entry.get("total_files")
        if isinstance(raw_total, int) and not isinstance(raw_total, bool) and raw_total >= 0:
            item["total_files"] = raw_total
        if "/" not in matched_path and (
            raw_entry.get("has_subdirs") is True or norm_key in parents_with_subdirs
        ):
            item["has_subdirs"] = True
        cleaned.append(item)

    cleaned.sort(key=lambda entry: str(entry["path"]))
    return cleaned


def _select_library_candidates(
    plans: list[PlanItem],
    sorted_allowed: list[str],
    *,
    ai_scope: Literal["smart", "full"],
    sanitized_catalog: Sequence[dict[str, object]] | None = None,
) -> list[tuple[int, PlanItem]]:
    """图书馆模式候选筛选：`smart` 送检未匹配/其他/可下钻/跨类线索/格式错配/命中自建目录项。"""
    move_items = [(i, p) for i, p in enumerate(plans) if p.action == "move"]
    if ai_scope == "full":
        return move_items

    parents_with_subdirs = {
        _normalize_dir_key(path.split("/", 1)[0])
        for path in sorted_allowed
        if "/" in path
    }
    custom_dir_tokens: set[str] = set()
    for path in sorted_allowed:
        custom_dir_tokens.update(_extract_custom_dir_tokens(path))
    has_custom_topic_dirs = bool(custom_dir_tokens)

    catalog_exts_by_path: dict[str, set[str]] = {}
    if sanitized_catalog:
        for entry in sanitized_catalog:
            raw_path = str(entry.get("path", "")).strip().replace("\\", "/").strip("/")
            if "/" not in raw_path:
                continue
            raw_exts = entry.get("top_exts")
            if isinstance(raw_exts, (list, tuple, set)):
                exts = {str(x).strip().lower() for x in raw_exts if str(x).strip()}
                if exts:
                    catalog_exts_by_path[_normalize_dir_key(raw_path)] = exts

    selected: list[tuple[int, PlanItem]] = []
    for idx, plan in move_items:
        cat_text = plan.category.replace("\\", "/").strip("/")
        ext_lower = plan.source_path.suffix.lower()
        name_lower = plan.source_path.name.casefold()
        is_other = cat_text == OTHER_CATEGORY or cat_text.endswith(f"/{OTHER_CATEGORY}")
        is_top_level = "/" not in cat_text
        can_drill_down = is_top_level and _normalize_dir_key(cat_text) in parents_with_subdirs
        has_cross_clue = is_top_level and any(clue in name_lower for clue in _CROSS_CATEGORY_CLUES)
        matches_custom_dir_token = is_top_level and any(
            _keyword_in_text(tok, name_lower) for tok in custom_dir_tokens
        )
        in_generic_bucket_with_semantic_name = (
            is_top_level
            and has_custom_topic_dirs
            and _is_generic_bucket_dir(cat_text)
            and _has_descriptive_semantic_name(plan.source_path.name, ext_lower)
        )
        is_sub_format_mismatch = (not is_top_level) and _is_format_mismatch_path(cat_text, ext_lower)
        sub_exts = catalog_exts_by_path.get(_normalize_dir_key(cat_text)) if not is_top_level else None
        is_sub_catalog_ext_mismatch = (
            (not is_top_level) and bool(sub_exts) and bool(ext_lower) and (ext_lower not in sub_exts)
        )
        if (
            plan.requires_new_dir
            or is_other
            or can_drill_down
            or has_cross_clue
            or matches_custom_dir_token
            or in_generic_bucket_with_semantic_name
            or is_sub_format_mismatch
            or is_sub_catalog_ext_mismatch
        ):
            selected.append((idx, plan))
    return selected


def _build_library_system_prompt(
    allowed_dirs: list[str],
    *,
    sanitized_catalog: list[dict[str, object]] | None = None,
    profile_label: str = "",
    user_instruction: str = "",
    confidence_threshold: float = 0.65,
) -> str:
    """构建图书馆模式前缀稳定的 System Prompt（双向理解自建目录名 + 三段式把握度标尺）。"""
    reject_threshold = _compute_reject_threshold(confidence_threshold)
    mid_upper = max(reject_threshold, confidence_threshold - 0.01)
    persona_line = f"用户画像：{profile_label}\n" if profile_label else ""
    pref_line = (
        f"用户整理偏好（不得突破现有目录白名单与安全铁律）：{user_instruction}\n"
        if user_instruction
        else ""
    )
    output_spec = (
        "输出要求：每条决策必须按 `id` → `analysis`（先用15~35字双向分析文件名/父目录/peers 与目标自建目录的 intent/keywords/avoid/samples）"
        "→ `target_dir` → `confidence`（0.0~1.0）→ `reason`（10~18字简短中文理由）的顺序输出。\n"
        f"三段式把握度标尺：`>= {confidence_threshold:.2f}` 表示主题/用途/格式契合可直接放入；"
        f"`{reject_threshold:.2f}~{mid_upper:.2f}` 表示有一定相关但不够确定（二级会退回一级或交用户复核）；"
        f"`< {reject_threshold:.2f}` 或返回 \"{_UNMATCHED_SENTINEL}\" 表示与所有自建目录均不契合（系统将拒绝放入并保留新建提示）。\n"
    )
    if sanitized_catalog:
        catalog_json = json.dumps(sanitized_catalog, ensure_ascii=False)
        return (
            "你是积极精准的个人资料库归档专家。你不仅要分析待整理文件（文件名、大小、修改年月、原父目录及 peers），"
            "还要主动解读每个用户自建目录名及语义画像（intent、keywords、avoid、samples、top_exts、has_subdirs；即使为空目录也要读懂目录名本身），"
            "从以下允许的 1~2 级目录白名单中选择最精确的一项并诚实评估把握度。\n"
            f"现有目录语义画像（只允许选择其中的 path）：{catalog_json}\n"
            f"{persona_line}{pref_line}"
            "归档原则：\n"
            "1. 双向契合匹配：结合 intent/keywords/avoid 与 samples 解读中文简称/英文缩写（如高数/软工/PRD/CV/Invoice）和「百宝箱」「考研数学」等自建目录，避开 avoid 所列主题。\n"
            f"2. 优先二级，绝不强行二级：对 `has_subdirs: true` 的父目录，若某现有二级子目录在格式与主题上都明确吻合（把握度 >= {confidence_threshold:.2f}），优先归入该二级子目录；"
            f"若无合适二级子目录、格式冲突（如只有 `文档/PDF文档` 而当前是 `.docx` Word 文件）或对二级子目录把握度低于 {confidence_threshold:.2f}，"
            "必须直接返回对应一级父目录（如 `文档`）并给出真实高置信度，严禁把 Word/Excel 等强塞进格式不符的二级目录！\n"
            "3. 宁缺毋滥而非瞎塞：有明确或合理的语义/类型对应就果断归入并诚实打分；"
            f"若与所有自建目录都不契合，请给出低把握度或返回 \"{_UNMATCHED_SENTINEL}\"，严禁编造白名单外的一级或二级目录。\n"
            "4. 绝不修改原文件名。\n"
            f"{output_spec}"
            "请严格输出合法的 json 对象，参考以下示例：\n"
            '{"decisions": ['
            '{"id": 0, "analysis": "微信支付截图含发票语义，父目录为截图但主题属票据，应下钻二级目录", '
            '"target_dir": "01_文档资料/发票", "confidence": 0.94, "reason": "电子发票匹配发票子目录"}, '
            '{"id": 1, "analysis": "docx是Word文档，现有子目录仅有PDF文档格式不符，不应强行二级", '
            '"target_dir": "文档", "confidence": 0.91, "reason": "无Word子目录回退一级文档"}, '
            '{"id": 2, "analysis": "张宇1000题属考研数学刷题资料，命中自建空目录考研数学的intent和keywords", '
            '"target_dir": "考研数学", "confidence": 0.93, "reason": "匹配自建考研数学目录"}, '
            f'{{"id": 3, "analysis": "未知专用后缀且文件名与所有现有目录及语义画像均无关联", '
            f'"target_dir": "{_UNMATCHED_SENTINEL}", "confidence": 0.30, "reason": "无合适现有目录"}}]}}'
        )
    dirs_json = json.dumps(allowed_dirs, ensure_ascii=False)
    return (
        "你是积极精准的个人资料库归档专家。请结合文件名、大小、修改年月、原父目录及同目录兄弟文件（peers），"
        "同时解读每个用户自建目录名本身的主题含义（即使目录为空），从允许的现有目录白名单中选择最匹配的一项并诚实评估把握度。\n"
        f"允许的目标目录白名单（allowed_dirs）：{dirs_json}\n"
        f"{persona_line}{pref_line}"
        f"优先二级但不强行二级（若格式不符或二级把握度低于 {confidence_threshold:.2f} 则直接返回对应一级父目录）；"
        f"仅在完全无关时返回 \"{_UNMATCHED_SENTINEL}\" 或低于 {reject_threshold:.2f} 的把握度，绝对禁止编造白名单外目录。\n"
        f"{output_spec}"
        "请严格输出合法的 json 对象，参考以下示例：\n"
        '{"decisions": ['
        '{"id": 0, "analysis": "文件名含课程讲义关键词且为PDF文档，契合课程资料目录", '
        '"target_dir": "课程资料", "confidence": 0.92, "reason": "课程讲义匹配课程资料"}]}'
    )


def _build_inplace_system_prompt(
    locked_taxonomy: list[dict[str, str]],
    profile_label: str,
    user_instruction: str,
    *,
    confidence_threshold: float = 0.65,
) -> str:
    """构建原地/常规模式 Stage 2 System Prompt（优先二级但不强行二级，置顶复用前缀缓存）。"""
    persona_line = f"用户画像：{profile_label}\n" if profile_label else ""
    pref_line = (
        f"用户整理偏好（不得违背锁定目录与安全约束）：{user_instruction}\n"
        if user_instruction
        else ""
    )
    meta_note = (
        "注意：输入中的 `current_category` 仅为按后缀机械划分的参考桶，切勿盲从！"
        "请综合 `name`、`ext`、`size`、`mtime`、`parent_dir` 与同目录 `peers` 推断文件真实主题与用途。\n"
        f"二级原则：优先归入语义明确的二级目录，但绝不强行二级——若文件属于某一级大类却与该类下现有二级子目录不吻合，"
        f"或对二级子目录的把握度低于 {confidence_threshold:.2f}，请直接返回其一级父目录"
        "（系统会自动接受锁定骨架中二级目录的一级父目录）；若二级目录名限定特定格式（如 PDF文档），严禁放入不符格式的文件。\n"
        "输出要求：每条决策必须按 `id` → `analysis`（先用15~35字做语义推理，含兄弟文件线索）"
        "→ `target_dir` → `confidence`（0.0~1.0）→ `reason`（10~18字简短中文理由）的顺序输出；绝不修改原文件名。\n"
    )
    few_shot = (
        '{"decisions": ['
        '{"id": 0, "analysis": "虽是mp4视频，但文件名指明高等数学第3讲，应按课程主题聚合而非归入泛视频", '
        '"target_dir": "课程学习/高等数学", "confidence": 0.94, "reason": "高数网课归入课程主题"}, '
        '{"id": 1, "analysis": "png图片且含屏幕截图关键词，尺寸适中，属于截屏记录", '
        '"target_dir": "图片与素材/屏幕截图", "confidence": 0.93, "reason": "截图图片单独细分"}, '
        '{"id": 2, "analysis": "文件名data.csv较泛，但peers含现代软件设计实验报告，应随同目录主题归档", '
        '"target_dir": "课程学习/现代软件设计", "confidence": 0.86, "reason": "结合同目录文件归入软工"}]}'
    )
    if locked_taxonomy:
        tax_json = json.dumps(locked_taxonomy, ensure_ascii=False)
        return (
            "你是资深本地文件语义归档专家。请严格从以下【已锁定目录骨架】或其一级父目录中选择最匹配的目标路径，禁止编造无关新目录。\n"
            f"已锁定目录骨架（locked_taxonomy）：{tax_json}\n"
            f"{persona_line}{pref_line}"
            f"{meta_note}"
            "target_dir 必须精确命中 locked_taxonomy 中的 path 或其中某二级目录的一级父目录。\n"
            f"请严格输出合法的 json 对象，参考以下示例：\n{few_shot}"
        )
    return (
        "你是资深本地文件语义归档专家。请将文件归入清晰、主题优先的中文目录"
        "（最多两级，用 `/` 分隔，如：课程学习/现代软件设计、财务与票据/电子发票、图片与素材/屏幕截图、软件安装包、代码项目、其他）。\n"
        f"{persona_line}{pref_line}"
        f"{meta_note}"
        "严格规则：禁止包含 `..`、盘符或 Windows 非法字符；绝不修改原文件名。\n"
        f"请严格输出合法的 json 对象，参考以下示例：\n{few_shot}"
    )


def _call_with_fast_fallback(
    client: object,
    config: AppConfig,
    system_prompt: str,
    user_payload: dict[str, object],
) -> tuple[str, str | None, int]:
    """执行单批模型调用；对 400/401/402/413/422 立即失败，对瞬时错误最多重试 1 次。"""
    user_content = json.dumps(user_payload, ensure_ascii=False)
    kwargs: dict[str, object] = {
        "model": config.ai_model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "temperature": 0.1,
        "max_tokens": 4096,
        "response_format": {"type": "json_object"},
    }
    extra_body = build_disable_thinking_extra_body(config.ai_model)
    if extra_body is not None:
        kwargs["extra_body"] = extra_body

    last_exc: Exception | None = None
    for attempt in range(2):
        try:
            response = client.chat.completions.create(**kwargs)  # type: ignore[attr-defined]
            choice = response.choices[0]
            finish_reason = getattr(choice, "finish_reason", None)
            content = getattr(choice.message, "content", None) or ""
            tokens = getattr(getattr(response, "usage", None), "total_tokens", 0) or 0
            return content, finish_reason, tokens
        except Exception as exc:
            last_exc = exc
            if attempt == 0 and _is_retryable_exception(exc):
                status = _extract_status_code(exc)
                time.sleep(1.5 if status == 429 else 0.3)
                continue
            raise
    assert last_exc is not None
    raise last_exc


def _mark_fallback(plans: list[PlanItem]) -> None:
    """将尚未被 AI 优化的本地规则条目统一标记为 mock_fallback。"""
    for plan in plans:
        if plan.source == "rule":
            plan.source = "mock_fallback"


def _apply_inplace_decision(
    plan: PlanItem,
    base_dir: Path,
    raw_dir: str,
    confidence: float,
    reason: str,
    *,
    locked_norm_map: dict[str, str] | None,
    confidence_threshold: float,
) -> str | None:
    """校验并应用单条原地/常规 AI 决策（含格式护栏与低把握度回退一级，绝不改名）。"""
    canonical = canonicalize_relative_path(raw_dir, max_depth=_MAX_INPLACE_DEPTH)
    if canonical is None:
        return None
    if locked_norm_map is not None:
        canonical = locked_norm_map.get(_normalize_dir_key(canonical))
        if canonical is None:
            return None

    clean_reason = reason.strip() or "AI 语义分类建议"
    is_low = confidence < confidence_threshold
    chosen_dir = canonical
    cache_dir = canonical

    if "/" in canonical:
        parent_dir = canonical.split("/", 1)[0]
        if _is_format_mismatch_path(canonical, plan.source_path.suffix):
            chosen_dir = parent_dir
            cache_dir = parent_dir
            plan.category = chosen_dir
            plan.target_path = base_dir.joinpath(*chosen_dir.split("/"), plan.source_path.name)
            plan.source = "ai"
            plan.confidence = confidence
            plan.ai_low_confidence = is_low
            plan.reason = (
                f"AI 回退一级目录（二级「{canonical}」与文件格式不符，不强行二级）：{clean_reason}"
            )
            return cache_dir
        if is_low:
            chosen_dir = parent_dir
            plan.category = chosen_dir
            plan.target_path = base_dir.joinpath(*chosen_dir.split("/"), plan.source_path.name)
            plan.source = "ai"
            plan.confidence = confidence
            plan.ai_low_confidence = True
            plan.reason = (
                f"AI 建议（二级「{canonical}」低置信度 {confidence:.0%}，不强行二级已回退一级）：{clean_reason}"
            )
            # 缓存保留原始合法二级路径，方便用户调整把握度提醒线后零 Token 动态重判
            return cache_dir

    plan.category = chosen_dir
    plan.target_path = base_dir.joinpath(*chosen_dir.split("/"), plan.source_path.name)
    plan.source = "ai"
    plan.confidence = confidence
    plan.ai_low_confidence = is_low
    if is_low:
        plan.reason = f"AI 建议（低置信度 {confidence:.0%}，请人工核对）：{clean_reason}"
    else:
        plan.reason = f"AI 建议：{clean_reason}"
    return cache_dir


def _induce_inplace_taxonomy(
    client_factory: Callable[[], object],
    config: AppConfig,
    candidates: list[tuple[int, PlanItem]],
    *,
    source_root: Path | None,
    profile_label: str,
    user_instruction: str,
    db: HistoryDB | None,
    enable_cache: bool,
) -> tuple[list[dict[str, str]], int, bool]:
    """执行 Stage 1 全局目录骨架归纳（优先读取本地缓存，未命中时才初始化 SDK）。"""
    overview = _build_taxonomy_overview(candidates, source_root)
    overview_json = json.dumps(overview, ensure_ascii=False, sort_keys=True)
    tax_cache_key = _sha256_text(
        f"tax|v4|{config.ai_model}|{profile_label}|{user_instruction}|{overview_json}"
    )

    if db is not None and enable_cache:
        cached = db.get_ai_cache(tax_cache_key)
        if cached is not None:
            cached_entries = _parse_taxonomy_entries(str(cached.get("target_dir", "")))
            if cached_entries:
                return cached_entries, 0, True

    client = client_factory()
    system_prompt = _build_taxonomy_system_prompt(profile_label, user_instruction)
    raw_content, finish_reason, tokens = _call_with_fast_fallback(
        client, config, system_prompt, overview
    )
    if finish_reason == "length":
        return [], tokens, False

    entries = _parse_taxonomy_entries(raw_content)
    if entries and db is not None and enable_cache:
        db.put_ai_cache(
            tax_cache_key,
            json.dumps({"taxonomy": entries}, ensure_ascii=False),
            1.0,
            "stage1_taxonomy",
        )
    return entries, tokens, False


def _create_openai_client(config: AppConfig) -> object:
    """按需惰性构造 OpenAI 兼容客户端（全缓存命中时无需初始化 SDK）。"""
    from openai import OpenAI

    timeout = config.ai_timeout_seconds if config.ai_timeout_seconds > 0 else 15.0
    return OpenAI(
        api_key=config.ai_api_key,
        base_url=config.ai_base_url,
        timeout=timeout,
        max_retries=0,
    )


def _apply_library_decision(
    plan: PlanItem,
    base_dir: Path,
    raw_dir: str,
    confidence: float,
    reason: str,
    *,
    allowed_norm_map: dict[str, str],
    confidence_threshold: float,
) -> _LibraryDecisionOutcome:
    """校验并应用单条图书馆决策：严守白名单、格式专属二级防错配与三段式把握度闸门。"""
    clean_reason = reason.strip() or "AI 语义分类建议"
    reject_threshold = _compute_reject_threshold(confidence_threshold)

    if raw_dir == _UNMATCHED_SENTINEL:
        old_cat = plan.category.replace("\\", "/").strip("/")
        if (
            not plan.requires_new_dir
            and "/" in old_cat
            and _is_format_mismatch_path(old_cat, plan.source_path.suffix)
        ):
            parent_dir = allowed_norm_map.get(_normalize_dir_key(old_cat.split("/", 1)[0]))
            if parent_dir is not None:
                plan.category = parent_dir
                plan.target_path = base_dir.joinpath(*parent_dir.split("/"), plan.source_path.name)
                plan.source = "ai"
                plan.confidence = confidence
                plan.ai_low_confidence = True
                plan.selected = True
                plan.reason = (
                    f"AI 回退一级目录（原二级「{old_cat}」与文件格式不符，不强行二级）：{clean_reason}"
                )
                return _LibraryDecisionOutcome(parent_dir, applied=True, cacheable=True)
        return _LibraryDecisionOutcome(_UNMATCHED_SENTINEL, applied=False, cacheable=True)

    canonical = canonicalize_relative_path(raw_dir, max_depth=_MAX_INPLACE_DEPTH)
    if canonical is None:
        return _LibraryDecisionOutcome(None, applied=False, cacheable=False)
    canonical_dir = allowed_norm_map.get(_normalize_dir_key(canonical))
    if canonical_dir is None:
        return _LibraryDecisionOutcome(None, applied=False, cacheable=False)

    was_unmatched = plan.requires_new_dir
    is_low = confidence < confidence_threshold
    is_reject = confidence < reject_threshold

    if "/" in canonical_dir:
        parent_dir = allowed_norm_map.get(_normalize_dir_key(canonical_dir.split("/", 1)[0]))
        if _is_format_mismatch_path(canonical_dir, plan.source_path.suffix):
            if parent_dir is None:
                return _LibraryDecisionOutcome(None, applied=False, cacheable=False)
            if is_reject and was_unmatched:
                plan.confidence = confidence
                plan.ai_low_confidence = True
                plan.reason = (
                    f"AI 评估现有目录「{parent_dir}」把握度仅 {confidence:.0%}"
                    f"（低于放入下限 {reject_threshold:.0%}），不放入现有目录，保留待确认新建：{clean_reason}"
                )
                return _LibraryDecisionOutcome(
                    parent_dir,
                    applied=False,
                    cacheable=True,
                    rejected_low_confidence=True,
                )
            plan.category = parent_dir
            plan.target_path = base_dir.joinpath(*parent_dir.split("/"), plan.source_path.name)
            plan.source = "ai"
            plan.confidence = confidence
            plan.ai_low_confidence = is_low
            if was_unmatched:
                plan.requires_new_dir = False
                plan.user_approved = True
                plan.selected = not is_low
            plan.reason = (
                f"AI 回退一级目录（二级「{canonical_dir}」与文件格式不符，不强行二级）：{clean_reason}"
            )
            return _LibraryDecisionOutcome(parent_dir, applied=True, cacheable=True)

        if is_reject:
            if was_unmatched:
                plan.confidence = confidence
                plan.ai_low_confidence = True
                plan.reason = (
                    f"AI 评估现有目录「{canonical_dir}」把握度仅 {confidence:.0%}"
                    f"（低于放入下限 {reject_threshold:.0%}），不放入现有目录，保留待确认新建：{clean_reason}"
                )
            else:
                plan.confidence = confidence
                plan.ai_low_confidence = True
            return _LibraryDecisionOutcome(
                canonical_dir,
                applied=False,
                cacheable=True,
                rejected_low_confidence=True,
            )

        if is_low and parent_dir is not None:
            plan.category = parent_dir
            plan.target_path = base_dir.joinpath(*parent_dir.split("/"), plan.source_path.name)
            plan.source = "ai"
            plan.confidence = confidence
            plan.ai_low_confidence = True
            if was_unmatched:
                plan.requires_new_dir = False
                plan.user_approved = True
                plan.selected = False
            else:
                plan.selected = True
            plan.reason = (
                f"AI 保守归入一级目录（二级「{canonical_dir}」低置信度 {confidence:.0%}，不强行二级）：{clean_reason}"
            )
            # 缓存保留合法原始二级路径，支持调整阈值后零 Token 动态重判
            return _LibraryDecisionOutcome(canonical_dir, applied=True, cacheable=True)

    # Zone 3：一级目录（或无白名单父级）把握度低于拒绝下限，不放入现有目录
    if is_reject:
        if was_unmatched:
            plan.confidence = confidence
            plan.ai_low_confidence = True
            plan.reason = (
                f"AI 评估现有目录「{canonical_dir}」把握度仅 {confidence:.0%}"
                f"（低于放入下限 {reject_threshold:.0%}），不放入现有目录，保留待确认新建：{clean_reason}"
            )
        else:
            plan.confidence = confidence
            plan.ai_low_confidence = True
        return _LibraryDecisionOutcome(
            canonical_dir,
            applied=False,
            cacheable=True,
            rejected_low_confidence=True,
        )

    plan.category = canonical_dir
    plan.target_path = base_dir.joinpath(*canonical_dir.split("/"), plan.source_path.name)
    plan.source = "ai"
    plan.confidence = confidence
    plan.ai_low_confidence = is_low
    if was_unmatched:
        plan.requires_new_dir = False
        plan.user_approved = True
        # 中等把握度命中原待请示项时保持未勾选，交由用户复核
        plan.selected = not is_low
    if is_low:
        plan.reason = f"AI 匹配现有目录（低置信度 {confidence:.0%}，请人工核对）：{clean_reason}"
    else:
        plan.reason = f"AI 匹配现有目录：{clean_reason}"
    return _LibraryDecisionOutcome(canonical_dir, applied=True, cacheable=True)


def _normalize_library_whitelist(
    allowed_dirs: Sequence[str] | None,
    library_catalog: Sequence[dict[str, object]] | None,
) -> tuple[list[str], dict[str, str]]:
    """统一清洗图书馆 1~2 级真实目录白名单。"""
    raw_allowed: list[str]
    if allowed_dirs is not None:
        raw_allowed = list(allowed_dirs)
    elif library_catalog is not None:
        raw_allowed = [
            str(entry.get("path", "")).strip()
            for entry in library_catalog
            if isinstance(entry, dict)
        ]
    else:
        raw_allowed = []

    allowed_norm_map: dict[str, str] = {}
    for entry in raw_allowed:
        canonical = canonicalize_relative_path(entry, max_depth=_MAX_INPLACE_DEPTH)
        if canonical is None:
            continue
        norm_key = _normalize_dir_key(canonical)
        if norm_key not in allowed_norm_map:
            allowed_norm_map[norm_key] = canonical
    return sorted(allowed_norm_map.values()), allowed_norm_map


def _run_mock_semantic_inplace(
    plans: list[PlanItem],
    root_dir: Path | None,
    *,
    ai_scope: Literal["smart", "full"],
    source_root: Path | None,
    confidence_threshold: float,
) -> AIEnhanceResult:
    """离线 Mock 原地文件名语义启发式模拟（明确标注 `[离线模拟]`，零 API 消耗，绝不改名）。"""
    candidates = _select_inplace_candidates(plans, ai_scope=ai_scope, source_root=source_root)
    matched_count = 0
    low_conf_count = 0

    for _idx, plan in candidates:
        parent_dir = _extract_parent_dir(plan, source_root)
        hit = _match_mock_semantic_rule(plan.source_path.name, plan.source_path.suffix, parent_dir)
        if hit is None:
            continue
        _file_kws, target_dir, _lib_kws, conf, desc = hit
        canonical = canonicalize_relative_path(target_dir, max_depth=_MAX_INPLACE_DEPTH)
        if canonical is None:
            continue
        is_low = conf < confidence_threshold
        reason = f"[离线模拟] {desc}"
        if "/" in canonical and is_low:
            parent_dir_name = canonical.split("/", 1)[0]
            reason = (
                f"[离线模拟] 二级「{canonical}」把握度 {conf:.0%} 偏低，不强行二级已回退一级：{desc}"
            )
            canonical = parent_dir_name
        base_dir = root_dir if root_dir is not None else _infer_base_dir(plan)
        plan.category = canonical
        plan.target_path = base_dir.joinpath(*canonical.split("/"), plan.source_path.name)
        plan.source = "mock_ai"
        plan.confidence = conf
        plan.ai_low_confidence = is_low
        if is_low:
            low_conf_count += 1
        plan.reason = reason
        matched_count += 1

    if matched_count > 0:
        notice = f"当前为离线 Mock 模式，已启用文件名语义模拟（命中 {matched_count} 项，零 API 消耗；其余保留本地规则）。"
    else:
        notice = "当前为离线 Mock 模式，已使用本地规则引擎生成方案。"
    return AIEnhanceResult(
        plans=plans,
        used_ai=False,
        notice=notice,
        fallback_reason="mock_mode",
        low_confidence_count=low_conf_count,
        used_mock_semantic=matched_count > 0,
    )


def _match_mock_library_target(
    file_kws: tuple[str, ...],
    lib_kws: tuple[str, ...],
    sorted_allowed: list[str],
    samples_by_path: dict[str, list[str]],
    *,
    file_ext: str = "",
) -> tuple[str | None, str]:
    """在真实 1~2 级白名单内匹配图书馆目标（二级优先，跳过格式不符的二级目录）。"""
    ordered = sorted(sorted_allowed, key=lambda p: (0 if "/" in p else 1, p))

    # 1. 目录名（二级优先叶子名）直接命中语义关键词
    for path in ordered:
        if file_ext and _is_format_mismatch_path(path, file_ext):
            continue
        leaf = path.split("/")[-1].casefold()
        if any(_keyword_in_text(kw, leaf) for kw in lib_kws):
            return path, f"目录名命中语义「{path}」"

    # 2. 个性化目录通过 samples 样本文件名共享同一主题词命中
    for path in ordered:
        if file_ext and _is_format_mismatch_path(path, file_ext):
            continue
        samples = samples_by_path.get(path, [])
        for sample_name in samples:
            sample_lower = sample_name.casefold()
            if any(_keyword_in_text(kw, sample_lower) for kw in file_kws):
                return path, f"参考目录样本「{sample_name}」匹配「{path}」"

    return None, ""


def _match_mock_custom_dir_by_name(
    filename: str,
    parent_dir: str,
    file_ext: str,
    sorted_allowed: list[str],
) -> tuple[str, float, str] | None:
    """离线识别用户自建目录名（含空目录）并按命中强度计算把握度。"""
    haystack = f"{parent_dir}/{Path(filename).stem}".casefold() if parent_dir else Path(filename).stem.casefold()
    ordered = sorted(sorted_allowed, key=lambda p: (0 if "/" in p else 1, p))

    best_score = 0.0
    best_match: tuple[str, float, str] | None = None
    is_tie = False

    for path in ordered:
        if file_ext and _is_format_mismatch_path(path, file_ext):
            continue
        tokens = _extract_custom_dir_tokens(path)
        if not tokens:
            continue

        leaf_clean = _strip_subdir_prefix(path.split("/")[-1])
        leaf_is_custom = (
            len(leaf_clean) >= 2
            and leaf_clean not in _GENERIC_DIR_STOPWORDS
            and len(_strip_generic_bucket_suffix(leaf_clean)) >= 2
        )
        matched_tokens = [tok for tok in tokens if _keyword_in_text(tok, haystack)]
        if not matched_tokens:
            continue

        if leaf_is_custom and _keyword_in_text(leaf_clean, haystack):
            score = 0.90
            detail = f"文件名直接命中自建目录名「{path}」"
        elif len(matched_tokens) >= 2:
            score = 0.86
            detail = f"命中自建目录「{path}」多个特征词（{'、'.join(matched_tokens[:3])}）"
        else:
            score = 0.78
            detail = f"命中自建目录「{path}」关键词「{matched_tokens[0]}」"

        if score > best_score:
            best_score = score
            best_match = (path, score, detail)
            is_tie = False
        elif (
            abs(score - best_score) < 1e-6
            and best_match is not None
            and ("/" in path) == ("/" in best_match[0])
        ):
            # 二级优先于一级，同层级平分才视为歧义不瞎猜
            is_tie = True

    if is_tie:
        return None
    return best_match


def _run_mock_semantic_library(
    plans: list[PlanItem],
    root_dir: Path | None,
    allowed_dirs: Sequence[str] | None,
    *,
    library_catalog: Sequence[dict[str, object]] | None,
    ai_scope: Literal["smart", "full"],
    source_root: Path | None,
    confidence_threshold: float,
) -> AIEnhanceResult:
    """离线 Mock 图书馆语义模拟（识别自建目录名 + 三段式把握度闸门 + 格式防错配）。"""
    sorted_allowed, allowed_norm_map = _normalize_library_whitelist(allowed_dirs, library_catalog)
    if not sorted_allowed:
        return AIEnhanceResult(
            plans=plans,
            used_ai=False,
            notice="当前为离线 Mock 模式（图书馆暂无可用现有目录），已保留本地规则与请示状态。",
            fallback_reason="mock_mode",
        )

    reject_threshold = _compute_reject_threshold(confidence_threshold)
    sanitized_catalog = _sanitize_library_catalog(library_catalog, allowed_norm_map)
    samples_by_path: dict[str, list[str]] = {}
    for entry in sanitized_catalog:
        raw_samples = entry.get("samples")
        if isinstance(raw_samples, list):
            samples_by_path[str(entry["path"])] = [str(s) for s in raw_samples]

    candidates = _select_library_candidates(
        plans,
        sorted_allowed,
        ai_scope=ai_scope,
        sanitized_catalog=sanitized_catalog,
    )
    matched_count = 0
    low_conf_count = 0
    rejected_low_conf_count = 0

    for _idx, plan in candidates:
        parent_dir = _extract_parent_dir(plan, source_root)
        hit = _match_mock_semantic_rule(plan.source_path.name, plan.source_path.suffix, parent_dir)
        target_path_str: str | None = None
        match_why = ""
        conf = 0.0
        desc = ""
        if hit is not None:
            file_kws, _inplace_dir, lib_kws, conf, desc = hit
            target_path_str, match_why = _match_mock_library_target(
                file_kws,
                lib_kws,
                sorted_allowed,
                samples_by_path,
                file_ext=plan.source_path.suffix,
            )

        if target_path_str is None:
            custom_hit = _match_mock_custom_dir_by_name(
                plan.source_path.name,
                parent_dir,
                plan.source_path.suffix,
                sorted_allowed,
            )
            if custom_hit is not None:
                target_path_str, conf, match_why = custom_hit
                desc = "识别用户自建目录语义"

        base_dir = root_dir if root_dir is not None else _infer_base_dir(plan)
        if target_path_str is None:
            old_cat = plan.category.replace("\\", "/").strip("/")
            if (
                not plan.requires_new_dir
                and "/" in old_cat
                and _is_format_mismatch_path(old_cat, plan.source_path.suffix)
            ):
                fallback_parent = allowed_norm_map.get(_normalize_dir_key(old_cat.split("/", 1)[0]))
                if fallback_parent is not None:
                    plan.category = fallback_parent
                    plan.target_path = base_dir.joinpath(
                        *fallback_parent.split("/"), plan.source_path.name
                    )
                    plan.source = "mock_ai"
                    plan.confidence = _DEFAULT_CONFIDENCE
                    plan.ai_low_confidence = False
                    plan.selected = True
                    plan.reason = (
                        f"[离线模拟] 原二级「{old_cat}」与文件格式不符，不强行二级已回退至「{fallback_parent}」"
                    )
                    matched_count += 1
            continue

        was_unmatched = plan.requires_new_dir
        is_reject = conf < reject_threshold
        is_low = conf < confidence_threshold
        if is_reject:
            rejected_low_conf_count += 1
            low_conf_count += 1
            if was_unmatched:
                plan.confidence = conf
                plan.ai_low_confidence = True
                plan.reason = (
                    f"[离线模拟] 现有目录「{target_path_str}」把握度仅 {conf:.0%}"
                    f"（低于放入下限 {reject_threshold:.0%}），不放入现有目录，保留待确认新建"
                )
            continue

        chosen_dir = target_path_str
        reason = f"[离线模拟] {desc}（{match_why}）"
        if "/" in target_path_str and is_low:
            fallback_parent = allowed_norm_map.get(
                _normalize_dir_key(target_path_str.split("/", 1)[0])
            )
            if fallback_parent is not None:
                chosen_dir = fallback_parent
                reason = (
                    f"[离线模拟] 二级「{target_path_str}」把握度 {conf:.0%} 偏低，"
                    f"不强行二级已回退一级「{fallback_parent}」（{desc}）"
                )
        plan.category = chosen_dir
        plan.target_path = base_dir.joinpath(*chosen_dir.split("/"), plan.source_path.name)
        plan.source = "mock_ai"
        plan.confidence = conf
        plan.ai_low_confidence = is_low
        if is_low:
            low_conf_count += 1
        if was_unmatched:
            plan.requires_new_dir = False
            plan.user_approved = True
            plan.selected = not is_low
        plan.reason = reason
        matched_count += 1

    if matched_count > 0 or rejected_low_conf_count > 0:
        detail = f"命中现有目录 {matched_count} 项"
        if rejected_low_conf_count > 0:
            detail += f"，把握度不足不放入 {rejected_low_conf_count} 项"
        notice = (
            f"当前为离线 Mock 模式，已启用图书馆文件名语义模拟"
            f"（{detail}，零 API 消耗；未命中项保持请示保护）。"
        )
    else:
        notice = "当前为离线 Mock 模式，已使用本地规则引擎生成方案。"
    return AIEnhanceResult(
        plans=plans,
        used_ai=False,
        notice=notice,
        fallback_reason="mock_mode",
        low_confidence_count=low_conf_count,
        used_mock_semantic=matched_count > 0,
        rejected_low_confidence_count=rejected_low_conf_count,
    )


def _enhance_library_mode(
    plans: list[PlanItem],
    config: AppConfig,
    root_dir: Path | None,
    allowed_dirs: Sequence[str] | None,
    *,
    library_catalog: Sequence[dict[str, object]] | None,
    max_batch_size: int,
    ai_scope: Literal["smart", "full"],
    user_instruction: str,
    profile_label: str,
    source_root: Path | None,
    confidence_threshold: float,
    db: HistoryDB | None,
    enable_cache: bool,
    dir_profile_min_dirs: int,
    on_stage: Callable[[str], None] | None,
) -> AIEnhanceResult:
    """图书馆模式两阶段 AI 语义路由：Stage 1 解读自建目录语义 → Stage 2 三段式把握度放入。"""
    sorted_allowed, allowed_norm_map = _normalize_library_whitelist(allowed_dirs, library_catalog)

    if not sorted_allowed:
        return AIEnhanceResult(
            plans=plans,
            used_ai=False,
            notice="图书馆暂无可用现有目录，已保留本地规则与请示状态。",
            fallback_reason="empty_allowed_dirs",
        )

    sanitized_catalog = _sanitize_library_catalog(library_catalog, allowed_norm_map)
    candidates = _select_library_candidates(
        plans,
        sorted_allowed,
        ai_scope=ai_scope,
        sanitized_catalog=sanitized_catalog,
    )
    if not candidates:
        return AIEnhanceResult(
            plans=plans,
            used_ai=False,
            notice="图书馆智能补全模式下，现有条目均已由本地规则精准匹配。",
        )

    clean_instruction = _sanitize_instruction(user_instruction)
    clean_profile = profile_label.strip()
    catalog_fp = _sha256_text(
        json.dumps(sanitized_catalog or sorted_allowed, ensure_ascii=False, sort_keys=True)
    )

    # 先批量查询 SQLite 缓存（v5 不含阈值以便调整提醒线时零 Token 动态重判三段区间）
    peer_index = _build_peer_index(plans, source_root)
    key_by_idx: dict[int, str] = {}
    for idx, plan in candidates:
        parent_dir = _extract_parent_dir(plan, source_root)
        size_bucket = _format_size_bucket(plan.size_bytes)
        key_raw = (
            f"file|v5|library|{config.ai_model}|{catalog_fp}|"
            f"{clean_instruction}|{plan.source_path.name}|{plan.source_path.suffix.lower()}|"
            f"{size_bucket}|{parent_dir}"
        )
        key_by_idx[idx] = _sha256_text(key_raw)

    cached_map: dict[str, dict[str, object]] = {}
    if db is not None and enable_cache:
        cached_map = db.get_ai_cache_many(list(key_by_idx.values()))

    total_tokens = 0
    applied_count = 0
    cache_hits = 0
    low_conf_count = 0
    rejected_low_conf_count = 0
    dir_profiles_count = 0
    uncached: list[tuple[int, PlanItem]] = []

    for idx, plan in candidates:
        row = cached_map.get(key_by_idx[idx])
        if row is None:
            uncached.append((idx, plan))
            continue
        raw_cached_dir = str(row.get("target_dir", "")).strip()
        if raw_cached_dir == _UNMATCHED_SENTINEL:
            cache_hits += 1
            continue
        base_dir = root_dir if root_dir is not None else _infer_base_dir(plan)
        conf = _parse_confidence(row.get("confidence"))
        outcome = _apply_library_decision(
            plan,
            base_dir,
            raw_cached_dir,
            conf,
            str(row.get("reason", "缓存复用")),
            allowed_norm_map=allowed_norm_map,
            confidence_threshold=confidence_threshold,
        )
        if outcome.cacheable:
            cache_hits += 1
            if outcome.applied:
                applied_count += 1
                if plan.ai_low_confidence:
                    low_conf_count += 1
            elif outcome.rejected_low_confidence:
                rejected_low_conf_count += 1
                low_conf_count += 1
        else:
            uncached.append((idx, plan))

    client: object | None = None

    def get_client() -> object:
        nonlocal client
        if client is None:
            client = _create_openai_client(config)
        return client

    if uncached:
        enriched_catalog = sanitized_catalog
        used_dir_profile = False
        if len(sorted_allowed) >= max(1, dir_profile_min_dirs):
            if on_stage is not None:
                on_stage("正在解读现有目录语义 (1/2)...")
            dir_profiles, prof_tokens, _prof_cached = _profile_library_directories(
                get_client,
                config,
                sorted_allowed,
                sanitized_catalog,
                allowed_norm_map,
                profile_label=clean_profile,
                user_instruction=clean_instruction,
                db=db,
                enable_cache=enable_cache,
            )
            total_tokens += prof_tokens
            if dir_profiles:
                used_dir_profile = True
                dir_profiles_count = len(dir_profiles)
                enriched_catalog = _merge_dir_profiles_into_catalog(
                    sorted_allowed,
                    sanitized_catalog,
                    dir_profiles,
                )

        active_client = get_client()
        system_prompt = _build_library_system_prompt(
            sorted_allowed,
            sanitized_catalog=enriched_catalog or None,
            profile_label=clean_profile,
            user_instruction=clean_instruction,
            confidence_threshold=confidence_threshold,
        )
        batch_size = max(1, max_batch_size)
        total_batches = (len(uncached) + batch_size - 1) // batch_size
        cache_writes: list[tuple[str, str, float, str]] = []

        for batch_no, start in enumerate(range(0, len(uncached), batch_size), start=1):
            if on_stage is not None:
                if used_dir_profile:
                    on_stage(f"正在匹配图书馆目录 (2/2 · 第 {batch_no}/{total_batches} 批)...")
                else:
                    on_stage(f"正在匹配图书馆目录（第 {batch_no}/{total_batches} 批）...")
            chunk = uncached[start : start + batch_size]
            chunk_id_map = {idx: plan for idx, plan in chunk}
            file_entries: list[dict[str, object]] = []
            for idx, plan in chunk:
                parent_dir = _extract_parent_dir(plan, source_root)
                entry: dict[str, object] = {
                    "id": idx,
                    "name": plan.source_path.name,
                    "ext": plan.source_path.suffix.lower(),
                    "size": _format_size_bucket(plan.size_bytes),
                    "mtime": _extract_mtime_ym(plan.source_path),
                    "parent_dir": parent_dir,
                    "current_category": plan.category,
                    "locally_unmatched": plan.requires_new_dir,
                }
                if (
                    not plan.requires_new_dir
                    and _is_format_mismatch_path(plan.category, plan.source_path.suffix)
                ):
                    entry["local_warning"] = (
                        "本地规则放入的二级目录名暗示特定格式，与当前文件后缀不符，"
                        "请重新判断（无合适二级目录时请回退一级目录）"
                    )
                peers = _get_peer_names(parent_dir, plan.source_path.name, peer_index)
                if peers:
                    entry["peers"] = peers
                file_entries.append(entry)
            payload = {"files": file_entries}

            raw_content, finish_reason, tokens = _call_with_fast_fallback(
                active_client, config, system_prompt, payload
            )
            total_tokens += tokens

            if finish_reason == "length":
                _mark_fallback(plans)
                return AIEnhanceResult(
                    plans=plans,
                    used_ai=False,
                    notice="AI 响应被长度截断，已自动降级为本地规则引擎。",
                    estimated_tokens=total_tokens,
                    fallback_reason="response_truncated",
                    cache_hits=cache_hits,
                    dir_profiles_count=dir_profiles_count,
                )

            cleaned = _strip_json_fences(raw_content)
            if not cleaned:
                _mark_fallback(plans)
                return AIEnhanceResult(
                    plans=plans,
                    used_ai=False,
                    notice="AI 返回空响应，已自动降级为本地规则引擎。",
                    estimated_tokens=total_tokens,
                    fallback_reason="empty_response",
                    cache_hits=cache_hits,
                    dir_profiles_count=dir_profiles_count,
                )

            parsed = json.loads(cleaned)
            decisions = parsed.get("decisions") if isinstance(parsed, dict) else None
            if not isinstance(decisions, list):
                _mark_fallback(plans)
                return AIEnhanceResult(
                    plans=plans,
                    used_ai=False,
                    notice="AI 返回结构不符合约定，已自动降级为本地规则引擎。",
                    estimated_tokens=total_tokens,
                    fallback_reason="invalid_schema",
                    cache_hits=cache_hits,
                    dir_profiles_count=dir_profiles_count,
                )

            seen_ids: set[int] = set()
            for item in decisions:
                if not isinstance(item, dict):
                    continue
                idx = item.get("id")
                if not isinstance(idx, int) or idx not in chunk_id_map or idx in seen_ids:
                    continue
                seen_ids.add(idx)

                plan = chunk_id_map[idx]
                proposed_rename = item.get("rename")
                if (
                    isinstance(proposed_rename, str)
                    and proposed_rename.strip()
                    and not is_safe_rename(plan.source_path.name, proposed_rename)
                ):
                    continue

                raw_dir = str(item.get("target_dir", "")).strip()
                conf = _parse_confidence(item.get("confidence"))
                reason = _parse_decision_reason(item)
                base_dir = root_dir if root_dir is not None else _infer_base_dir(plan)
                outcome = _apply_library_decision(
                    plan,
                    base_dir,
                    raw_dir,
                    conf,
                    reason,
                    allowed_norm_map=allowed_norm_map,
                    confidence_threshold=confidence_threshold,
                )
                if not outcome.cacheable or outcome.cache_target is None:
                    continue
                cache_writes.append((key_by_idx[idx], outcome.cache_target, conf, reason))
                if outcome.cache_target == _UNMATCHED_SENTINEL:
                    continue
                if outcome.applied:
                    applied_count += 1
                    if plan.ai_low_confidence:
                        low_conf_count += 1
                elif outcome.rejected_low_confidence:
                    rejected_low_conf_count += 1
                    low_conf_count += 1

        if cache_writes and db is not None and enable_cache:
            db.put_ai_cache_many(cache_writes)

    cost_rmb = estimate_ai_cost_rmb(total_tokens, config.ai_model)
    parts = [f"优化 {applied_count} 项"]
    if dir_profiles_count > 0:
        parts.append(f"已解读 {dir_profiles_count} 个目录")
    if cache_hits > 0:
        parts.append(f"缓存命中 {cache_hits} 项")
    if rejected_low_conf_count > 0:
        parts.append(f"把握度不足不放入 {rejected_low_conf_count} 项")
    elif low_conf_count > 0:
        parts.append(f"低置信度提醒 {low_conf_count} 项")
    if total_tokens > 0:
        parts.append(f"约消耗 {total_tokens} tokens（{format_cost_rmb(cost_rmb)}）")
    else:
        parts.append("约消耗 0 tokens")
    return AIEnhanceResult(
        plans=plans,
        used_ai=True,
        notice=f"已完成 AI 智能分类优化（{'，'.join(parts)}）。",
        estimated_tokens=total_tokens,
        cache_hits=cache_hits,
        low_confidence_count=low_conf_count,
        estimated_cost_rmb=cost_rmb,
        dir_profiles_count=dir_profiles_count,
        rejected_low_confidence_count=rejected_low_conf_count,
    )


def _enhance_inplace_mode(
    plans: list[PlanItem],
    config: AppConfig,
    root_dir: Path | None,
    *,
    max_batch_size: int,
    ai_scope: Literal["smart", "full"],
    user_instruction: str,
    profile_label: str,
    source_root: Path | None,
    confidence_threshold: float,
    db: HistoryDB | None,
    enable_cache: bool,
    taxonomy_min_files: int,
    on_stage: Callable[[str], None] | None,
) -> AIEnhanceResult:
    """原地/常规模式两阶段语义引擎：Stage 1 归纳锁定骨架 → Stage 2 查缓存并分批归位。"""
    candidates = _select_inplace_candidates(plans, ai_scope=ai_scope, source_root=source_root)
    if not candidates:
        return AIEnhanceResult(
            plans=plans,
            used_ai=False,
            notice="智能补全模式下没有需要 AI 语义优化的模糊文件（可切换「全量语义整理」处理全部文件）。",
        )

    clean_instruction = _sanitize_instruction(user_instruction)
    clean_profile = profile_label.strip()
    total_tokens = 0
    applied_count = 0
    cache_hits = 0
    low_conf_count = 0
    client: object | None = None

    def get_client() -> object:
        nonlocal client
        if client is None:
            client = _create_openai_client(config)
        return client

    # Stage 1：候选量达到阈值时先归纳并锁定全局目录骨架（1~2 级；全命中缓存时不初始化 SDK）
    locked_taxonomy: list[dict[str, str]] = []
    locked_norm_map: dict[str, str] | None = None
    used_stage1 = False
    if len(candidates) >= max(1, taxonomy_min_files):
        used_stage1 = True
        if on_stage is not None:
            on_stage("正在归纳全局目录结构 (1/2)...")
        locked_taxonomy, tax_tokens, _tax_cached = _induce_inplace_taxonomy(
            get_client,
            config,
            candidates,
            source_root=source_root,
            profile_label=clean_profile,
            user_instruction=clean_instruction,
            db=db,
            enable_cache=enable_cache,
        )
        total_tokens += tax_tokens
        if locked_taxonomy:
            locked_norm_map = {}
            for e in locked_taxonomy:
                path_val = e["path"]
                locked_norm_map[_normalize_dir_key(path_val)] = path_val
                if "/" in path_val:
                    parent_val = path_val.split("/", 1)[0]
                    locked_norm_map.setdefault(_normalize_dir_key(parent_val), parent_val)

    taxonomy_paths = [e["path"] for e in locked_taxonomy]
    taxonomy_fp = _sha256_text(json.dumps(taxonomy_paths, ensure_ascii=False)) if taxonomy_paths else "open"

    # Stage 2：先批量查询本地 SQLite 缓存（v4 不含阈值以便调整提醒线时零 Token 动态重判）
    peer_index = _build_peer_index(plans, source_root)
    key_by_idx: dict[int, str] = {}
    for idx, plan in candidates:
        parent_dir = _extract_parent_dir(plan, source_root)
        size_bucket = _format_size_bucket(plan.size_bytes)
        key_raw = (
            f"file|v4|inplace|{config.ai_model}|{taxonomy_fp}|"
            f"{clean_instruction}|{plan.source_path.name}|{plan.source_path.suffix.lower()}|"
            f"{size_bucket}|{parent_dir}"
        )
        key_by_idx[idx] = _sha256_text(key_raw)

    cached_map: dict[str, dict[str, object]] = {}
    if db is not None and enable_cache:
        cached_map = db.get_ai_cache_many(list(key_by_idx.values()))

    uncached: list[tuple[int, PlanItem]] = []
    for idx, plan in candidates:
        row = cached_map.get(key_by_idx[idx])
        if row is None:
            uncached.append((idx, plan))
            continue
        base_dir = root_dir if root_dir is not None else _infer_base_dir(plan)
        conf = _parse_confidence(row.get("confidence"))
        canonical = _apply_inplace_decision(
            plan,
            base_dir,
            str(row.get("target_dir", "")),
            conf,
            str(row.get("reason", "缓存复用")),
            locked_norm_map=locked_norm_map,
            confidence_threshold=confidence_threshold,
        )
        if canonical is not None:
            cache_hits += 1
            applied_count += 1
            if plan.ai_low_confidence:
                low_conf_count += 1
        else:
            uncached.append((idx, plan))

    # 对未命中缓存的条目按批调用模型
    if uncached:
        active_client = get_client()
        system_prompt = _build_inplace_system_prompt(
            locked_taxonomy,
            clean_profile,
            clean_instruction,
            confidence_threshold=confidence_threshold,
        )
        batch_size = max(1, max_batch_size)
        total_batches = (len(uncached) + batch_size - 1) // batch_size
        cache_writes: list[tuple[str, str, float, str]] = []

        for batch_no, start in enumerate(range(0, len(uncached), batch_size), start=1):
            if on_stage is not None:
                if used_stage1 and locked_taxonomy:
                    on_stage(f"正在分批语义归位 (2/2 · 第 {batch_no}/{total_batches} 批)...")
                else:
                    on_stage(f"正在进行 AI 语义分类（第 {batch_no}/{total_batches} 批）...")

            chunk = uncached[start : start + batch_size]
            chunk_id_map = {idx: plan for idx, plan in chunk}
            file_entries: list[dict[str, object]] = []
            for idx, plan in chunk:
                parent_dir = _extract_parent_dir(plan, source_root)
                entry: dict[str, object] = {
                    "id": idx,
                    "name": plan.source_path.name,
                    "ext": plan.source_path.suffix.lower(),
                    "size": _format_size_bucket(plan.size_bytes),
                    "mtime": _extract_mtime_ym(plan.source_path),
                    "parent_dir": parent_dir,
                    "current_category": plan.category,
                }
                peers = _get_peer_names(parent_dir, plan.source_path.name, peer_index)
                if peers:
                    entry["peers"] = peers
                file_entries.append(entry)
            payload = {"files": file_entries}

            raw_content, finish_reason, tokens = _call_with_fast_fallback(
                active_client, config, system_prompt, payload
            )
            total_tokens += tokens

            if finish_reason == "length":
                _mark_fallback(plans)
                return AIEnhanceResult(
                    plans=plans,
                    used_ai=False,
                    notice="AI 响应被长度截断，已自动降级为本地规则引擎。",
                    estimated_tokens=total_tokens,
                    fallback_reason="response_truncated",
                    cache_hits=cache_hits,
                    taxonomy_dirs=taxonomy_paths,
                )

            cleaned = _strip_json_fences(raw_content)
            if not cleaned:
                _mark_fallback(plans)
                return AIEnhanceResult(
                    plans=plans,
                    used_ai=False,
                    notice="AI 返回空响应，已自动降级为本地规则引擎。",
                    estimated_tokens=total_tokens,
                    fallback_reason="empty_response",
                    cache_hits=cache_hits,
                    taxonomy_dirs=taxonomy_paths,
                )

            parsed = json.loads(cleaned)
            decisions = parsed.get("decisions") if isinstance(parsed, dict) else None
            if not isinstance(decisions, list):
                _mark_fallback(plans)
                return AIEnhanceResult(
                    plans=plans,
                    used_ai=False,
                    notice="AI 返回结构不符合约定，已自动降级为本地规则引擎。",
                    estimated_tokens=total_tokens,
                    fallback_reason="invalid_schema",
                    cache_hits=cache_hits,
                    taxonomy_dirs=taxonomy_paths,
                )

            seen_ids: set[int] = set()
            for item in decisions:
                if not isinstance(item, dict):
                    continue
                idx = item.get("id")
                if not isinstance(idx, int) or idx not in chunk_id_map or idx in seen_ids:
                    continue
                seen_ids.add(idx)

                plan = chunk_id_map[idx]
                base_dir = root_dir if root_dir is not None else _infer_base_dir(plan)
                raw_dir = str(item.get("target_dir", "")).strip()
                conf = _parse_confidence(item.get("confidence"))
                reason = _parse_decision_reason(item)

                canonical = _apply_inplace_decision(
                    plan,
                    base_dir,
                    raw_dir,
                    conf,
                    reason,
                    locked_norm_map=locked_norm_map,
                    confidence_threshold=confidence_threshold,
                )
                if canonical is None:
                    continue
                applied_count += 1
                if plan.ai_low_confidence:
                    low_conf_count += 1
                cache_writes.append((key_by_idx[idx], canonical, conf, reason))

        if cache_writes and db is not None and enable_cache:
            db.put_ai_cache_many(cache_writes)

    cost_rmb = estimate_ai_cost_rmb(total_tokens, config.ai_model)
    parts = [f"优化 {applied_count} 项"]
    if cache_hits > 0:
        parts.append(f"缓存命中 {cache_hits} 项")
    if low_conf_count > 0:
        parts.append(f"低置信度提醒 {low_conf_count} 项")
    if total_tokens > 0:
        parts.append(f"约消耗 {total_tokens} tokens（{format_cost_rmb(cost_rmb)}）")
    else:
        parts.append("约消耗 0 tokens")
    return AIEnhanceResult(
        plans=plans,
        used_ai=True,
        notice=f"已完成 AI 智能分类优化（{'，'.join(parts)}）。",
        estimated_tokens=total_tokens,
        cache_hits=cache_hits,
        low_confidence_count=low_conf_count,
        taxonomy_dirs=taxonomy_paths,
        estimated_cost_rmb=cost_rmb,
    )


def enhance_plan_with_ai(
    plans: list[PlanItem],
    config: AppConfig,
    root_dir: Path | None = None,
    *,
    allowed_dirs: Sequence[str] | None = None,
    library_catalog: Sequence[dict[str, object]] | None = None,
    max_batch_size: int = _DEFAULT_BATCH_SIZE,
    ai_scope: Literal["smart", "full"] = "full",
    user_instruction: str = "",
    profile_label: str = "",
    source_root: Path | None = None,
    confidence_threshold: float = 0.65,
    db: HistoryDB | None = None,
    enable_cache: bool = True,
    taxonomy_min_files: int = _TAXONOMY_MIN_FILES,
    dir_profile_min_dirs: int = _DIR_PROFILE_MIN_DIRS,
    on_stage: Callable[[str], None] | None = None,
) -> AIEnhanceResult:
    """对整理方案进行可选 AI 语义分类优化（兼容既有签名）。"""
    if not plans:
        return AIEnhanceResult(plans=plans, used_ai=False, notice="没有需要优化的文件。")

    if config.mock_mode:
        if allowed_dirs is not None or library_catalog is not None:
            return _run_mock_semantic_library(
                plans,
                root_dir,
                allowed_dirs,
                library_catalog=library_catalog,
                ai_scope=ai_scope,
                source_root=source_root,
                confidence_threshold=confidence_threshold,
            )
        return _run_mock_semantic_inplace(
            plans,
            root_dir,
            ai_scope=ai_scope,
            source_root=source_root,
            confidence_threshold=confidence_threshold,
        )

    if not config.has_valid_ai_key:
        return AIEnhanceResult(
            plans=plans,
            used_ai=False,
            notice="未检测到有效的 AI_API_KEY，已自动降级为本地规则引擎。",
            fallback_reason="missing_api_key",
        )

    try:
        if allowed_dirs is not None or library_catalog is not None:
            return _enhance_library_mode(
                plans,
                config,
                root_dir,
                allowed_dirs,
                library_catalog=library_catalog,
                max_batch_size=max_batch_size,
                ai_scope=ai_scope,
                user_instruction=user_instruction,
                profile_label=profile_label,
                source_root=source_root,
                confidence_threshold=confidence_threshold,
                db=db,
                enable_cache=enable_cache,
                dir_profile_min_dirs=dir_profile_min_dirs,
                on_stage=on_stage,
            )

        return _enhance_inplace_mode(
            plans,
            config,
            root_dir,
            max_batch_size=max_batch_size,
            ai_scope=ai_scope,
            user_instruction=user_instruction,
            profile_label=profile_label,
            source_root=source_root,
            confidence_threshold=confidence_threshold,
            db=db,
            enable_cache=enable_cache,
            taxonomy_min_files=taxonomy_min_files,
            on_stage=on_stage,
        )
    except Exception as exc:  # noqa: BLE001 - 课程要求：外部 API 失败时优雅降级
        _mark_fallback(plans)
        status = _extract_status_code(exc)
        reason_tag = f"http_{status}" if status is not None else type(exc).__name__
        return AIEnhanceResult(
            plans=plans,
            used_ai=False,
            notice=f"AI 调用失败，已自动降级为本地规则（原因：{exc}）。",
            fallback_reason=reason_tag,
        )
