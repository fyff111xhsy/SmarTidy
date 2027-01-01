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

_DEFAULT_BATCH_SIZE = 25
_TAXONOMY_MIN_FILES = 8
_MAX_INPLACE_DEPTH = 2
_MAX_TAXONOMY_SAMPLES = 80
_MAX_TAXONOMY_DIRS = 12
_MAX_INSTRUCTION_LEN = 200
_DEFAULT_CONFIDENCE = 0.85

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
    "invoice", "receipt", "resume", "cv", "report", "contract", "slides", "paper",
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
        name_lower = plan.source_path.name.casefold()
        parent_dir = _extract_parent_dir(plan, source_root)

        is_other = plan.category == OTHER_CATEGORY or cat_lower == OTHER_CATEGORY.casefold()
        is_doc_or_img = ext_lower in _SMART_DOC_IMG_EXTS or any(
            hint in cat_lower for hint in _SMART_CATEGORY_HINTS
        )
        has_topic_keyword = any(kw in name_lower for kw in _SMART_NAME_KEYWORDS)
        in_subdir = bool(parent_dir)

        if is_other or is_doc_or_img or has_topic_keyword or in_subdir:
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
        "你是资深桌面文件架构师。请根据文件全局概况（扩展名分布、原父目录与代表性文件名），"
        "一次性归纳 4 到 12 个干净、互斥、易检索的中文目录骨架（Taxonomy），用于后续分批归档。\n"
        f"{persona_line}{pref_line}"
        "严格约束：\n"
        "1. 每个目录路径最多两级（使用 `/` 分隔，如 `课程学习/现代软件设计` 或 `财务报销`），禁止三级及以上目录。\n"
        "2. 严禁包含 `..`、盘符、开头斜杠或 Windows 非法字符（< > : \" / \\ | ? *）。\n"
        "3. 目录命名要贴合文件真实主题与用途，不要只是机械重复扩展名。\n"
        "4. 只设计目录骨架，不要建议修改原文件名。\n"
        "请严格输出合法的 json 对象，示例格式：\n"
        '{"taxonomy": [{"path": "课程学习/现代软件设计", "desc": "课程讲义、复习资料与实验报告"}, '
        '{"path": "财务报销", "desc": "电子发票、账单与报销凭证"}]}'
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
            exts = [str(x).strip() for x in raw_exts if str(x).strip()][:5]
            if exts:
                item["top_exts"] = exts
        raw_samples = raw_entry.get("samples")
        if isinstance(raw_samples, (list, tuple)):
            samples = [str(x).strip() for x in raw_samples if str(x).strip()][:3]
            if samples:
                item["samples"] = samples
        cleaned.append(item)

    cleaned.sort(key=lambda entry: str(entry["path"]))
    return cleaned


def _select_library_candidates(
    plans: list[PlanItem],
    sorted_allowed: list[str],
    *,
    ai_scope: Literal["smart", "full"],
) -> list[tuple[int, PlanItem]]:
    """图书馆模式候选筛选：`smart` 仅送检未匹配/其他/有二级目录却只落在一级的项。"""
    move_items = [(i, p) for i, p in enumerate(plans) if p.action == "move"]
    if ai_scope == "full":
        return move_items

    parents_with_subdirs = {
        _normalize_dir_key(path.split("/", 1)[0])
        for path in sorted_allowed
        if "/" in path
    }
    selected: list[tuple[int, PlanItem]] = []
    for idx, plan in move_items:
        cat_text = plan.category.replace("\\", "/").strip("/")
        is_other = cat_text == OTHER_CATEGORY or cat_text.endswith(f"/{OTHER_CATEGORY}")
        can_drill_down = "/" not in cat_text and _normalize_dir_key(cat_text) in parents_with_subdirs
        if plan.requires_new_dir or is_other or can_drill_down:
            selected.append((idx, plan))
    return selected


