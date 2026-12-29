"""AI 智能分类增强模块（兼容 DeepSeek / OpenAI SDK，支持离线 Mock 降级与图书馆白名单护栏）。

文件作用：
- 当 `MOCK_MODE=false` 且配置了有效 `AI_API_KEY` 时，调用大模型对文件名进行语义化一级分类优化。
- 隐私保护边界：仅发送文件名、扩展名与当前分类等元信息，绝不读取或上传任何文件内容。
- 安全护栏：
  1. 图书馆模式下强制传入现有目录白名单 `allowed_dirs`，并通过确定性后置校验拦截越界/路径穿越；
  2. AI 建议绝不允许直接覆写 `root_dir`、扩展名或绕过未批准目录保护。
- 稳定性保障：关闭 SDK 隐式长重试，按 HTTP 状态码快速降级，妥善处理截断、Markdown 围栏和纯空格响应。
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from core.config import AppConfig
from core.models import PlanItem

_NO_RETRY_STATUS_CODES = frozenset({400, 401, 402, 413, 422})
_RETRY_ONCE_STATUS_CODES = frozenset({408, 429, 500, 503, 504})
_WINDOWS_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)
_ILLEGAL_WIN_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_UNMATCHED_SENTINEL = "__UNMATCHED__"
_DEFAULT_BATCH_SIZE = 30


@dataclass(slots=True)
class AIEnhanceResult:
    """AI 增强执行结果及降级追踪信息。"""

    plans: list[PlanItem]
    used_ai: bool
    notice: str
    estimated_tokens: int = 0
    fallback_reason: str = ""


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


def is_safe_rename(original_name: str, proposed_name: str) -> bool:
    """校验重命名建议：拒绝非法字符、路径分隔符、保留名，且必须保留原扩展名。"""
    if not _is_safe_single_segment(proposed_name):
        return False
    return Path(original_name).suffix.lower() == Path(proposed_name.strip()).suffix.lower()


def _strip_json_fences(raw_text: str) -> str:
    """剥离首尾空白及潜在的 ```json ... ``` Markdown 代码围栏。"""
    text = raw_text.strip()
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


def _build_system_prompt(allowed_dirs: list[str] | None) -> str:
    """构建前缀稳定的 System Prompt（包含 json 关键词与示例结构，适配前缀缓存）。"""
    if allowed_dirs is not None:
        dirs_json = json.dumps(allowed_dirs, ensure_ascii=False)
        return (
            "你是谨慎的本地文件归档分类助手。请严格根据文件名元信息，从允许的现有图书馆目录白名单中选择最匹配的一项。\n"
            f"允许的目标目录白名单（allowed_dirs）：{dirs_json}\n"
            f"如果文件与所有现有目录都不匹配，必须返回 \"{_UNMATCHED_SENTINEL}\"，绝对禁止编造新目录名或返回路径分隔符。\n"
            "请严格输出合法的 json 对象，示例格式：\n"
            '{"decisions": [{"id": 0, "target_dir": "课程资料", "reason": "课程讲义PDF"}]}'
        )
    return (
        "你是本地文件整理助手。请根据文件名与当前分类，将文件归入更清晰的中文一级目录"
        "（如：课程作业、学习资料、财务凭证、截图与图片、软件安装包、压缩归档、代码项目、其他）。\n"
        "目标目录名必须是单层中文或英文名称，禁止包含斜杠、反斜杠或 .. 等路径字符。\n"
        "请严格输出合法的 json 对象，示例格式：\n"
        '{"decisions": [{"id": 0, "target_dir": "课程作业", "reason": "包含实验报告关键词"}]}'
    )


def _call_with_fast_fallback(
    client: object,
    config: AppConfig,
    system_prompt: str,
    batch_items: list[dict[str, object]],
) -> tuple[str, str | None, int]:
    """执行单批模型调用；对 400/401/402/413/422 立即失败，对瞬时错误最多重试 1 次。"""
    user_content = json.dumps({"files": batch_items}, ensure_ascii=False)
    kwargs = {
        "model": config.ai_model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "temperature": 0.1,
        "max_tokens": 4096,
        "response_format": {"type": "json_object"},
        "extra_body": {"thinking": {"type": "disabled"}},
    }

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
                time.sleep(0.3)
                continue
            raise
    assert last_exc is not None
    raise last_exc


def _mark_fallback(plans: list[PlanItem]) -> None:
    """将尚未被 AI 优化的本地规则条目统一标记为 mock_fallback。"""
    for plan in plans:
        if plan.source == "rule":
            plan.source = "mock_fallback"


def enhance_plan_with_ai(
    plans: list[PlanItem],
    config: AppConfig,
    root_dir: Path | None = None,
    *,
    allowed_dirs: Sequence[str] | None = None,
    max_batch_size: int = _DEFAULT_BATCH_SIZE,
) -> AIEnhanceResult:
    """对整理方案进行可选 AI 语义分类优化。

    参数说明：
    - `allowed_dirs`：图书馆模式必须传入现有目录白名单；传入后启用严格白名单校验闸门。
    - `max_batch_size`：单批发送给模型的最大文件数（默认 30）。
    """
    if not plans:
        return AIEnhanceResult(plans=plans, used_ai=False, notice="没有需要优化的文件。")

    if config.mock_mode:
        return AIEnhanceResult(
            plans=plans,
            used_ai=False,
            notice="当前为离线 Mock 模式，已使用本地规则引擎生成方案。",
            fallback_reason="mock_mode",
        )

    if not config.has_valid_ai_key:
        return AIEnhanceResult(
            plans=plans,
            used_ai=False,
            notice="未检测到有效的 AI_API_KEY，已自动降级为本地规则引擎。",
            fallback_reason="missing_api_key",
        )

    candidates = [
        (i, p) for i, p in enumerate(plans) if p.action == "move"
    ]
    if not candidates:
        return AIEnhanceResult(plans=plans, used_ai=False, notice="无普通移动项需 AI 分类。")

    sorted_allowed: list[str] | None = None
    allowed_norm_map: dict[str, str] = {}
    if allowed_dirs is not None:
        sorted_allowed = sorted({d.strip() for d in allowed_dirs if _is_safe_single_segment(d)})
        allowed_norm_map = {_normalize_dir_key(d): d for d in sorted_allowed}
        if not sorted_allowed:
            return AIEnhanceResult(
                plans=plans,
                used_ai=False,
                notice="图书馆暂无可用现有目录，已保留本地规则与请示状态。",
                fallback_reason="empty_allowed_dirs",
            )

    try:
        from openai import OpenAI

        timeout = config.ai_timeout_seconds if config.ai_timeout_seconds > 0 else 15.0
        client = OpenAI(
            api_key=config.ai_api_key,
            base_url=config.ai_base_url,
            timeout=timeout,
            max_retries=0,
        )
        system_prompt = _build_system_prompt(sorted_allowed)
        batch_size = max(1, max_batch_size)
        total_tokens = 0
        applied_count = 0

        for start in range(0, len(candidates), batch_size):
            chunk = candidates[start : start + batch_size]
            chunk_id_map = {idx: plan for idx, plan in chunk}
            payload = [
                {
                    "id": idx,
                    "name": plan.source_path.name,
                    "ext": plan.source_path.suffix.lower(),
                    "current_category": plan.category,
                }
                for idx, plan in chunk
            ]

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
                reason = str(item.get("reason", "AI 语义分类建议")).strip() or "AI 语义分类建议"
                base_dir = root_dir if root_dir is not None else _infer_base_dir(plan)

                if sorted_allowed is not None:
                    # 图书馆模式确定性校验：禁止未命中项、越界路径或路径穿越
                    if raw_dir == _UNMATCHED_SENTINEL or not _is_safe_single_segment(raw_dir):
                        continue
                    canonical_dir = allowed_norm_map.get(_normalize_dir_key(raw_dir))
                    if canonical_dir is None:
                        continue
                    plan.category = canonical_dir
                    plan.target_path = base_dir / canonical_dir / plan.source_path.name
                    plan.source = "ai"
                    plan.reason = f"AI 匹配现有目录：{reason}"
                    if plan.requires_new_dir:
                        plan.requires_new_dir = False
                        plan.user_approved = True
                        plan.selected = True
                    applied_count += 1
                else:
                    if not _is_safe_single_segment(raw_dir):
                        continue
                    plan.category = raw_dir
                    plan.target_path = base_dir / raw_dir / plan.source_path.name
                    plan.source = "ai"
                    plan.reason = f"AI 建议：{reason}"
                    applied_count += 1

        return AIEnhanceResult(
            plans=plans,
            used_ai=True,
            notice=f"已完成 AI 智能分类优化（优化 {applied_count} 项，约消耗 {total_tokens} tokens）。",
            estimated_tokens=total_tokens,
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
