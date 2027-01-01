"""AI 二级整理纠偏与把握度驱动防强行二级机制单元测试（纯 Mock，无真实网络请求）。

覆盖：
1. 纯离线图书馆规则保持原样不变；勾选 AI（`smart`）后自动发现 `.docx` 误入 `文档/PDF文档`、附带 `local_warning` 并纠偏回一级 `文档`；
2. 确定性格式专属二级护栏：即便 AI 高置信度返回 `文档/PDF文档` 或 `__UNMATCHED__`，`.docx` 也被拉回一级 `文档`，`.pdf` 和多格式目录 `文档/Word与PDF` 正常放行；
3. 图书馆把握度阈值回退一级 + SQLite 缓存零 Token 实时重判；
4. 二级目录主流扩展名观测错配（目录名无格式词）触发 `smart` 复核；
5. 原地模式 Stage 1 空泛套娃二级清洗、Stage 2 锁定父目录豁免与把握度回退一级、漂移目录仍被拦截；
6. 离线模拟模式（`MOCK_MODE=true`）同样纠偏格式错配二级目录并尊重把握度阈值；
7. UI 文案转译自然无内部术语。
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
from core.library import build_library_ai_catalog, generate_library_plan, scan_library
from core.models import PlanItem
from core.scanner import scan_directory
from ui.state import humanize_ui_text


def _make_config(tmp_path: Path, *, mock_mode: bool = False) -> AppConfig:
    return AppConfig(
        mock_mode=mock_mode,
        ai_api_key="" if mock_mode else "sk-test-goal-key-123",
        ai_base_url="https://api.deepseek.com",
        ai_model="deepseek-v4-flash",
        ai_timeout_seconds=30.0,
        data_dir=tmp_path,
    )


def _fake_response(content: str, *, tokens: int = 110):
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


def _make_plan(
    src_root: Path,
    rel_src: str,
    *,
    category: str,
    target_root: Path | None = None,
    requires_new_dir: bool = False,
) -> PlanItem:
    src = src_root / rel_src
    out_root = target_root or src_root
    return PlanItem(
        source_path=src,
        target_path=out_root.joinpath(*category.split("/"), src.name),
        size_bytes=512,
        category=category,
        action="move",
        source="rule",
        selected=not requires_new_dir,
        requires_new_dir=requires_new_dir,
        user_approved=not requires_new_dir,
    )


def test_online_smart_mode_rescues_word_misfiled_into_pdf_subdir_without_changing_offline_library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    lib = tmp_path / "lib"
    src.mkdir()
    (lib / "文档" / "PDF文档").mkdir(parents=True)
    # 故意放入一个不含语义关键词的普通 docx，验证离线规则行为与 AI 纠偏
    word_file = src / "meeting_notes.docx"
    word_file.write_bytes(b"docx-content")

    scan_res = scan_directory(src)
    lib_profile = scan_library(lib)
    plans = generate_library_plan(scan_res, lib_profile)

    # 先断言纯离线规则保持原样：确实把 docx 误放进了 文档/PDF文档
    assert len(plans) == 1
    assert plans[0].category == "文档/PDF文档"
    assert plans[0].source == "rule"

    allowed, catalog = build_library_ai_catalog(lib_profile)
    recorded = _install_fake_openai(
        monkeypatch,
        lambda _c, _kw: _fake_response(
            json.dumps(
                {
                    "decisions": [
                        {
                            "id": 0,
                            "analysis": "docx是Word文件，现有PDF文档子目录格式冲突，应回退一级文档",
                            "target_dir": "文档",
                            "confidence": 0.92,
                            "reason": "无Word子目录回退一级文档",
                        }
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
        library_catalog=catalog,
        ai_scope="smart",
        source_root=src,
    )

    assert res.used_ai is True
    assert recorded["calls"] == 1
    payload = json.loads(str(recorded["call_kwargs"][0]["messages"][1]["content"]))  # type: ignore[index]
    entry = payload["files"][0]
    assert entry["name"] == "meeting_notes.docx"
    assert "local_warning" in entry
    assert "不符" in str(entry["local_warning"])

    assert plans[0].category == "文档"
    assert plans[0].target_path == lib / "文档" / "meeting_notes.docx"
    assert plans[0].source == "ai"
    assert plans[0].ai_low_confidence is False


def test_deterministic_format_exclusive_guard_blocks_word_in_pdf_subdir_even_with_high_confidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    lib = tmp_path / "lib"
    allowed = ["文档", "文档/PDF文档", "文档/Word与PDF"]

    plans = [
        _make_plan(src, "contract.docx", category="文档/PDF文档", target_root=lib),
        _make_plan(src, "report.docx", category="文档/PDF文档", target_root=lib),
        _make_plan(src, "paper.pdf", category="文档", target_root=lib),
        _make_plan(src, "handbook.docx", category="文档", target_root=lib),
        _make_plan(src, "guide.pdf", category="文档", target_root=lib),
    ]

    _install_fake_openai(
        monkeypatch,
        lambda _c, _kw: _fake_response(
            json.dumps(
                {
                    "decisions": [
                        # 即使 AI 高置信度强塞 Word 到 PDF文档 -> 硬拦截回退一级
                        {"id": 0, "analysis": "误判", "target_dir": "文档/PDF文档", "confidence": 0.99, "reason": "误塞"},
                        # 即使 AI 返回 __UNMATCHED__，原本地错配的 docx 也被拉回一级 文档
                        {"id": 1, "analysis": "无匹配", "target_dir": "__UNMATCHED__", "confidence": 0.4, "reason": "无合适子目录"},
                        # 真正的 PDF 可以正常进入 PDF文档
                        {"id": 2, "analysis": "PDF文件匹配", "target_dir": "文档/PDF文档", "confidence": 0.95, "reason": "PDF归位"},
                        # 多格式混放目录 Word与PDF 对 docx 和 pdf 均放行
                        {"id": 3, "analysis": "多格式目录", "target_dir": "文档/Word与PDF", "confidence": 0.91, "reason": "匹配混放目录"},
                        {"id": 4, "analysis": "多格式目录", "target_dir": "文档/Word与PDF", "confidence": 0.91, "reason": "匹配混放目录"},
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
        ai_scope="full",
        source_root=src,
    )

    assert res.used_ai is True
    assert plans[0].category == "文档"
    assert plans[0].target_path == lib / "文档" / "contract.docx"
    assert "格式不符" in plans[0].reason

    assert plans[1].category == "文档"
    assert plans[1].target_path == lib / "文档" / "report.docx"
    assert plans[1].ai_low_confidence is True
    assert "不强行二级" in plans[1].reason

    assert plans[2].category == "文档/PDF文档"
    assert plans[3].category == "文档/Word与PDF"
    assert plans[4].category == "文档/Word与PDF"


def test_library_confidence_threshold_demotes_uncertain_subdir_and_cache_re_evaluates_live(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = HistoryDB(tmp_path / "conf_cache.db")
    src = tmp_path / "src"
    lib = tmp_path / "lib"
    catalog = [
        {"path": "文档", "top_exts": [".pdf", ".docx"], "samples": ["note.docx"], "has_subdirs": True},
        {"path": "文档/合同", "top_exts": [".pdf", ".docx"], "samples": ["租房合同.pdf"]},
    ]

    recorded = _install_fake_openai(
        monkeypatch,
        lambda _c, _kw: _fake_response(
            json.dumps(
                {
                    "decisions": [
                        {
                            "id": 0,
                            "analysis": "疑似协议但不完全确定",
                            "target_dir": "文档/合同",
                            "confidence": 0.58,
                            "reason": "疑似合同资料",
                        }
                    ]
                },
                ensure_ascii=False,
            )
        ),
    )

    # 阈值 0.65：0.58 低于阈值 -> 不强行二级，退回一级 文档并标低置信度
    first = [_make_plan(src, "memo_v2.docx", category="文档", target_root=lib)]
    res1 = enhance_plan_with_ai(
        first,
        _make_config(tmp_path),
        root_dir=lib,
        library_catalog=catalog,
        confidence_threshold=0.65,
        db=db,
        enable_cache=True,
        ai_scope="smart",
        source_root=src,
    )
    assert res1.used_ai is True
    assert recorded["calls"] == 1
    assert first[0].category == "文档"
    assert first[0].target_path == lib / "文档" / "memo_v2.docx"
    assert first[0].ai_low_confidence is True
    assert "不强行二级" in first[0].reason

    # 调低阈值至 0.50：直接命中缓存，0 次 API 调用即自动升级回二级 文档/合同
    second = [_make_plan(src, "memo_v2.docx", category="文档", target_root=lib)]
    res2 = enhance_plan_with_ai(
        second,
        _make_config(tmp_path),
        root_dir=lib,
        library_catalog=catalog,
        confidence_threshold=0.50,
        db=db,
        enable_cache=True,
        ai_scope="smart",
        source_root=src,
    )
    assert res2.used_ai is True
    assert recorded["calls"] == 1
    assert res2.cache_hits == 1
    assert second[0].category == "文档/合同"
    assert second[0].target_path == lib / "文档" / "合同" / "memo_v2.docx"
    assert second[0].ai_low_confidence is False


def test_library_smart_scope_detects_observed_catalog_ext_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    lib = tmp_path / "lib"
    # 目录名不含格式词，但现有主流扩展名仅为 .pdf
    catalog = [
        {"path": "01_文档资料", "top_exts": [".pdf", ".docx"], "samples": ["a.pdf"], "has_subdirs": True},
        {"path": "01_文档资料/归档A", "top_exts": [".pdf"], "samples": ["archive_1.pdf"]},
    ]
    plans = [
        _make_plan(src, "wrong_ext.docx", category="01_文档资料/归档A", target_root=lib),
        _make_plan(src, "right_ext.pdf", category="01_文档资料/归档A", target_root=lib),
    ]
    sent: list[str] = []

    def responder(_c: int, kwargs: dict[str, object]):
        payload = json.loads(str(kwargs["messages"][1]["content"]))  # type: ignore[index]
        sent.extend(entry["name"] for entry in payload["files"])
        return _fake_response(json.dumps({"decisions": []}, ensure_ascii=False))

    _install_fake_openai(monkeypatch, responder)
    enhance_plan_with_ai(
        plans,
        _make_config(tmp_path),
        root_dir=lib,
        library_catalog=catalog,
        ai_scope="smart",
        source_root=src,
    )
    assert sent == ["wrong_ext.docx"]


def test_inplace_confidence_demotion_locked_parent_fallback_and_stage1_filler_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "workspace"
    plans = [_make_plan(src, f"doc_{i}.docx", category="文档") for i in range(8)]

    def responder(call_no: int, _kw: dict[str, object]):
        if call_no == 1:
            return _fake_response(
                json.dumps(
                    {
                        "taxonomy": [
                            {"path": "课程学习/现代软件设计", "desc": "软工课程"},
                            {"path": "文档/其他", "desc": "应被简化为一级文档"},
                            {"path": "图片/杂项", "desc": "应被简化为一级图片"},
                        ]
                    },
                    ensure_ascii=False,
                ),
                tokens=80,
            )
        return _fake_response(
            json.dumps(
                {
                    "decisions": [
                        # 把握度 0.55 < 0.65 -> 不强行二级，退回一级 课程学习
                        {"id": 0, "analysis": "可能属于软工", "target_dir": "课程学习/现代软件设计", "confidence": 0.55, "reason": "不确定课程"},
                        # AI 主动选择锁定二级目录的一级父目录 课程学习 -> 合法放行
                        {"id": 1, "analysis": "属于课程但非软工", "target_dir": "课程学习", "confidence": 0.88, "reason": "回退一级课程"},
                        # 未锁定的漂移目录 -> 仍被严格拦截
                        {"id": 2, "analysis": "漂移", "target_dir": "随便新建目录", "confidence": 0.99, "reason": "drift"},
                        # Stage 1 清洗后的一级 文档 正常命中
                        {"id": 3, "analysis": "普通文档", "target_dir": "文档", "confidence": 0.90, "reason": "一级文档"},
                    ]
                },
                ensure_ascii=False,
            ),
            tokens=120,
        )

    _install_fake_openai(monkeypatch, responder)
    res = enhance_plan_with_ai(
        plans,
        _make_config(tmp_path),
        root_dir=src,
        ai_scope="full",
        source_root=src,
        confidence_threshold=0.65,
    )

    assert res.used_ai is True
    assert res.taxonomy_dirs == ["课程学习/现代软件设计", "文档", "图片"]

    assert plans[0].category == "课程学习"
    assert plans[0].ai_low_confidence is True
    assert "不强行二级" in plans[0].reason

    assert plans[1].category == "课程学习"
    assert plans[1].ai_low_confidence is False
    assert plans[1].source == "ai"

    assert plans[2].category == "文档"
    assert plans[2].source == "rule"

    assert plans[3].category == "文档"
    assert plans[3].source == "ai"


def test_mock_semantic_mode_corrects_format_mismatch_and_respects_confidence_threshold(
    tmp_path: Path,
) -> None:
    src = tmp_path / "src"
    lib = tmp_path / "lib"

    # 1. 图书馆离线模拟：将误入 文档/PDF文档 的普通 docx 纠偏回一级 文档
    lib_plans = [
        _make_plan(src, "meeting_notes.docx", category="文档/PDF文档", target_root=lib),
    ]
    res_lib = enhance_plan_with_ai(
        lib_plans,
        _make_config(tmp_path, mock_mode=True),
        root_dir=lib,
        allowed_dirs=["文档", "文档/PDF文档"],
        ai_scope="smart",
        source_root=src,
    )
    assert res_lib.used_mock_semantic is True
    assert lib_plans[0].category == "文档"
    assert lib_plans[0].target_path == lib / "文档" / "meeting_notes.docx"
    assert lib_plans[0].source == "mock_ai"
    assert "[离线模拟]" in lib_plans[0].reason

    # 2. 原地离线模拟：当阈值设高为 0.90，置信度 0.88 的二级规则自动回退一级 课程学习
    inplace_plans = [_make_plan(src, "现代软件设计_实验报告.pdf", category="文档")]
    enhance_plan_with_ai(
        inplace_plans,
        _make_config(tmp_path, mock_mode=True),
        root_dir=src,
        ai_scope="full",
        confidence_threshold=0.90,
    )
    assert inplace_plans[0].category == "课程学习"
    assert inplace_plans[0].ai_low_confidence is True
    assert "不强行二级" in inplace_plans[0].reason


def test_humanize_ui_text_renders_step_back_reasons_naturally() -> None:
    msg1 = humanize_ui_text(
        "AI 保守归入一级目录（二级「文档/合同」低置信度 58%，不强行二级）：疑似合同"
    )
    assert "低置信度" not in msg1
    assert "把握度 58%" in msg1

    msg2 = humanize_ui_text(
        "AI 回退一级目录（原二级「文档/PDF文档」与文件格式不符，不强行二级）：无Word子目录"
    )
    assert "图书馆" not in msg2
    assert "与文件格式不符" in msg2