def _build_library_system_prompt(
    allowed_dirs: list[str],
    *,
    sanitized_catalog: list[dict[str, object]] | None = None,
    profile_label: str = "",
    user_instruction: str = "",
) -> str:
    """构建图书馆模式前缀稳定的 System Prompt（支持 1~2 级路径与样本文件名）。"""
    persona_line = f"用户画像：{profile_label}\n" if profile_label else ""
    pref_line = (
        f"用户整理偏好（不得突破现有目录白名单与安全铁律）：{user_instruction}\n"
        if user_instruction
        else ""
    )
    if sanitized_catalog:
        catalog_json = json.dumps(sanitized_catalog, ensure_ascii=False)
        return (
            "你是谨慎的本地图书馆归档助手。请结合文件名、原父目录以及每个现有目录的样本文件名（samples）"
            "和主流扩展名（top_exts），从以下允许的 1~2 级目录白名单中选择最精确的一项。\n"
            f"现有图书馆目录画像（只允许选择其中的 path）：{catalog_json}\n"
            f"{persona_line}{pref_line}"
            "严格约束：\n"
            "1. 利用 samples 理解个性化目录名（例如目录名为「百宝箱」且含合同/账单样本）。\n"
            "2. 若文件名主题明确匹配某现有二级子目录（如 `01_文档资料/发票`），优先返回该二级路径。\n"
            f"3. 如果与所有现有目录都不匹配，必须返回 \"{_UNMATCHED_SENTINEL}\"，严禁编造不存在的一级或二级目录。\n"
            "4. 绝不修改原文件名，仅返回 target_dir、confidence（0.0~1.0）与简短中文 reason。\n"
            "请严格输出合法的 json 对象，示例格式：\n"
            '{"decisions": [{"id": 0, "target_dir": "01_文档资料/发票", "confidence": 0.94, "reason": "电子发票匹配现有发票子目录"}]}'
        )
    dirs_json = json.dumps(allowed_dirs, ensure_ascii=False)
    return (
        "你是谨慎的本地文件归档分类助手。请严格根据文件名元信息，从允许的现有图书馆目录白名单中选择最匹配的一项。\n"
        f"允许的目标目录白名单（allowed_dirs）：{dirs_json}\n"
        f"{persona_line}{pref_line}"
        f"如果文件与所有现有目录都不匹配，必须返回 \"{_UNMATCHED_SENTINEL}\"，绝对禁止编造新目录名或越界路径。\n"
        "请严格输出合法的 json 对象，示例格式：\n"
        '{"decisions": [{"id": 0, "target_dir": "课程资料", "confidence": 0.92, "reason": "课程讲义PDF"}]}'
    )


