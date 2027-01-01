"""图书馆模式 AI 自建目录语义理解与三段式把握度放入决策单元测试（纯 Mock，无真实网络请求）。

覆盖：
1. Stage 1 自动解读用户自建空/少文件目录名（过滤幻觉目录）、将语义画像注入 Stage 2 并复用 SQLite 缓存；
2. 三段式把握度闸门（高把握直接放入 / 中把握复核或退一级 / 低于放入下限拒绝放入）与零 Token 动态重判；
3. `smart` 模式发现命中自建目录特征词的文件以及落在通用大类中的语义文件（不误送 `photo.jpg`）；
4. Stage 1 返回非法或截断 JSON 时优雅回退单阶段 Stage 2；
5. 离线模拟模式（`MOCK_MODE=true`）同样识别自建目录名并遵守把握度闸门。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.ai_planner import enhance_plan_with_ai
from core.config import AppConfig
from core.db import HistoryDB
from core.models import PlanItem


def _make_config(tmp_path: Path, *, mock_mode: bool = False) -> AppConfig:
    return AppConfig(
        mock_mode=mock_mode,
        ai_api_key="" if mock_mode else "sk-test-libdir-key-123",
        ai_base_url="https://api.deepseek.com",
        ai_model="deepseek-v4-flash",
        ai_timeout_seconds=30.0,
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


def _make_lib_plan(
    src_root: Path,
    lib_root: Path,
    filename: str,
    *,
    category: str,
    requires_new_dir: bool = False,
) -> PlanItem:
    return PlanItem(
        source_path=src_root / filename,
        target_path=lib_root.joinpath(*category.split("/"), filename),
        size_bytes=1024,
        category=category,
        action="move",
        source="rule",
        selected=not requires_new_dir,
        requires_new_dir=requires_new_dir,
        user_approved=not requires_new_dir,
    )


def test_library_stage1_profiles_custom_empty_dirs_and_reuses_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = HistoryDB(tmp_path / "libdir_cache.db")
    src = tmp_path / "src"
    lib = tmp_path / "lib"
    allowed = ["考研数学", "装修清单", "吉他谱", "工作资料", "工作资料/2025项目A", "摄影原片"]

    def responder(call_no: int, kwargs: dict[str, object]):
        if call_no == 1:
            # Stage 1 故意混入 1 个幻觉目录，验证会被白名单过滤
            return _fake_response(
                json.dumps(
                    {
                        "dir_profiles": [
                            {
                                "path": "考研数学",
                                "intent": "考研数学教材、真题与复习资料",
                                "keywords": ["高数", "线代", "张宇", "1000题"],
                                "avoid": ["英语资料", "发票"],
                            },
                            {
                                "path": "装修清单",
                                "intent": "房屋装修报价、材料清单与采购预算",
                                "keywords": ["瓷砖", "报价", "装修", "预算"],
                                "avoid": ["课程作业"],
                            },
                            {
                                "path": "幻觉不存在目录",
                                "intent": "应被过滤",
                                "keywords": ["fake"],
                                "avoid": [],
                            },
                        ]
                    },
                    ensure_ascii=False,
                ),
                tokens=90,
            )
        # Stage 2 检查 System Prompt 已包含 Stage 1 生成的语义画像
        sys_prompt = str(kwargs["messages"][0]["content"])  # type: ignore[index]
        assert "考研数学教材、真题与复习资料" in sys_prompt
        assert "1000题" in sys_prompt
        assert "房屋装修报价、材料清单与采购预算" in sys_prompt
        assert "幻觉不存在目录" not in sys_prompt
        payload = json.loads(str(kwargs["messages"][1]["content"]))  # type: ignore[index]
        decisions = []
        for entry in payload["files"]:
            if "张宇" in entry["name"] or "李林" in entry["name"]:
                decisions.append(
                    {
                        "id": entry["id"],
                        "analysis": "命中自建空目录考研数学的intent和keywords",
                        "target_dir": "考研数学",
                        "confidence": 0.94,
                        "reason": "匹配考研数学",
                    }
                )
            else:
                decisions.append(
                    {
                        "id": entry["id"],
                        "analysis": "瓷砖报价表命中装修清单用途",
                        "target_dir": "装修清单",
                        "confidence": 0.91,
                        "reason": "匹配装修清单",
                    }
                )
        return _fake_response(json.dumps({"decisions": decisions}, ensure_ascii=False), tokens=120)

    recorded = _install_fake_openai(monkeypatch, responder)
    stages: list[str] = []

    first_plans = [
        _make_lib_plan(src, lib, "张宇1000题.pdf", category="文档", requires_new_dir=True),
        _make_lib_plan(src, lib, "客厅瓷砖报价.xlsx", category="表格", requires_new_dir=True),
    ]
    res1 = enhance_plan_with_ai(
        first_plans,
        _make_config(tmp_path),
        root_dir=lib,
        allowed_dirs=allowed,
        ai_scope="smart",
        source_root=src,
        db=db,
        enable_cache=True,
        on_stage=stages.append,
    )

    assert res1.used_ai is True
    assert recorded["calls"] == 2
    assert res1.dir_profiles_count == 2
    assert any("1/2" in s for s in stages)
    assert any("2/2" in s for s in stages)
    assert first_plans[0].category == "考研数学"
    assert first_plans[0].requires_new_dir is False
    assert first_plans[1].category == "装修清单"
    assert "已解读 2 个目录" in res1.notice

    # 第二轮引入新文件，Stage 1 应零 Token 直接命中缓存（仅发起 1 次 Stage 2 调用）
    second_plans = [
        _make_lib_plan(src, lib, "李林六套卷.pdf", category="文档", requires_new_dir=True),
    ]
    res2 = enhance_plan_with_ai(
        second_plans,
        _make_config(tmp_path),
        root_dir=lib,
        allowed_dirs=allowed,
        ai_scope="smart",
        source_root=src,
        db=db,
        enable_cache=True,
    )
    assert res2.used_ai is True
    assert recorded["calls"] == 3
    assert res2.dir_profiles_count == 2
    assert res2.estimated_tokens == 120
    assert second_plans[0].category == "考研数学"


def test_library_three_zone_confidence_gate_and_live_cache_re_gating(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = HistoryDB(tmp_path / "three_zone.db")
    src = tmp_path / "src"
    lib = tmp_path / "lib"
    allowed = ["考研数学", "装修清单"]

    recorded = _install_fake_openai(
        monkeypatch,
        lambda _c, _kw: _fake_response(
            json.dumps(
                {
                    "decisions": [
                        {"id": 0, "analysis": "高度契合", "target_dir": "考研数学", "confidence": 0.91, "reason": "明确匹配"},
                        {"id": 1, "analysis": "有一定关联", "target_dir": "装修清单", "confidence": 0.52, "reason": "疑似相关"},
                        {"id": 2, "analysis": "关联极弱", "target_dir": "装修清单", "confidence": 0.31, "reason": "强行猜测"},
                    ]
                },
                ensure_ascii=False,
            )
        ),
    )

    def make_plans() -> list[PlanItem]:
        return [
            _make_lib_plan(src, lib, "高数真题.pdf", category="文档", requires_new_dir=True),
            _make_lib_plan(src, lib, "灯具参考图.jpg", category="图片", requires_new_dir=True),
            _make_lib_plan(src, lib, "外星语手册.xyz", category="其他", requires_new_dir=True),
        ]

    # 默认阈值 0.65（拒绝下限 0.40）
    first = make_plans()
    res1 = enhance_plan_with_ai(
        first,
        _make_config(tmp_path),
        root_dir=lib,
        allowed_dirs=allowed,
        confidence_threshold=0.65,
        db=db,
        enable_cache=True,
        ai_scope="smart",
    )
    assert res1.used_ai is True
    assert recorded["calls"] == 1
    assert res1.rejected_low_confidence_count == 1
    assert "把握度不足不放入 1 项" in res1.notice

    # 高把握：直接放入
    assert first[0].category == "考研数学"
    assert first[0].requires_new_dir is False
    assert first[0].selected is True
    assert first[0].ai_low_confidence is False

    # 中把握（0.40 <= 0.52 < 0.65）：待复核未勾选
    assert first[1].category == "装修清单"
    assert first[1].requires_new_dir is False
    assert first[1].selected is False
    assert first[1].ai_low_confidence is True

    # 低把握（0.31 < 0.40）：拒绝放入，保持待确认新建
    assert first[2].category == "其他"
    assert first[2].target_path == lib / "其他" / "外星语手册.xyz"
    assert first[2].requires_new_dir is True
    assert first[2].user_approved is False
    assert first[2].selected is False
    assert "低于放入下限" in first[2].reason

    # 调高阈值至 0.80（拒绝下限 0.55）：零 Token 缓存重判，0.52 实时降级为拒绝放入
    second = make_plans()
    res2 = enhance_plan_with_ai(
        second,
        _make_config(tmp_path),
        root_dir=lib,
        allowed_dirs=allowed,
        confidence_threshold=0.80,
        db=db,
        enable_cache=True,
        ai_scope="smart",
    )
    assert res2.used_ai is True
    assert recorded["calls"] == 1
    assert res2.cache_hits == 3
    assert res2.rejected_low_confidence_count == 2
    assert second[0].category == "考研数学" and second[0].selected is True
    assert second[1].category == "图片" and second[1].requires_new_dir is True and second[1].selected is False
    assert second[2].category == "其他" and second[2].requires_new_dir is True and second[2].selected is False


def test_library_smart_scope_detects_custom_dir_tokens_and_generic_bucket_semantic_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    lib = tmp_path / "lib"
    allowed = ["文档", "图片", "吉他谱", "装修清单", "考研数学"]
    plans = [
        _make_lib_plan(src, lib, "晴天吉他谱.png", category="图片"),
        _make_lib_plan(src, lib, "客厅瓷砖装修报价.pdf", category="文档"),
        _make_lib_plan(src, lib, "张宇1000题.pdf", category="文档"),
        _make_lib_plan(src, lib, "photo.jpg", category="图片"),
    ]
    sent: list[str] = []

    def responder(call_no: int, kwargs: dict[str, object]):
        if call_no == 1:
            return _fake_response(json.dumps({"dir_profiles": []}, ensure_ascii=False))
        payload = json.loads(str(kwargs["messages"][1]["content"]))  # type: ignore[index]
        sent.extend(entry["name"] for entry in payload["files"])
        return _fake_response(json.dumps({"decisions": []}, ensure_ascii=False))

    _install_fake_openai(monkeypatch, responder)
    enhance_plan_with_ai(
        plans,
        _make_config(tmp_path),
        root_dir=lib,
        allowed_dirs=allowed,
        ai_scope="smart",
        source_root=src,
    )
    assert set(sent) == {"晴天吉他谱.png", "客厅瓷砖装修报价.pdf", "张宇1000题.pdf"}


def test_library_stage1_invalid_json_gracefully_falls_back_to_stage2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    lib = tmp_path / "lib"
    allowed = ["考研数学", "装修清单", "吉他谱", "摄影原片"]
    plans = [_make_lib_plan(src, lib, "晴天吉他谱.pdf", category="文档", requires_new_dir=True)]

    def responder(call_no: int, _kw: dict[str, object]):
        if call_no == 1:
            return _fake_response("{invalid json", finish_reason="length", tokens=40)
        return _fake_response(
            json.dumps(
                {
                    "decisions": [
                        {
                            "id": 0,
                            "analysis": "吉他谱直接命中同名自建目录",
                            "target_dir": "吉他谱",
                            "confidence": 0.95,
                            "reason": "匹配吉他谱",
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            tokens=80,
        )

    recorded = _install_fake_openai(monkeypatch, responder)
    res = enhance_plan_with_ai(
        plans,
        _make_config(tmp_path),
        root_dir=lib,
        allowed_dirs=allowed,
        ai_scope="smart",
    )
    assert res.used_ai is True
    assert recorded["calls"] == 2
    assert res.dir_profiles_count == 0
    assert plans[0].category == "吉他谱"
    assert plans[0].source == "ai"


def test_mock_semantic_matches_custom_user_dirs_with_confidence_gating(tmp_path: Path) -> None:
    src = tmp_path / "src"
    lib = tmp_path / "lib"
    allowed = ["文档", "吉他谱", "装修方案"]
    plans = [
        _make_lib_plan(src, lib, "晴天吉他谱.pdf", category="文档", requires_new_dir=True),
        _make_lib_plan(src, lib, "客厅装修预算.pdf", category="文档", requires_new_dir=True),
        _make_lib_plan(src, lib, "未知火星文档.xyz", category="其他", requires_new_dir=True),
    ]

    res = enhance_plan_with_ai(
        plans,
        _make_config(tmp_path, mock_mode=True),
        root_dir=lib,
        allowed_dirs=allowed,
        ai_scope="smart",
        confidence_threshold=0.65,
    )
    assert res.used_mock_semantic is True
    assert plans[0].category == "吉他谱"
    assert plans[0].source == "mock_ai"
    assert plans[0].confidence == 0.90
    assert plans[0].selected is True

    # 命中自建目录关键词「装修」但未完整命中「装修方案」 -> 0.78
    assert plans[1].category == "装修方案"
    assert plans[1].source == "mock_ai"
    assert plans[1].confidence == 0.78
    assert plans[1].selected is True

    # 纯通用停用词「文档」不得误匹配未知火星文档
    assert plans[2].requires_new_dir is True
    assert plans[2].selected is False

    # 将阈值抬高至 0.92（拒绝下限 0.67）：0.90 变成中把握待复核，0.78 也低于 0.92 待复核
    plans_high = [
        _make_lib_plan(src, lib, "晴天吉他谱.pdf", category="文档", requires_new_dir=True),
    ]
    enhance_plan_with_ai(
        plans_high,
        _make_config(tmp_path, mock_mode=True),
        root_dir=lib,
        allowed_dirs=allowed,
        ai_scope="smart",
        confidence_threshold=0.92,
    )
    assert plans_high[0].category == "吉他谱"
    assert plans_high[0].ai_low_confidence is True
    assert plans_high[0].selected is False
