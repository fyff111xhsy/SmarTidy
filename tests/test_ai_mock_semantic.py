"""T4 单元测试：离线 Mock 文件名语义模拟、成本估算与全缓存命中惰性初始化 SDK。"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.ai_planner import (
    enhance_plan_with_ai,
    estimate_ai_cost_rmb,
    format_cost_rmb,
)
from core.config import AppConfig
from core.db import HistoryDB
from core.library import build_library_ai_catalog, scan_library
from core.models import PlanItem


def _make_config(tmp_path: Path, *, mock_mode: bool = True, model: str = "deepseek-v4-flash") -> AppConfig:
    return AppConfig(
        mock_mode=mock_mode,
        ai_api_key="" if mock_mode else "sk-test-t4-key-123",
        ai_base_url="https://api.deepseek.com",
        ai_model=model,
        ai_timeout_seconds=15.0,
        data_dir=tmp_path,
    )


def _make_plan(
    src_root: Path,
    rel_src: str,
    *,
    category: str = "文档",
    target_root: Path | None = None,
    requires_new_dir: bool = False,
) -> PlanItem:
    src = src_root / rel_src
    out_root = target_root or src_root
    return PlanItem(
        source_path=src,
        target_path=out_root.joinpath(*category.split("/"), src.name),
        size_bytes=128,
        category=category,
        action="move",
        source="rule",
        selected=not requires_new_dir,
        requires_new_dir=requires_new_dir,
        user_approved=not requires_new_dir,
    )


def test_mock_semantic_inplace_classifies_filenames_and_marks_mock_ai(tmp_path: Path) -> None:
    src = tmp_path / "workspace"
    plans = [
        _make_plan(src, "2026阿里云电子发票.pdf", category="文档"),
        _make_plan(src, "张三_个人简历.docx", category="文档"),
        _make_plan(src, "现代软件设计_实验报告.pdf", category="文档"),
        _make_plan(src, "桌面截图_20261201.png", category="图片"),
        _make_plan(src, "截图工具.exe", category="安装包"),
        _make_plan(src, "random_note.txt", category="文档"),
    ]

    res = enhance_plan_with_ai(plans, _make_config(tmp_path, mock_mode=True), root_dir=src, ai_scope="full")
    assert res.used_ai is False
    assert res.used_mock_semantic is True
    assert res.estimated_tokens == 0
    assert res.estimated_cost_rmb == 0.0
    assert "Mock" in res.notice
    assert res.fallback_reason == "mock_mode"

    assert plans[0].category == "财务报销/电子发票"
    assert plans[0].target_path == src / "财务报销" / "电子发票" / "2026阿里云电子发票.pdf"
    assert plans[0].source == "mock_ai"
    assert "[离线模拟]" in plans[0].reason

    assert plans[1].category == "求职材料/个人简历"
    assert plans[1].source == "mock_ai"

    assert plans[2].category == "课程学习/资料与作业"
    assert plans[2].source == "mock_ai"

    assert plans[3].category == "图片与素材/屏幕截图"
    assert plans[3].source == "mock_ai"

    # 非图片后缀的 "截图工具.exe" 绝不能误判为截图目录
    assert plans[4].category == "安装包"
    assert plans[4].source == "rule"

    # 无语义关键词的文件保持本地规则
    assert plans[5].category == "文档"
    assert plans[5].source == "rule"


def test_mock_semantic_library_routes_to_existing_two_level_and_custom_sample_folder(
    tmp_path: Path,
) -> None:
    src = tmp_path / "src"
    lib = tmp_path / "lib"
    src.mkdir()
    (lib / "01_文档资料" / "发票").mkdir(parents=True)
    (lib / "01_文档资料" / "发票" / "往期电费发票.pdf").write_bytes(b"inv")
    (lib / "百宝箱").mkdir(parents=True)
    (lib / "百宝箱" / "租房合同.docx").write_bytes(b"rent")

    profile = scan_library(lib)
    allowed, catalog = build_library_ai_catalog(profile)

    plans = [
        _make_plan(src, "腾讯云2026发票.pdf", category="01_文档资料", target_root=lib),
        _make_plan(src, "新公寓租赁协议.docx", category="文档", target_root=lib, requires_new_dir=True),
        _make_plan(src, "未知火星文档.xyz", category="其他", target_root=lib, requires_new_dir=True),
    ]

    res = enhance_plan_with_ai(
        plans,
        _make_config(tmp_path, mock_mode=True),
        root_dir=lib,
        allowed_dirs=allowed,
        library_catalog=catalog,
        ai_scope="smart",
        source_root=src,
    )
    assert res.used_ai is False
    assert res.used_mock_semantic is True
    assert "Mock" in res.notice

    # 精准下钻到真实二级目录
    assert plans[0].category == "01_文档资料/发票"
    assert plans[0].target_path == lib / "01_文档资料" / "发票" / "腾讯云2026发票.pdf"
    assert plans[0].source == "mock_ai"
    assert "[离线模拟]" in plans[0].reason

    # 通过百宝箱样本 "租房合同.docx" 命中个性目录
    assert plans[1].category == "百宝箱"
    assert plans[1].requires_new_dir is False
    assert plans[1].user_approved is True
    assert plans[1].selected is True

    # 未命中项保持未批准锁
    assert plans[2].requires_new_dir is True
    assert plans[2].user_approved is False
    assert plans[2].selected is False


def test_mock_semantic_library_never_invents_missing_directory(tmp_path: Path) -> None:
    src = tmp_path / "src"
    lib = tmp_path / "lib"
    plans = [_make_plan(src, "张三简历.pdf", category="文档", target_root=lib, requires_new_dir=True)]

    res = enhance_plan_with_ai(
        plans,
        _make_config(tmp_path, mock_mode=True),
        root_dir=lib,
        allowed_dirs=["摄影作品", "代码仓库"],
    )
    assert res.used_mock_semantic is False
    assert plans[0].requires_new_dir is True
    assert plans[0].user_approved is False
    assert plans[0].selected is False
    assert plans[0].source == "rule"


def test_mock_semantic_respects_parent_dir_context_and_smart_scope(tmp_path: Path) -> None:
    src = tmp_path / "src"
    plans = [
        _make_plan(src, "电子发票/001.pdf", category="文档"),
        _make_plan(src, "font.ttf", category="字体"),
        _make_plan(src, "opencv.py", category="代码"),
    ]
    res = enhance_plan_with_ai(
        plans,
        _make_config(tmp_path, mock_mode=True),
        root_dir=src,
        ai_scope="smart",
        source_root=src,
    )
    assert res.used_mock_semantic is True
    assert plans[0].category == "财务报销/电子发票"
    assert plans[0].source == "mock_ai"
    assert plans[1].source == "rule"
    # "opencv.py" 不得被 "cv" 误判为个人简历
    assert plans[2].source == "rule"


def test_estimate_ai_cost_rmb_and_online_notice_includes_cost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert estimate_ai_cost_rmb(0, "deepseek-v4-flash") == 0.0
    assert format_cost_rmb(0.0) == "¥0"
    assert format_cost_rmb(0.00005) == "<¥0.0001"
    flash_cost = estimate_ai_cost_rmb(10_000, "deepseek-v4-flash")
    pro_cost = estimate_ai_cost_rmb(10_000, "deepseek-v4-pro")
    assert pro_cost > flash_cost > 0
    assert format_cost_rmb(flash_cost).startswith("¥")

    class FakeCompletions:
        def create(self, **_kwargs):
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        finish_reason="stop",
                        message=SimpleNamespace(
                            content=json.dumps(
                                {"decisions": [{"id": 0, "target_dir": "学习笔记", "confidence": 0.9, "reason": "ok"}]},
                                ensure_ascii=False,
                            )
                        ),
                    )
                ],
                usage=SimpleNamespace(total_tokens=2000),
            )

    class FakeOpenAI:
        def __init__(self, **_kwargs) -> None:
            self.chat = SimpleNamespace(completions=FakeCompletions())

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=FakeOpenAI))
    src = tmp_path / "src"
    plan = _make_plan(src, "note.md", category="文档")
    res = enhance_plan_with_ai([plan], _make_config(tmp_path, mock_mode=False), root_dir=src)
    assert res.used_ai is True
    assert res.estimated_cost_rmb == estimate_ai_cost_rmb(2000, "deepseek-v4-flash")
    assert "¥" in res.notice


def test_online_full_cache_hit_skips_openai_client_instantiation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = HistoryDB(tmp_path / "lazy_cache.db")
    src = tmp_path / "src"
    state = {"init_calls": 0, "api_calls": 0}

    class FakeCompletions:
        def create(self, **kwargs):
            state["api_calls"] += 1
            if state["api_calls"] == 1:
                content = json.dumps({"taxonomy": [{"path": "课程讲义", "desc": "课堂资料"}]}, ensure_ascii=False)
            else:
                payload = json.loads(str(kwargs["messages"][1]["content"]))
                content = json.dumps(
                    {
                        "decisions": [
                            {"id": item["id"], "target_dir": "课程讲义", "confidence": 0.93, "reason": "课程"}
                            for item in payload["files"]
                        ]
                    },
                    ensure_ascii=False,
                )
            return SimpleNamespace(
                choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=content))],
                usage=SimpleNamespace(total_tokens=100),
            )

    class FakeOpenAI:
        def __init__(self, **_kwargs) -> None:
            state["init_calls"] += 1
            self.chat = SimpleNamespace(completions=FakeCompletions())

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=FakeOpenAI))

    first = [_make_plan(src, f"讲义_{i}.pdf", category="文档") for i in range(10)]
    res1 = enhance_plan_with_ai(
        first,
        _make_config(tmp_path, mock_mode=False),
        root_dir=src,
        source_root=src,
        db=db,
        enable_cache=True,
    )
    assert res1.used_ai is True
    assert state["init_calls"] == 1
    assert state["api_calls"] == 2

    # 第二轮全缓存命中：连 OpenAI.__init__ 都不应被调用
    state["init_calls"] = 0
    second = [_make_plan(src, f"讲义_{i}.pdf", category="文档") for i in range(10)]
    res2 = enhance_plan_with_ai(
        second,
        _make_config(tmp_path, mock_mode=False),
        root_dir=src,
        source_root=src,
        db=db,
        enable_cache=True,
    )
    assert res2.used_ai is True
    assert state["init_calls"] == 0
    assert state["api_calls"] == 2
    assert res2.cache_hits == 10