def _build_inplace_system_prompt(
    locked_taxonomy: list[dict[str, str]],
    profile_label: str,
    user_instruction: str,
) -> str:
    """构建原地/常规模式 Stage 2 System Prompt（锁定骨架置顶以提升前缀缓存命中率）。"""
    persona_line = f"用户画像：{profile_label}\n" if profile_label else ""
    pref_line = (
        f"用户整理偏好（不得违背锁定目录与安全约束）：{user_instruction}\n"
        if user_instruction
        else ""
    )
    if locked_taxonomy:
        tax_json = json.dumps(locked_taxonomy, ensure_ascii=False)
        return (
            "你是本地文件语义归档助手。请严格从以下【已锁定目录骨架】中选择最匹配的目标路径，禁止编造骨架之外的新目录。\n"
            f"已锁定目录骨架（locked_taxonomy）：{tax_json}\n"
            f"{persona_line}{pref_line}"
            "严格规则：绝不修改原文件名；每条输出 target_dir（必须精确命中骨架中的 path）、"
            "confidence（0.0~1.0 置信度）和简短中文 reason。\n"
            "请严格输出合法的 json 对象，示例格式：\n"
            '{"decisions": [{"id": 0, "target_dir": "课程学习/现代软件设计", '
            '"confidence": 0.94, "reason": "包含课程名与实验报告"}]}'
        )
    return (
        "你是本地文件整理助手。请根据文件名、扩展名、原父目录与当前分类，将文件归入清晰的中文目录"
        "（最多两级，用 `/` 分隔，如：课程学习/软件工程、财务报销、截图与图片、软件安装包、压缩归档、代码项目、其他）。\n"
        f"{persona_line}{pref_line}"
        "严格规则：禁止包含 `..`、盘符或 Windows 非法字符；绝不修改原文件名。\n"
        "请严格输出合法的 json 对象，示例格式：\n"
        '{"decisions": [{"id": 0, "target_dir": "课程作业", "confidence": 0.9, "reason": "包含实验报告关键词"}]}'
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
    """校验并应用单条原地/常规 AI 决策（绝不修改原文件名），返回规范化目录路径或 None。"""
    canonical = canonicalize_relative_path(raw_dir, max_depth=_MAX_INPLACE_DEPTH)
    if canonical is None:
        return None
    if locked_norm_map is not None:
        canonical = locked_norm_map.get(_normalize_dir_key(canonical))
        if canonical is None:
            return None

    clean_reason = reason.strip() or "AI 语义分类建议"
    is_low = confidence < confidence_threshold
    plan.category = canonical
    plan.target_path = base_dir.joinpath(*canonical.split("/"), plan.source_path.name)
    plan.source = "ai"
    plan.confidence = confidence
    plan.ai_low_confidence = is_low
    if is_low:
        plan.reason = f"AI 建议（低置信度 {confidence:.0%}，请人工核对）：{clean_reason}"
    else:
        plan.reason = f"AI 建议：{clean_reason}"
    return canonical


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
        f"tax|v2|{config.ai_model}|{profile_label}|{user_instruction}|{overview_json}"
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
) -> str | None:
    """校验并应用单条图书馆决策：严守 1~2 级白名单，未命中保留原本地规则与未批准锁。"""
    if raw_dir == _UNMATCHED_SENTINEL:
        return _UNMATCHED_SENTINEL

    canonical = canonicalize_relative_path(raw_dir, max_depth=_MAX_INPLACE_DEPTH)
    if canonical is None:
        return None
    canonical_dir = allowed_norm_map.get(_normalize_dir_key(canonical))
    if canonical_dir is None:
        return None

    was_unmatched = plan.requires_new_dir
    is_low = confidence < confidence_threshold
    clean_reason = reason.strip() or "AI 语义分类建议"

    plan.category = canonical_dir
    plan.target_path = base_dir.joinpath(*canonical_dir.split("/"), plan.source_path.name)
    plan.source = "ai"
    plan.confidence = confidence
    plan.ai_low_confidence = is_low
    if was_unmatched:
        plan.requires_new_dir = False
        plan.user_approved = True
        # 低置信度命中原待请示项时保持未勾选，交由用户复核
        plan.selected = not is_low
    if is_low:
        plan.reason = f"AI 匹配现有目录（低置信度 {confidence:.0%}，请人工核对）：{clean_reason}"
    else:
        plan.reason = f"AI 匹配现有目录：{clean_reason}"
    return canonical_dir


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
        base_dir = root_dir if root_dir is not None else _infer_base_dir(plan)
        plan.category = canonical
        plan.target_path = base_dir.joinpath(*canonical.split("/"), plan.source_path.name)
        plan.source = "mock_ai"
        plan.confidence = conf
        plan.ai_low_confidence = conf < confidence_threshold
        if plan.ai_low_confidence:
            low_conf_count += 1
        plan.reason = f"[离线模拟] {desc}"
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
) -> tuple[str | None, str]:
    """在真实 1~2 级白名单内匹配图书馆目标（二级优先，支持目录名关键词与样本文件名语义）。"""
    ordered = sorted(sorted_allowed, key=lambda p: (0 if "/" in p else 1, p))

    # 1. 目录名（二级优先叶子名）直接命中语义关键词
    for path in ordered:
        leaf = path.split("/")[-1].casefold()
        if any(_keyword_in_text(kw, leaf) for kw in lib_kws):
            return path, f"目录名命中语义「{path}」"

    # 2. 个性化目录通过 samples 样本文件名共享同一主题词命中
    for path in ordered:
        samples = samples_by_path.get(path, [])
        for sample_name in samples:
            sample_lower = sample_name.casefold()
            if any(_keyword_in_text(kw, sample_lower) for kw in file_kws):
                return path, f"参考目录样本「{sample_name}」匹配「{path}」"

    return None, ""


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
    """离线 Mock 图书馆文件名语义模拟（严守真实 1~2 级白名单，绝不编造新目录）。"""
    sorted_allowed, allowed_norm_map = _normalize_library_whitelist(allowed_dirs, library_catalog)
    if not sorted_allowed:
        return AIEnhanceResult(
            plans=plans,
            used_ai=False,
            notice="当前为离线 Mock 模式（图书馆暂无可用现有目录），已保留本地规则与请示状态。",
            fallback_reason="mock_mode",
        )

    sanitized_catalog = _sanitize_library_catalog(library_catalog, allowed_norm_map)
    samples_by_path: dict[str, list[str]] = {}
    for entry in sanitized_catalog:
        raw_samples = entry.get("samples")
        if isinstance(raw_samples, list):
            samples_by_path[str(entry["path"])] = [str(s) for s in raw_samples]

    candidates = _select_library_candidates(plans, sorted_allowed, ai_scope=ai_scope)
    matched_count = 0
    low_conf_count = 0

    for _idx, plan in candidates:
        parent_dir = _extract_parent_dir(plan, source_root)
        hit = _match_mock_semantic_rule(plan.source_path.name, plan.source_path.suffix, parent_dir)
        if hit is None:
            continue
        file_kws, _inplace_dir, lib_kws, conf, desc = hit
        target_path_str, match_why = _match_mock_library_target(
            file_kws, lib_kws, sorted_allowed, samples_by_path
        )
        if target_path_str is None:
            continue

        base_dir = root_dir if root_dir is not None else _infer_base_dir(plan)
        was_unmatched = plan.requires_new_dir
        is_low = conf < confidence_threshold
        plan.category = target_path_str
        plan.target_path = base_dir.joinpath(*target_path_str.split("/"), plan.source_path.name)
        plan.source = "mock_ai"
        plan.confidence = conf
        plan.ai_low_confidence = is_low
        if is_low:
            low_conf_count += 1
        if was_unmatched:
            plan.requires_new_dir = False
            plan.user_approved = True
            plan.selected = not is_low
        plan.reason = f"[离线模拟] {desc}（{match_why}）"
        matched_count += 1

    if matched_count > 0:
        notice = (
            f"当前为离线 Mock 模式，已启用图书馆文件名语义模拟"
            f"（命中现有目录 {matched_count} 项，零 API 消耗；未命中项保持请示保护）。"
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
    on_stage: Callable[[str], None] | None,
) -> AIEnhanceResult:
    """图书馆模式 AI 二级语义路由：样本感知 + 严格 1~2 级白名单 + 缓存 + 低置信度复核。"""
    sorted_allowed, allowed_norm_map = _normalize_library_whitelist(allowed_dirs, library_catalog)

    if not sorted_allowed:
        return AIEnhanceResult(
            plans=plans,
            used_ai=False,
            notice="图书馆暂无可用现有目录，已保留本地规则与请示状态。",
            fallback_reason="empty_allowed_dirs",
        )

    candidates = _select_library_candidates(plans, sorted_allowed, ai_scope=ai_scope)
    if not candidates:
        return AIEnhanceResult(
            plans=plans,
            used_ai=False,
            notice="图书馆智能补全模式下，现有条目均已由本地规则精准匹配。",
        )

    clean_instruction = _sanitize_instruction(user_instruction)
    clean_profile = profile_label.strip()
    sanitized_catalog = _sanitize_library_catalog(library_catalog, allowed_norm_map)
    catalog_fp = _sha256_text(
        json.dumps(sanitized_catalog or sorted_allowed, ensure_ascii=False, sort_keys=True)
    )

    # 先批量查询 SQLite 缓存（含 __UNMATCHED__ 记忆，目录树指纹变化后自动失效）
    key_by_idx: dict[int, str] = {}
    for idx, plan in candidates:
        parent_dir = _extract_parent_dir(plan, source_root)
        key_raw = (
            f"file|v2|library|{config.ai_model}|{catalog_fp}|"
            f"{clean_instruction}|{plan.source_path.name}|{plan.source_path.suffix.lower()}|{parent_dir}"
        )
        key_by_idx[idx] = _sha256_text(key_raw)

    cached_map: dict[str, dict[str, object]] = {}
    if db is not None and enable_cache:
        cached_map = db.get_ai_cache_many(list(key_by_idx.values()))

    total_tokens = 0
    applied_count = 0
    cache_hits = 0
    low_conf_count = 0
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
        if outcome is not None and outcome != _UNMATCHED_SENTINEL:
            cache_hits += 1
            applied_count += 1
            if plan.ai_low_confidence:
                low_conf_count += 1
        else:
            uncached.append((idx, plan))

    if uncached:
        client = _create_openai_client(config)
        system_prompt = _build_library_system_prompt(
            sorted_allowed,
            sanitized_catalog=sanitized_catalog or None,
            profile_label=clean_profile,
            user_instruction=clean_instruction,
        )
        batch_size = max(1, max_batch_size)
        total_batches = (len(uncached) + batch_size - 1) // batch_size
        cache_writes: list[tuple[str, str, float, str]] = []

        for batch_no, start in enumerate(range(0, len(uncached), batch_size), start=1):
            if on_stage is not None:
                on_stage(f"正在匹配图书馆目录（第 {batch_no}/{total_batches} 批）...")
            chunk = uncached[start : start + batch_size]
            chunk_id_map = {idx: plan for idx, plan in chunk}
            payload = {
                "files": [
                    {
                        "id": idx,
                        "name": plan.source_path.name,
                        "ext": plan.source_path.suffix.lower(),
                        "parent_dir": _extract_parent_dir(plan, source_root),
                        "current_category": plan.category,
                        "locally_unmatched": plan.requires_new_dir,
                    }
                    for idx, plan in chunk
                ]
            }

            raw_content, finish_reason, tokens = _call_with_fast_fallback(
                client, config, system_prompt, payload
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
                reason = str(item.get("reason", "AI 语义分类建议")).strip() or "AI 语义分类建议"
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
                if outcome is None:
                    continue
                if outcome == _UNMATCHED_SENTINEL:
                    cache_writes.append((key_by_idx[idx], _UNMATCHED_SENTINEL, conf, reason))
                    continue

                applied_count += 1
                if plan.ai_low_confidence:
                    low_conf_count += 1
                cache_writes.append((key_by_idx[idx], outcome, conf, reason))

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
        estimated_cost_rmb=cost_rmb,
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
            locked_norm_map = {_normalize_dir_key(e["path"]): e["path"] for e in locked_taxonomy}

    taxonomy_paths = [e["path"] for e in locked_taxonomy]
    taxonomy_fp = _sha256_text(json.dumps(taxonomy_paths, ensure_ascii=False)) if taxonomy_paths else "open"

    # Stage 2：先批量查询本地 SQLite 缓存
    key_by_idx: dict[int, str] = {}
    for idx, plan in candidates:
        parent_dir = _extract_parent_dir(plan, source_root)
        key_raw = (
            f"file|v2|inplace|{config.ai_model}|{taxonomy_fp}|"
            f"{clean_instruction}|{plan.source_path.name}|{plan.source_path.suffix.lower()}|{parent_dir}"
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
        system_prompt = _build_inplace_system_prompt(locked_taxonomy, clean_profile, clean_instruction)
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
            payload = {
                "files": [
                    {
                        "id": idx,
                        "name": plan.source_path.name,
                        "ext": plan.source_path.suffix.lower(),
                        "parent_dir": _extract_parent_dir(plan, source_root),
                        "current_category": plan.category,
                    }
                    for idx, plan in chunk
                ]
            }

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
                reason = str(item.get("reason", "AI 语义分类建议")).strip() or "AI 语义分类建议"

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
