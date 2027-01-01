"""T2 单元测试：原地整理 AI 两阶段引擎、二级路径安全、smart 路由、低置信度与 SQLite 缓存。"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.ai_planner import (
    canonicalize_relative_path,
    enhance_plan_with_ai,
    is_safe_relative_path,
)
from core.config import AppConfig
from core.db import HistoryDB
from core.models import PlanItem


def _make_config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        mock_mode=False,
        ai_api_key="sk-test-t2-key-123",
        ai_base_url="https://api.deepseek.com",
        ai_model="deepseek-v4-flash",
        ai_timeout_seconds=15.0,
        data_dir=tmp_path,
    )


def _fake_response(content: str, *, finish_reason: str = "stop", tokens: int = 100):
    return SimpleNamespace(
        choices=[SimpleNamespace(finish_reason=finish_reason, message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(total_tokens=tokens),
    )


def _install_fake_openai(monkeypatch: pytest.MonkeyPatch, responder) -> dict[str, object]:
    recorded: dict[str, object] = {"calls": 0, "call_kwargs": []}

    class FakeCompletions:
        def create(self, **kwargs):
            recorded["calls"] = int(recorded["calls"]) + 1
            recorded["call_kwargs"].append(kwargs)  # type: ignore[union-attr]
            return responder(recorded["calls"], kwargs)

    class FakeOpenAI:
        def __init__(self, **_kwargs) -> None:
            self.chat = SimpleNamespace(completions=FakeCompletions())

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=FakeOpenAI))
    return recorded


def _make_plan(
    src_root: Path,
    rel_src: str,
    *,
    category: str = "文档",
    action: str = "move",
) -> PlanItem:
    src = src_root / rel_src
    return PlanItem(
        source_path=src,
        target_path=src_root / category / src.name,
        size_bytes=128,
        category=category,
        action=action,  # type: ignore[arg-type]
        source="rule",
    )


def test_is_safe_relative_path_allows_two_levels_and_blocks_three_or_unsafe() -> None:
    assert canonicalize_relative_path("课程学习/现代软件设计") == "课程学习/现代软件设计"
    assert canonicalize_relative_path("财务报销\\电子发票") == "财务报销/电子发票"
    assert is_safe_relative_path("文档资料") is True
    assert is_safe_relative_path("a/b/c") is False
    assert is_safe_relative_path("../escape") is False
    assert is_safe_relative_path("a/../b") is False
    assert is_safe_relative_path("C:/Windows") is False
    assert is_safe_relative_path("/leading") is False
    assert is_safe_relative_path("a//b") is False
    assert is_safe_relative_path("CON/docs") is False
    assert is_safe_relative_path("bad:name") is False


def test_two_stage_60_files_three_batches_zero_drift_and_preserves_filenames(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src_root = tmp_path / "workspace"
    plans = [
        _make_plan(
            src_root,
            f"课程目录_{i % 3}/实验报告_{i}.pdf" if i % 2 == 0 else f"票据_{i}/电子发票_{i}.pdf",
            category="文档",
        )
        for i in range(60)
    ]

    def responder(call_no: int, kwargs: dict[str, object]):
        if call_no == 1:
            # Stage 1 故意混入 1 个三级非法目录与 1 个路径穿越，验证会被清洗
            return _fake_response(
                json.dumps(
                    {
                        "taxonomy": [
                            {"path": "课程学习/现代软件设计", "desc": "课程讲义与实验"},
                            {"path": "财务报销/电子发票", "desc": "发票凭证"},
                            {"path": "非法/三级/目录", "desc": "应被丢弃"},
                            {"path": "../越界", "desc": "应被丢弃"},
                        ]
                    },
                    ensure_ascii=False,
                ),
                tokens=80,
            )
        payload = json.loads(str(kwargs["messages"][1]["content"]))  # type: ignore[index]
        decisions = []
        for entry in payload["files"]:
            idx = entry["id"]
            if idx == 1:
                # 企图漂移出锁定骨架 -> 应被拦截保留本地规则
                decisions.append({"id": idx, "target_dir": "随手新建的漂移目录", "confidence": 0.99, "reason": "drift"})
            elif idx == 2:
                # 企图返回三级目录 -> 应被拦截保留本地规则
                decisions.append({"id": idx, "target_dir": "财务报销/电子发票/2026", "confidence": 0.99, "reason": "deep"})
            else:
                target = "课程学习/现代软件设计" if idx % 2 == 0 else "财务报销/电子发票"
                # 故意附带 rename 字段，验证原地模式绝不改原文件名
                decisions.append({
                    "id": idx,
                    "target_dir": target,
                    "rename": f"篡改名_{idx}.pdf",
                    "confidence": 0.94,
                    "reason": "语义匹配",
                })
        return _fake_response(json.dumps({"decisions": decisions}, ensure_ascii=False), tokens=120)

    recorded = _install_fake_openai(monkeypatch, responder)
    stages: list[str] = []

    res = enhance_plan_with_ai(
        plans,
        _make_config(tmp_path),
        root_dir=src_root,
        max_batch_size=25,
        ai_scope="full",
        user_instruction="按课程和发票整理",
        profile_label="学生 / 科研党",
        source_root=src_root,
        on_stage=stages.append,
    )

    assert res.used_ai is True
    assert recorded["calls"] == 4  # 1 次 Stage 1 + 3 批 Stage 2 (25 + 25 + 10)
    assert res.taxonomy_dirs == ["课程学习/现代软件设计", "财务报销/电子发票"]
    assert res.estimated_tokens == 80 + 120 * 3
    assert any("1/2" in s for s in stages)
    assert sum(1 for s in stages if "2/2" in s) == 3

    call_kwargs = recorded["call_kwargs"]
    stage1_sys = str(call_kwargs[0]["messages"][0]["content"])  # type: ignore[index]
    assert "学生 / 科研党" in stage1_sys
    assert "按课程和发票整理" in stage1_sys

    # 3 个 Stage 2 批次 System Prompt 必须完全一致（吃满前缀缓存）
    stage2_sys_prompts = [str(call_kwargs[i]["messages"][0]["content"]) for i in (1, 2, 3)]  # type: ignore[index]
    assert len(set(stage2_sys_prompts)) == 1
    assert "课程学习/现代软件设计" in stage2_sys_prompts[0]
    assert "非法/三级/目录" not in stage2_sys_prompts[0]

    # 验证传入了 parent_dir 上下文
    stage2_user = json.loads(str(call_kwargs[1]["messages"][1]["content"]))  # type: ignore[index]
    assert stage2_user["files"][0]["parent_dir"] == "课程目录_0"

    # 校验正常归位且原文件名未修改
    assert plans[0].category == "课程学习/现代软件设计"
    assert plans[0].target_path == src_root / "课程学习" / "现代软件设计" / "实验报告_0.pdf"
    assert plans[0].source == "ai"
    assert plans[0].confidence == 0.94

    # 漂移项与三级项被拦截，保留原本地规则
    assert plans[1].source == "rule"
    assert plans[1].category == "文档"
    assert plans[2].source == "rule"
    assert plans[2].category == "文档"


def test_smart_scope_filters_obvious_non_semantic_files_while_full_sends_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src_root = tmp_path / "src"
    plans = [
        _make_plan(src_root, "setup.exe", category="安装包"),
        _make_plan(src_root, "font.ttf", category="字体"),
        _make_plan(src_root, "song.mp3", category="音频"),
        _make_plan(src_root, "2026阿里云发票.pdf", category="文档"),
        _make_plan(src_root, "mystery.xyz", category="其他"),
        _make_plan(src_root, "毕业项目/helper.py", category="代码"),
    ]

    sent_names_smart: list[str] = []

    def responder_smart(_c: int, kwargs: dict[str, object]):
        payload = json.loads(str(kwargs["messages"][1]["content"]))  # type: ignore[index]
        sent_names_smart.extend(item["name"] for item in payload["files"])
        return _fake_response(
            json.dumps(
                {
                    "decisions": [
                        {"id": item["id"], "target_dir": "智能分类", "confidence": 0.9, "reason": "ok"}
                        for item in payload["files"]
                    ]
                },
                ensure_ascii=False,
            )
        )

    _install_fake_openai(monkeypatch, responder_smart)
    enhance_plan_with_ai(
        plans,
        _make_config(tmp_path),
        root_dir=src_root,
        ai_scope="smart",
        source_root=src_root,
    )
    assert set(sent_names_smart) == {"2026阿里云发票.pdf", "mystery.xyz", "helper.py"}
    assert plans[0].source == "rule"  # setup.exe 未送检

    # 全量模式应全部送检（6 项 < 8，单阶段）
    sent_names_full: list[str] = []

    def responder_full(_c: int, kwargs: dict[str, object]):
        payload = json.loads(str(kwargs["messages"][1]["content"]))  # type: ignore[index]
        sent_names_full.extend(item["name"] for item in payload["files"])
        return _fake_response(json.dumps({"decisions": []}, ensure_ascii=False))

    _install_fake_openai(monkeypatch, responder_full)
    enhance_plan_with_ai(
        plans,
        _make_config(tmp_path),
        root_dir=src_root,
        ai_scope="full",
        source_root=src_root,
    )
    assert len(sent_names_full) == 6


def test_low_confidence_flagging_and_threshold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src_root = tmp_path / "src"
    plans = [
        _make_plan(src_root, "a.pdf", category="文档"),
        _make_plan(src_root, "b.pdf", category="文档"),
    ]
    _install_fake_openai(
        monkeypatch,
        lambda _c, _kw: _fake_response(
            json.dumps(
                {
                    "decisions": [
                        {"id": 0, "target_dir": "财务报销", "confidence": 0.91, "reason": "清晰"},
                        {"id": 1, "target_dir": "杂项资料", "confidence": 0.42, "reason": "不确定"},
                    ]
                },
                ensure_ascii=False,
            )
        ),
    )

    res = enhance_plan_with_ai(
        plans,
        _make_config(tmp_path),
        root_dir=src_root,
        confidence_threshold=0.65,
    )
    assert res.used_ai is True
    assert res.low_confidence_count == 1
    assert plans[0].ai_low_confidence is False
    assert plans[1].ai_low_confidence is True
    assert plans[1].confidence == 0.42


def test_sqlite_cache_eliminates_second_run_api_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = HistoryDB(tmp_path / "cache.db")
    src_root = tmp_path / "src"

    def make_batch() -> list[PlanItem]:
        return [_make_plan(src_root, f"讲义_{i}.pdf", category="文档") for i in range(10)]

    def responder(call_no: int, kwargs: dict[str, object]):
        if call_no == 1:
            return _fake_response(
                json.dumps({"taxonomy": [{"path": "课程讲义", "desc": "课堂材料"}]}, ensure_ascii=False),
                tokens=60,
            )
        payload = json.loads(str(kwargs["messages"][1]["content"]))  # type: ignore[index]
        return _fake_response(
            json.dumps(
                {
                    "decisions": [
                        {"id": item["id"], "target_dir": "课程讲义", "confidence": 0.95, "reason": "讲义"}
                        for item in payload["files"]
                    ]
                },
                ensure_ascii=False,
            ),
            tokens=100,
        )

    recorded = _install_fake_openai(monkeypatch, responder)
    plans_first = make_batch()
    res1 = enhance_plan_with_ai(
        plans_first,
        _make_config(tmp_path),
        root_dir=src_root,
        source_root=src_root,
        db=db,
        enable_cache=True,
    )
    assert res1.used_ai is True
    assert recorded["calls"] == 2
    assert res1.cache_hits == 0

    # 第二轮相同文件应 0 次 API 调用，全部命中本地缓存
    plans_second = make_batch()
    res2 = enhance_plan_with_ai(
        plans_second,
        _make_config(tmp_path),
        root_dir=src_root,
        source_root=src_root,
        db=db,
        enable_cache=True,
    )
    assert res2.used_ai is True
    assert recorded["calls"] == 2
    assert res2.cache_hits == 10
    assert res2.estimated_tokens == 0
    assert all(p.category == "课程讲义" and p.source == "ai" for p in plans_second)


def test_stage1_empty_or_invalid_gracefully_falls_back_to_single_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src_root = tmp_path / "src"
    plans = [_make_plan(src_root, f"doc_{i}.pdf", category="文档") for i in range(8)]

    def responder(call_no: int, kwargs: dict[str, object]):
        if call_no == 1:
            return _fake_response('{"taxonomy": [{"path": "a/b/c/d"}]}', tokens=30)
        payload = json.loads(str(kwargs["messages"][1]["content"]))  # type: ignore[index]
        return _fake_response(
            json.dumps(
                {
                    "decisions": [
                        {"id": item["id"], "target_dir": "参考资料/PDF", "confidence": 0.88, "reason": "单阶段兜底"}
                        for item in payload["files"]
                    ]
                },
                ensure_ascii=False,
            ),
            tokens=90,
        )

    recorded = _install_fake_openai(monkeypatch, responder)
    res = enhance_plan_with_ai(
        plans,
        _make_config(tmp_path),
        root_dir=src_root,
        source_root=src_root,
    )
    assert res.used_ai is True
    assert recorded["calls"] == 2
    assert res.taxonomy_dirs == []
    assert all(p.category == "参考资料/PDF" and p.source == "ai" for p in plans)
