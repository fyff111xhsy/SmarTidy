"""多模型兼容单元测试：Qwen3/Qwen3.6 关思考参数、<think> 剥离与 429 并发队列诊断（纯 Mock，无真实密钥）。"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.ai_planner import enhance_plan_with_ai
from core.config import AppConfig, build_disable_thinking_extra_body
from core.config import test_ai_connection as probe_ai_connection
from core.models import PlanItem


class _FakeRateLimitError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.status_code = 429


def _make_qwen_config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        mock_mode=False,
        ai_api_key="sk-fake-qwen-key-for-unit-test",
        ai_base_url="https://example.edu.cn/v1",
        ai_model="qwen3.6-35b-a3b",
        ai_timeout_seconds=60.0,
        data_dir=tmp_path,
    )


def test_build_disable_thinking_extra_body_by_model_family() -> None:
    assert build_disable_thinking_extra_body("deepseek-v4-flash") == {"thinking": {"type": "disabled"}}
    assert build_disable_thinking_extra_body("qwen3.6-35b-a3b") == {
        "chat_template_kwargs": {"enable_thinking": False}
    }
    assert build_disable_thinking_extra_body("gpt-4o-mini") is None


def test_qwen3_sends_chat_template_kwargs_and_strips_think_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded: dict[str, object] = {}

    class FakeCompletions:
        def create(self, **kwargs):
            recorded["call_kwargs"] = kwargs
            raw = (
                "<think>分析文件名：包含电子发票，应归入财务报销。</think>\n"
                '```json\n{"decisions": [{"id": 0, "target_dir": "财务报销/电子发票", '
                '"confidence": 0.96, "reason": "电子发票"}]}\n```'
            )
            return SimpleNamespace(
                choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=raw))],
                usage=SimpleNamespace(total_tokens=150),
            )

    class FakeOpenAI:
        def __init__(self, **_kwargs) -> None:
            self.chat = SimpleNamespace(completions=FakeCompletions())

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=FakeOpenAI))
    src = tmp_path / "src"
    plan = PlanItem(
        source_path=src / "2026阿里云电子发票.pdf",
        target_path=src / "文档" / "2026阿里云电子发票.pdf",
        size_bytes=120,
        category="文档",
        action="move",
        source="rule",
    )

    res = enhance_plan_with_ai([plan], _make_qwen_config(tmp_path), root_dir=src)
    assert res.used_ai is True
    assert recorded["call_kwargs"]["extra_body"] == {  # type: ignore[index]
        "chat_template_kwargs": {"enable_thinking": False}
    }
    assert plan.category == "财务报销/电子发票"
    assert plan.target_path == src / "财务报销" / "电子发票" / "2026阿里云电子发票.pdf"
    assert plan.source == "ai"


def test_test_ai_connection_qwen_429_shows_server_busy_detail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeCompletions:
        def create(self, **_kwargs):
            raise _FakeRateLimitError("当前生成任务已满（4 路并发），请稍后重试")

    class FakeOpenAI:
        def __init__(self, **_kwargs) -> None:
            self.chat = SimpleNamespace(completions=FakeCompletions())

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=FakeOpenAI))
    res = probe_ai_connection(_make_qwen_config(tmp_path))
    assert res.ok is False
    assert "429" in res.message
    assert "地址与 Key 已连通" in res.message
    assert "4 路并发" in res.message
