"""Milestone 1 单元测试：AI 分类护栏、DeepSeek 调用契约与快速降级（纯 Mock，不联网）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.ai_planner import enhance_plan_with_ai, is_safe_rename
from core.config import AppConfig
from core.models import PlanItem


class _FakeHTTPStatusError(Exception):
    def __init__(self, status_code: int, message: str = "api error") -> None:
        super().__init__(message)
        self.status_code = status_code


def _make_config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        mock_mode=False,
        ai_api_key="sk-test-valid-key-123",
        ai_base_url="https://api.deepseek.com",
        ai_model="deepseek-v4-flash",
        ai_timeout_seconds=15.0,
        data_dir=tmp_path,
    )


def _install_fake_openai(monkeypatch: pytest.MonkeyPatch, responder):
    """用可控的伪造 openai 模块替换真实客户端，记录构造参数与调用次数。"""
    recorded: dict[str, object] = {"init_kwargs": None, "call_kwargs": [], "calls": 0}

    class FakeCompletions:
        def create(self, **kwargs):
            recorded["calls"] = int(recorded["calls"]) + 1
            recorded["call_kwargs"].append(kwargs)  # type: ignore[union-attr]
            return responder(recorded["calls"], kwargs)

    class FakeOpenAI:
        def __init__(self, **kwargs) -> None:
            recorded["init_kwargs"] = kwargs
            self.chat = SimpleNamespace(completions=FakeCompletions())

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=FakeOpenAI))
    return recorded


def _fake_response(content: str, *, finish_reason: str = "stop", tokens: int = 42):
    return SimpleNamespace(
        choices=[SimpleNamespace(finish_reason=finish_reason, message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(total_tokens=tokens),
    )


def test_is_safe_rename_validation() -> None:
    assert is_safe_rename("report.pdf", "实验报告_终稿.pdf") is True
    assert is_safe_rename("report.pdf", "实验报告.docx") is False
    assert is_safe_rename("report.pdf", "../evil.pdf") is False
    assert is_safe_rename("report.pdf", "sub/evil.pdf") is False
    assert is_safe_rename("report.pdf", "bad:name.pdf") is False
    assert is_safe_rename("report.pdf", "CON.pdf") is False


def test_library_mode_whitelist_blocks_traversal_hallucination_and_duplicates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    lib = tmp_path / "lib"
    src.mkdir()
    (lib / "课程资料").mkdir(parents=True)

    plans = [
        PlanItem(
            source_path=src / "hw.pdf",
            target_path=lib / "文档" / "hw.pdf",
            size_bytes=100,
            category="文档",
            action="move",
            source="rule",
            selected=False,
            requires_new_dir=True,
            user_approved=False,
        ),
        PlanItem(
            source_path=src / "hack.txt",
            target_path=lib / "文档" / "hack.txt",
            size_bytes=100,
            category="文档",
            action="move",
            source="rule",
            selected=False,
            requires_new_dir=True,
            user_approved=False,
        ),
        PlanItem(
            source_path=src / "hallucinate.mp3",
            target_path=lib / "音视频" / "hallucinate.mp3",
            size_bytes=100,
            category="音视频",
            action="move",
            source="rule",
            selected=False,
            requires_new_dir=True,
            user_approved=False,
        ),
    ]

    payload = json.dumps(
        {
            "decisions": [
                {"id": 0, "target_dir": "课程资料", "reason": "匹配课程"},
                # 重复 id=0 企图篡改，应被忽略
                {"id": 0, "target_dir": "幻觉目录", "reason": "duplicate"},
                # 路径穿越，应被拦截
                {"id": 1, "target_dir": "../../etc", "reason": "traversal"},
                # 幻觉新目录（不在 allowed_dirs 中），应被拦截
                {"id": 2, "target_dir": "音乐库", "reason": "hallucination"},
            ]
        },
        ensure_ascii=False,
    )
    recorded = _install_fake_openai(monkeypatch, lambda _c, _kw: _fake_response(payload))

    res = enhance_plan_with_ai(
        plans,
        _make_config(tmp_path),
        root_dir=lib,
        allowed_dirs=["课程资料"],
    )

    assert res.used_ai is True
    # 校验客户端与请求契约
    assert recorded["init_kwargs"]["max_retries"] == 0  # type: ignore[index]
    assert recorded["init_kwargs"]["timeout"] == 15.0  # type: ignore[index]
    call_kw = recorded["call_kwargs"][0]  # type: ignore[index]
    assert call_kw["extra_body"] == {"thinking": {"type": "disabled"}}
    assert call_kw["response_format"] == {"type": "json_object"}
    assert call_kw["max_tokens"] == 4096

    # id=0 合法匹配白名单
    assert plans[0].target_path == lib / "课程资料" / "hw.pdf"
    assert plans[0].source == "ai"
    assert plans[0].requires_new_dir is False
    assert plans[0].user_approved is True

    # id=1 路径穿越 -> 强制保留原本地规则结果与未批准状态
    assert plans[1].target_path == lib / "文档" / "hack.txt"
    assert plans[1].requires_new_dir is True
    assert plans[1].user_approved is False
    assert plans[1].selected is False

    # id=2 幻觉目录 -> 强制保留原本地规则结果与未批准状态
    assert plans[2].target_path == lib / "音视频" / "hallucinate.mp3"
    assert plans[2].requires_new_dir is True
    assert plans[2].user_approved is False
    assert plans[2].selected is False


def test_markdown_fenced_json_is_parsed_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    src.mkdir()
    plans = [
        PlanItem(
            source_path=src / "notes.md",
            target_path=src / "文档" / "notes.md",
            size_bytes=50,
            category="文档",
            action="move",
            source="rule",
        )
    ]
    fenced = '```json\n{"decisions": [{"id": 0, "target_dir": "学习笔记", "reason": "md笔记"}]}\n```'
    _install_fake_openai(monkeypatch, lambda _c, _kw: _fake_response(fenced))

    res = enhance_plan_with_ai(plans, _make_config(tmp_path), root_dir=src)
    assert res.used_ai is True
    assert plans[0].category == "学习笔记"
    assert plans[0].target_path == src / "学习笔记" / "notes.md"


def test_whitespace_and_length_truncation_trigger_fast_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    src.mkdir()
    plan = PlanItem(
        source_path=src / "a.pdf",
        target_path=src / "文档" / "a.pdf",
        size_bytes=10,
        category="文档",
        action="move",
        source="rule",
    )

    _install_fake_openai(monkeypatch, lambda _c, _kw: _fake_response("   \n  "))
    res_ws = enhance_plan_with_ai([plan], _make_config(tmp_path), root_dir=src)
    assert res_ws.used_ai is False
    assert res_ws.fallback_reason == "empty_response"

    plan.source = "rule"
    _install_fake_openai(
        monkeypatch,
        lambda _c, _kw: _fake_response('{"decisions": [{"id": 0', finish_reason="length"),
    )
    res_len = enhance_plan_with_ai([plan], _make_config(tmp_path), root_dir=src)
    assert res_len.used_ai is False
    assert res_len.fallback_reason == "response_truncated"


def test_http_401_no_retry_and_429_retries_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("core.ai_planner.time.sleep", lambda _s: None)
    src = tmp_path / "src"
    src.mkdir()
    plan = PlanItem(
        source_path=src / "a.pdf",
        target_path=src / "文档" / "a.pdf",
        size_bytes=10,
        category="文档",
        action="move",
        source="rule",
    )

    def raise_401(_c, _kw):
        raise _FakeHTTPStatusError(401, "invalid key")

    rec_401 = _install_fake_openai(monkeypatch, raise_401)
    res_401 = enhance_plan_with_ai([plan], _make_config(tmp_path), root_dir=src)
    assert res_401.used_ai is False
    assert res_401.fallback_reason == "http_401"
    assert rec_401["calls"] == 1

    plan.source = "rule"

    def raise_429(_c, _kw):
        raise _FakeHTTPStatusError(429, "rate limit")

    rec_429 = _install_fake_openai(monkeypatch, raise_429)
    res_429 = enhance_plan_with_ai([plan], _make_config(tmp_path), root_dir=src)
    assert res_429.used_ai is False
    assert res_429.fallback_reason == "http_429"
    assert rec_429["calls"] == 2
