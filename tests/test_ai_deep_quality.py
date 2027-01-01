"""AI 深度语义整理增强单元测试（纯 Mock，无真实网络请求）。

覆盖：
- 轻量元信息上下文（size 档位、mtime 年月、子目录兄弟文件 peers）；
- JSON 内置推理字段 `analysis` 排在 `target_dir` 之前，及缺失 `reason` 时回退 `analysis`；
- 默认 15 项分批与 Stage 1 最多 18 个锁定目录；
- 扩展后的 `smart` 策略（原地含语义中文音视频/压缩包/数据，图书馆含跨类线索复核）；
- 图书馆 6 样本、8 后缀、`has_subdirs` 画像透传与严格白名单防越界；
- 缓存键 `v3` 与旧 `v2` 缓存隔离。
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.ai_planner import enhance_plan_with_ai
from core.config import AppConfig
from core.db import HistoryDB
from core.models import PlanItem


def _make_config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        mock_mode=False,
        ai_api_key="sk-test-deep-key-123",
        ai_base_url="https://api.deepseek.com",
        ai_model="deepseek-v4-flash",
        ai_timeout_seconds=30.0,
        data_dir=tmp_path,
    )


def _fake_response(content: str, *, tokens: int = 120):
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
    category: str = "文档",
    size_bytes: int = 2048,
    target_root: Path | None = None,
    requires_new_dir: bool = False,
) -> PlanItem:
    src = src_root / rel_src
    out_root = target_root or src_root
    return PlanItem(
        source_path=src,
        target_path=out_root.joinpath(*category.split("/"), src.name),
        size_bytes=size_bytes,
        category=category,
        action="move",
        source="rule",
        selected=not requires_new_dir,
        requires_new_dir=requires_new_dir,
        user_approved=not requires_new_dir,
    )


def test_rich_payload_includes_size_mtime_and_subfolder_peers_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "workspace"
    sub = src / "期末作业"
    sub.mkdir(parents=True)
    for fname in ("data.csv", "a_报告.docx", "b_实验.pdf", "c_脚本.py", "d_截图.png"):
        (sub / fname).write_bytes(b"x" * 2048)
    root_file = src / "root_note.md"
    root_file.write_bytes(b"r" * 512)

    plans = [
        _make_plan(src, "期末作业/data.csv", category="表格", size_bytes=2048),
        _make_plan(src, "期末作业/a_报告.docx", category="文档", size_bytes=2 * 1024 * 1024),
        _make_plan(src, "期末作业/b_实验.pdf", category="文档", size_bytes=1024),
        _make_plan(src, "期末作业/c_脚本.py", category="代码", size_bytes=1024),
        _make_plan(src, "期末作业/d_截图.png", category="图片", size_bytes=1024),
        _make_plan(src, "root_note.md", category="文档", size_bytes=512),
    ]

    recorded = _install_fake_openai(
        monkeypatch,
        lambda _c, _kw: _fake_response(json.dumps({"decisions": []}, ensure_ascii=False)),
    )
    enhance_plan_with_ai(
        plans,
        _make_config(tmp_path),
        root_dir=src,
        ai_scope="full",
        source_root=src,
    )

    payload = json.loads(str(recorded["call_kwargs"][0]["messages"][1]["content"]))  # type: ignore[index]
    by_name = {entry["name"]: entry for entry in payload["files"]}

    data_entry = by_name["data.csv"]
    assert data_entry["size"] == "2KB"
    assert len(data_entry["mtime"]) == 7 and "-" in data_entry["mtime"]
    assert data_entry["peers"] == ["a_报告.docx", "b_实验.pdf", "c_脚本.py"]
    assert "data.csv" not in data_entry["peers"]

    assert by_name["a_报告.docx"]["size"] == "2.0MB"
    root_entry = by_name["root_note.md"]
    assert root_entry["size"] == "512B"
    assert "peers" not in root_entry


def test_in_json_analysis_cot_prompt_ordering_and_reason_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    src.mkdir()
    plans = [_make_plan(src, "q1_invoice.pdf", category="文档")]

    recorded = _install_fake_openai(
        monkeypatch,
        lambda _c, _kw: _fake_response(
            json.dumps(
                {
                    "decisions": [
                        {
                            "id": 0,
                            "analysis": "文件名含invoice关键词，属于季度财务电子票据",
                            "target_dir": "财务与票据/电子发票",
                            "confidence": 0.94,
                        }
                    ]
                },
                ensure_ascii=False,
            )
        ),
    )

    res = enhance_plan_with_ai(plans, _make_config(tmp_path), root_dir=src, ai_scope="full")
    assert res.used_ai is True

    sys_prompt = str(recorded["call_kwargs"][0]["messages"][0]["content"])  # type: ignore[index]
    assert sys_prompt.index('"analysis"') < sys_prompt.index('"target_dir"')
    assert plans[0].category == "财务与票据/电子发票"
    assert "文件名含invoice关键词，属于季度财务电子票据" in plans[0].reason


def test_default_batch_size_15_and_taxonomy_up_to_18_dirs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    plans = [_make_plan(src, f"资料_{i}.pdf", category="文档") for i in range(32)]

    def responder(call_no: int, kwargs: dict[str, object]):
        if call_no == 1:
            taxonomy = [{"path": f"分类_{i}", "desc": f"类别{i}"} for i in range(19)]
            return _fake_response(json.dumps({"taxonomy": taxonomy}, ensure_ascii=False), tokens=100)
        payload = json.loads(str(kwargs["messages"][1]["content"]))  # type: ignore[index]
        return _fake_response(
            json.dumps(
                {
                    "decisions": [
                        {
                            "id": item["id"],
                            "analysis": "按骨架归类",
                            "target_dir": "分类_0",
                            "confidence": 0.9,
                            "reason": "命中分类_0",
                        }
                        for item in payload["files"]
                    ]
                },
                ensure_ascii=False,
            ),
            tokens=120,
        )

    recorded = _install_fake_openai(monkeypatch, responder)
    res = enhance_plan_with_ai(
        plans,
        _make_config(tmp_path),
        root_dir=src,
        ai_scope="full",
        source_root=src,
    )

    assert res.used_ai is True
    assert recorded["calls"] == 4  # 1 次 Stage 1 + 3 批 Stage 2 (15 + 15 + 2)
    assert len(res.taxonomy_dirs) == 18
    assert "分类_17" in res.taxonomy_dirs
    assert "分类_18" not in res.taxonomy_dirs

    batch_sizes = [
        len(json.loads(str(recorded["call_kwargs"][i]["messages"][1]["content"]))["files"])  # type: ignore[index]
        for i in (1, 2, 3)
    ]
    assert batch_sizes == [15, 15, 2]


def test_expanded_smart_scope_covers_semantic_media_archives_and_library_cross_category(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    inplace_plans = [
        _make_plan(src, "setup.exe", category="安装包"),
        _make_plan(src, "font.ttf", category="字体"),
        _make_plan(src, "song.mp3", category="音频"),
        _make_plan(src, "高等数学第3讲.mp4", category="视频"),
        _make_plan(src, "毕设源码_v3.zip", category="压缩包"),
        _make_plan(src, "2025财务数据.csv", category="数据与配置"),
    ]
    sent_inplace: list[str] = []

    def resp_inplace(_c: int, kwargs: dict[str, object]):
        payload = json.loads(str(kwargs["messages"][1]["content"]))  # type: ignore[index]
        sent_inplace.extend(entry["name"] for entry in payload["files"])
        return _fake_response(json.dumps({"decisions": []}, ensure_ascii=False))

    _install_fake_openai(monkeypatch, resp_inplace)
    enhance_plan_with_ai(
        inplace_plans,
        _make_config(tmp_path),
        root_dir=src,
        ai_scope="smart",
        source_root=src,
    )
    assert set(sent_inplace) == {"高等数学第3讲.mp4", "毕设源码_v3.zip", "2025财务数据.csv"}

    # 图书馆模式：含跨类主题线索的一级项也应送入 AI，但普通 photo.jpg 和已在二级目录的 old_inv.pdf 不送检
    lib = tmp_path / "lib"
    allowed = ["01_文档资料", "01_文档资料/发票", "02_图片"]
    lib_plans = [
        _make_plan(src, "微信支付发票截图.png", category="02_图片", target_root=lib),
        _make_plan(src, "photo.jpg", category="02_图片", target_root=lib),
        _make_plan(src, "old_inv.pdf", category="01_文档资料/发票", target_root=lib),
    ]
    sent_lib: list[str] = []

    def resp_lib(_c: int, kwargs: dict[str, object]):
        payload = json.loads(str(kwargs["messages"][1]["content"]))  # type: ignore[index]
        sent_lib.extend(entry["name"] for entry in payload["files"])
        return _fake_response(
            json.dumps(
                {
                    "decisions": [
                        {
                            "id": 0,
                            "analysis": "图片含发票语义，跨类归入现有发票子目录",
                            "target_dir": "01_文档资料/发票",
                            "confidence": 0.95,
                            "reason": "发票截图归入发票目录",
                        }
                    ]
                },
                ensure_ascii=False,
            )
        )

    _install_fake_openai(monkeypatch, resp_lib)
    enhance_plan_with_ai(
        lib_plans,
        _make_config(tmp_path),
        root_dir=lib,
        allowed_dirs=allowed,
        ai_scope="smart",
        source_root=src,
    )
    assert sent_lib == ["微信支付发票截图.png"]
    assert lib_plans[0].category == "01_文档资料/发票"
    assert lib_plans[0].source == "ai"


def test_library_catalog_6_samples_8_exts_has_subdirs_and_strict_whitelist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    lib = tmp_path / "lib"
    catalog = [
        {
            "path": "01_文档资料",
            "top_exts": [f".e{i}" for i in range(10)],
            "samples": [f"s{i}.pdf" for i in range(8)],
            "total_files": 25,
            "has_subdirs": True,
        },
        {
            "path": "01_文档资料/发票",
            "top_exts": [".pdf", ".ofd"],
            "samples": ["f1.pdf", "f2.ofd"],
            "total_files": 2,
        },
    ]
    plans = [
        _make_plan(src, "bad.pdf", category="文档", target_root=lib, requires_new_dir=True),
    ]

    recorded = _install_fake_openai(
        monkeypatch,
        lambda _c, _kw: _fake_response(
            json.dumps(
                {
                    "decisions": [
                        {
                            "id": 0,
                            "analysis": "尝试返回不存在的目录",
                            "target_dir": "01_文档资料/幻觉子目录",
                            "confidence": 0.99,
                            "reason": "should be blocked",
                        }
                    ]
                },
                ensure_ascii=False,
            )
        ),
    )
    enhance_plan_with_ai(
        plans,
        _make_config(tmp_path),
        root_dir=lib,
        library_catalog=catalog,
        ai_scope="smart",
    )

    sys_prompt = str(recorded["call_kwargs"][0]["messages"][0]["content"])  # type: ignore[index]
    assert sys_prompt.index('"analysis"') < sys_prompt.index('"target_dir"')
    assert '"has_subdirs": true' in sys_prompt
    assert ".e7" in sys_prompt and ".e8" not in sys_prompt
    assert "s5.pdf" in sys_prompt and "s6.pdf" not in sys_prompt

    # 白名单严格拦截幻觉路径
    assert plans[0].source == "rule"
    assert plans[0].requires_new_dir is True
    assert plans[0].user_approved is False
    assert plans[0].selected is False


def test_cache_v3_key_does_not_collide_with_legacy_v2_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = HistoryDB(tmp_path / "cache_v3.db")
    src = tmp_path / "src"
    cfg = _make_config(tmp_path)
    plan = _make_plan(src, "notes.pdf", category="文档")

    legacy_raw = f"file|v2|inplace|{cfg.ai_model}|open||notes.pdf|.pdf|"
    legacy_key = hashlib.sha256(legacy_raw.encode("utf-8")).hexdigest()
    db.put_ai_cache(legacy_key, "旧保守分类", 0.9, "旧v2缓存")

    recorded = _install_fake_openai(
        monkeypatch,
        lambda _c, _kw: _fake_response(
            json.dumps(
                {
                    "decisions": [
                        {
                            "id": 0,
                            "analysis": "v3 重新分类",
                            "target_dir": "新精准分类/笔记",
                            "confidence": 0.92,
                            "reason": "v3 命中",
                        }
                    ]
                },
                ensure_ascii=False,
            )
        ),
    )

    res = enhance_plan_with_ai(
        [plan],
        cfg,
        root_dir=src,
        source_root=src,
        db=db,
        enable_cache=True,
        ai_scope="full",
    )
    assert res.used_ai is True
    assert recorded["calls"] == 1
    assert res.cache_hits == 0
    assert plan.category == "新精准分类/笔记"
