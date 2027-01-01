"""T3 单元测试：图书馆模式 AI 二级语义路由、样本感知、smart 筛选、低置信度保护与目录指纹缓存。"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.ai_planner import enhance_plan_with_ai
from core.config import AppConfig
from core.db import HistoryDB
from core.library import build_library_ai_catalog, scan_library
from core.models import PlanItem


def _make_config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        mock_mode=False,
        ai_api_key="sk-test-t3-key-123",
        ai_base_url="https://api.deepseek.com",
        ai_model="deepseek-v4-flash",
        ai_timeout_seconds=15.0,
        data_dir=tmp_path,
    )


def _fake_response(content: str, *, tokens: int = 90):
    return SimpleNamespace(
        choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=content))],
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
        size_bytes=100,
        category=category,
        action="move",
        source="rule",
        selected=not requires_new_dir,
        requires_new_dir=requires_new_dir,
        user_approved=not requires_new_dir,
    )


def test_library_two_level_routing_with_catalog_samples_and_custom_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    lib = tmp_path / "lib"
    src.mkdir()
    (lib / "01_文档资料" / "发票").mkdir(parents=True)
    (lib / "01_文档资料" / "发票" / "往期阿里云发票.pdf").write_bytes(b"inv")
    (lib / "百宝箱").mkdir(parents=True)
    (lib / "百宝箱" / "租房合同.docx").write_bytes(b"rent")

    profile = scan_library(lib)
    allowed, catalog = build_library_ai_catalog(profile)

    plans = [
        _make_lib_plan(src, lib, "2026腾讯云账单发票.pdf", category="01_文档资料", requires_new_dir=False),
        _make_lib_plan(src, lib, "新公寓租赁协议.docx", category="文档", requires_new_dir=True),
        _make_lib_plan(src, lib, "火星语言入门.xyz", category="其他", requires_new_dir=True),
    ]

    def responder(_call_no: int, kwargs: dict[str, object]):
        sys_prompt = str(kwargs["messages"][0]["content"])  # type: ignore[index]
        assert "往期阿里云发票.pdf" in sys_prompt
        assert "租房合同.docx" in sys_prompt
        assert "01_文档资料/发票" in sys_prompt
        return _fake_response(
            json.dumps(
                {
                    "decisions": [
                        {"id": 0, "target_dir": "01_文档资料/发票", "confidence": 0.95, "reason": "含发票关键词"},
                        {"id": 1, "target_dir": "百宝箱", "confidence": 0.89, "reason": "与样本合同同类"},
                        {"id": 2, "target_dir": "__UNMATCHED__", "confidence": 0.4, "reason": "无匹配目录"},
                    ]
                },
                ensure_ascii=False,
            )
        )

    _install_fake_openai(monkeypatch, responder)
    res = enhance_plan_with_ai(
        plans,
        _make_config(tmp_path),
        root_dir=lib,
        allowed_dirs=allowed,
        library_catalog=catalog,
        ai_scope="smart",
        source_root=src,
    )

    assert res.used_ai is True
    assert plans[0].category == "01_文档资料/发票"
    assert plans[0].target_path == lib / "01_文档资料" / "发票" / "2026腾讯云账单发票.pdf"
    assert plans[0].source == "ai"
    assert plans[0].confidence == 0.95

    assert plans[1].category == "百宝箱"
    assert plans[1].target_path == lib / "百宝箱" / "新公寓租赁协议.docx"
    assert plans[1].requires_new_dir is False
    assert plans[1].user_approved is True
    assert plans[1].selected is True

    # __UNMATCHED__ 严格保持未批准锁
    assert plans[2].category == "其他"
    assert plans[2].source == "rule"
    assert plans[2].requires_new_dir is True
    assert plans[2].user_approved is False
    assert plans[2].selected is False


def test_library_blocks_hallucinated_subdir_depth3_and_traversal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    lib = tmp_path / "lib"
    src.mkdir()
    lib.mkdir()
    allowed = ["01_文档资料", "01_文档资料/发票"]

    plans = [
        _make_lib_plan(src, lib, "a.pdf", category="文档", requires_new_dir=True),
        _make_lib_plan(src, lib, "b.pdf", category="文档", requires_new_dir=True),
        _make_lib_plan(src, lib, "c.pdf", category="文档", requires_new_dir=True),
        _make_lib_plan(src, lib, "d.pdf", category="文档", requires_new_dir=True),
    ]
    _install_fake_openai(
        monkeypatch,
        lambda _c, _kw: _fake_response(
            json.dumps(
                {
                    "decisions": [
                        {"id": 0, "target_dir": "01_文档资料/幻觉子类", "confidence": 0.99, "reason": "fake sub"},
                        {"id": 1, "target_dir": "01_文档资料/发票/2026", "confidence": 0.99, "reason": "depth 3"},
                        {"id": 2, "target_dir": "../escape", "confidence": 0.99, "reason": "traversal"},
                        {"id": 3, "target_dir": "C:/Windows", "confidence": 0.99, "reason": "abs"},
                    ]
                },
                ensure_ascii=False,
            )
        ),
    )

    res = enhance_plan_with_ai(
        plans,
        _make_config(tmp_path),
        root_dir=lib,
        allowed_dirs=allowed,
        ai_scope="smart",
    )
    assert res.used_ai is True
    for plan in plans:
        assert plan.source == "rule"
        assert plan.category == "文档"
        assert plan.requires_new_dir is True
        assert plan.user_approved is False
        assert plan.selected is False


def test_library_smart_scope_only_sends_unmatched_other_and_drillable_top_level(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    lib = tmp_path / "lib"
    allowed = ["01_文档资料", "01_文档资料/发票", "02_图片"]

    plans = [
        _make_lib_plan(src, lib, "photo.jpg", category="02_图片", requires_new_dir=False),
        _make_lib_plan(src, lib, "old_inv.pdf", category="01_文档资料/发票", requires_new_dir=False),
        _make_lib_plan(src, lib, "new_inv.pdf", category="01_文档资料", requires_new_dir=False),
        _make_lib_plan(src, lib, "unknown.xyz", category="其他", requires_new_dir=False),
        _make_lib_plan(src, lib, "missing_cat.abc", category="待定", requires_new_dir=True),
    ]

    sent_smart: list[str] = []

    def resp_smart(_c: int, kwargs: dict[str, object]):
        payload = json.loads(str(kwargs["messages"][1]["content"]))  # type: ignore[index]
        sent_smart.extend(item["name"] for item in payload["files"])
        return _fake_response(json.dumps({"decisions": []}, ensure_ascii=False))

    _install_fake_openai(monkeypatch, resp_smart)
    enhance_plan_with_ai(plans, _make_config(tmp_path), root_dir=lib, allowed_dirs=allowed, ai_scope="smart")
    assert set(sent_smart) == {"new_inv.pdf", "unknown.xyz", "missing_cat.abc"}

    sent_full: list[str] = []

    def resp_full(_c: int, kwargs: dict[str, object]):
        payload = json.loads(str(kwargs["messages"][1]["content"]))  # type: ignore[index]
        sent_full.extend(item["name"] for item in payload["files"])
        return _fake_response(json.dumps({"decisions": []}, ensure_ascii=False))

    _install_fake_openai(monkeypatch, resp_full)
    enhance_plan_with_ai(plans, _make_config(tmp_path), root_dir=lib, allowed_dirs=allowed, ai_scope="full")
    assert len(sent_full) == 5


def test_library_low_confidence_on_unmatched_stays_unchecked_for_human_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    lib = tmp_path / "lib"
    plans = [
        _make_lib_plan(src, lib, "maybe.docx", category="文档", requires_new_dir=True),
        _make_lib_plan(src, lib, "sure.docx", category="文档", requires_new_dir=True),
    ]
    _install_fake_openai(
        monkeypatch,
        lambda _c, _kw: _fake_response(
            json.dumps(
                {
                    "decisions": [
                        {"id": 0, "target_dir": "百宝箱", "confidence": 0.45, "reason": "不太确定"},
                        {"id": 1, "target_dir": "百宝箱", "confidence": 0.92, "reason": "高度吻合"},
                    ]
                },
                ensure_ascii=False,
            )
        ),
    )

    res = enhance_plan_with_ai(
        plans,
        _make_config(tmp_path),
        root_dir=lib,
        allowed_dirs=["百宝箱"],
        confidence_threshold=0.65,
    )
    assert res.used_ai is True
    assert res.low_confidence_count == 1
    assert plans[0].requires_new_dir is False
    assert plans[0].ai_low_confidence is True
    assert plans[0].selected is False
    assert "低置信度" in plans[0].reason
    assert plans[1].ai_low_confidence is False
    assert plans[1].selected is True


def test_library_sqlite_cache_reuses_matched_and_unmatched_with_zero_api_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = HistoryDB(tmp_path / "lib_cache.db")
    src = tmp_path / "src"
    lib = tmp_path / "lib"
    catalog = [
        {"path": "01_文档资料/发票", "top_exts": [".pdf"], "samples": ["旧发票.pdf"]},
    ]

    def make_plans() -> list[PlanItem]:
        return [
            _make_lib_plan(src, lib, "电费发票.pdf", category="文档", requires_new_dir=True),
            _make_lib_plan(src, lib, "陌生文件.zzz", category="其他", requires_new_dir=True),
        ]

    recorded = _install_fake_openai(
        monkeypatch,
        lambda _c, _kw: _fake_response(
            json.dumps(
                {
                    "decisions": [
                        {"id": 0, "target_dir": "01_文档资料/发票", "confidence": 0.93, "reason": "发票"},
                        {"id": 1, "target_dir": "__UNMATCHED__", "confidence": 0.3, "reason": "不匹配"},
                    ]
                },
                ensure_ascii=False,
            )
        ),
    )

    first = make_plans()
    res1 = enhance_plan_with_ai(
        first,
        _make_config(tmp_path),
        root_dir=lib,
        library_catalog=catalog,
        db=db,
        enable_cache=True,
    )
    assert res1.used_ai is True
    assert recorded["calls"] == 1
    assert res1.cache_hits == 0

    # 第二轮：匹配项与 __UNMATCHED__ 均从缓存复用，0 次 API 调用
    second = make_plans()
    res2 = enhance_plan_with_ai(
        second,
        _make_config(tmp_path),
        root_dir=lib,
        library_catalog=catalog,
        db=db,
        enable_cache=True,
    )
    assert res2.used_ai is True
    assert recorded["calls"] == 1
    assert res2.cache_hits == 2
    assert second[0].category == "01_文档资料/发票"
    assert second[0].source == "ai"
    assert second[1].requires_new_dir is True
    assert second[1].selected is False

    # 目录树指纹变更后自动失效并重新请求
    updated_catalog = catalog + [{"path": "陌生归档", "top_exts": [".zzz"], "samples": ["sample.zzz"]}]
    third = make_plans()
    enhance_plan_with_ai(
        third,
        _make_config(tmp_path),
        root_dir=lib,
        library_catalog=updated_catalog,
        db=db,
        enable_cache=True,
    )
    assert recorded["calls"] == 2


def test_library_accepts_catalog_only_without_explicit_allowed_dirs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    lib = tmp_path / "lib"
    plans = [_make_lib_plan(src, lib, "resume.pdf", category="文档", requires_new_dir=True)]
    catalog = [
        {"path": "求职材料/简历", "top_exts": [".pdf"], "samples": ["2025简历.pdf"]},
    ]
    _install_fake_openai(
        monkeypatch,
        lambda _c, _kw: _fake_response(
            json.dumps(
                {"decisions": [{"id": 0, "target_dir": "求职材料/简历", "confidence": 0.96, "reason": "简历"}]},
                ensure_ascii=False,
            )
        ),
    )

    res = enhance_plan_with_ai(
        plans,
        _make_config(tmp_path),
        root_dir=lib,
        library_catalog=catalog,
    )
    assert res.used_ai is True
    assert plans[0].category == "求职材料/简历"
    assert plans[0].target_path == lib / "求职材料" / "简历" / "resume.pdf"
