"""T1 单元测试：AI 地基模块（数据模型、图书馆样本采集、SQLite 缓存、AI 设置与 .env 热写入/测连）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.config import AppConfig, save_env_config
from core.config import test_ai_connection as probe_ai_connection
from core.db import HistoryDB
from core.library import build_library_ai_catalog, scan_library
from core.models import LibraryCategoryProfile, PlanItem
from core.settings import UserSettings


class _FakeHTTPStatusError(Exception):
    def __init__(self, status_code: int, message: str = "http error") -> None:
        super().__init__(message)
        self.status_code = status_code


def _install_fake_openai(monkeypatch: pytest.MonkeyPatch, responder) -> dict[str, object]:
    recorded: dict[str, object] = {"init_kwargs": None, "call_kwargs": None}

    class FakeCompletions:
        def create(self, **kwargs):
            recorded["call_kwargs"] = kwargs
            return responder(kwargs)

    class FakeOpenAI:
        def __init__(self, **kwargs) -> None:
            recorded["init_kwargs"] = kwargs
            self.chat = SimpleNamespace(completions=FakeCompletions())

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=FakeOpenAI))
    return recorded


def _make_config(tmp_path: Path, *, api_key: str = "sk-valid-key-123") -> AppConfig:
    return AppConfig(
        mock_mode=False,
        ai_api_key=api_key,
        ai_base_url="https://api.deepseek.com",
        ai_model="deepseek-v4-flash",
        ai_timeout_seconds=12.0,
        data_dir=tmp_path,
    )


def test_models_ai_fields_defaults_and_mock_ai_source(tmp_path: Path) -> None:
    plan = PlanItem(
        source_path=tmp_path / "invoice.pdf",
        target_path=tmp_path / "财务报销" / "invoice.pdf",
        size_bytes=256,
        category="财务报销",
        action="move",
        source="mock_ai",
    )
    assert plan.source == "mock_ai"
    assert plan.confidence is None
    assert plan.ai_low_confidence is False

    cat = LibraryCategoryProfile(name="文档", path=tmp_path / "文档")
    assert cat.sample_files == []


def test_scan_library_samples_and_ai_catalog(tmp_path: Path) -> None:
    lib = tmp_path / "lib"
    docs = lib / "01_文档资料"
    invoices = docs / "发票"
    vault = lib / "百宝箱"
    invoices.mkdir(parents=True)
    vault.mkdir(parents=True)

    # 隐藏文件应被跳过；发票目录 8 个文件应稳定排序后最多取前 6 个样本
    (invoices / ".hidden.pdf").write_bytes(b"h")
    for fname in (
        "z_invoice.pdf",
        "b_invoice.ofd",
        "a_invoice.pdf",
        "c_invoice.pdf",
        "d_invoice.pdf",
        "e_invoice.pdf",
        "f_invoice.pdf",
        "g_invoice.pdf",
    ):
        (invoices / fname).write_bytes(b"x")

    # 一级目录无直接文件，样本应从二级子目录补齐
    (vault / "租房合同.docx").write_bytes(b"v1")
    (vault / "水电账单.xlsx").write_bytes(b"v2")

    profile = scan_library(lib)
    by_name = {c.name: c for c in profile.categories}

    expected_samples = [
        "a_invoice.pdf",
        "b_invoice.ofd",
        "c_invoice.pdf",
        "d_invoice.pdf",
        "e_invoice.pdf",
        "f_invoice.pdf",
    ]
    assert by_name["01_文档资料"].sample_files == expected_samples
    assert by_name["01_文档资料"].subcategories[0].sample_files == expected_samples
    assert by_name["百宝箱"].sample_files == ["水电账单.xlsx", "租房合同.docx"]

    allowed, catalog = build_library_ai_catalog(profile)
    assert allowed == ["01_文档资料", "01_文档资料/发票", "百宝箱"]
    cat_map = {entry["path"]: entry for entry in catalog}
    assert cat_map["01_文档资料"]["has_subdirs"] is True
    assert cat_map["01_文档资料/发票"]["top_exts"] == [".pdf", ".ofd"]
    assert cat_map["01_文档资料/发票"]["samples"] == expected_samples
    assert cat_map["01_文档资料/发票"]["total_files"] == 8
    assert cat_map["百宝箱"]["samples"] == ["水电账单.xlsx", "租房合同.docx"]
    assert "has_subdirs" not in cat_map["百宝箱"]


def test_history_db_ai_cache_crud_and_clear(tmp_path: Path) -> None:
    db = HistoryDB(tmp_path / "cache_test.db")
    assert db.count_ai_cache() == 0
    assert db.get_ai_cache("missing") is None
    assert db.get_ai_cache_many([]) == {}

    db.put_ai_cache("k1", "课程学习/软件工程", 0.92, "课程名匹配")
    hit = db.get_ai_cache("k1")
    assert hit is not None
    assert hit["target_dir"] == "课程学习/软件工程"
    assert abs(float(hit["confidence"]) - 0.92) < 1e-6  # type: ignore[arg-type]
    assert hit["reason"] == "课程名匹配"

    # 覆盖更新 + 批量写入
    db.put_ai_cache_many([
        ("k1", "学习资料", 0.85, "已更新"),
        ("k2", "财务报销/发票", 0.97, "含发票关键词"),
        ("k3", "百宝箱", 0.55, "低置信度"),
    ])
    assert db.count_ai_cache() == 3

    batch = db.get_ai_cache_many(["k1", "k2", "missing"])
    assert set(batch.keys()) == {"k1", "k2"}
    assert batch["k1"]["target_dir"] == "学习资料"
    assert batch["k2"]["target_dir"] == "财务报销/发票"

    cleared = db.clear_ai_cache()
    assert cleared == 3
    assert db.count_ai_cache() == 0


def test_user_settings_ai_preferences_clamping_and_legacy_compat(tmp_path: Path) -> None:
    settings_path = tmp_path / "user_settings.json"
    settings = UserSettings(
        ai_scope="full",
        ai_confidence_threshold=0.78,
        ai_custom_instruction="  按课程\n归档  ",
        ai_enable_cache=False,
    )
    settings.save(settings_path)
    loaded = UserSettings.load(settings_path)
    assert loaded.ai_scope == "full"
    assert loaded.ai_confidence_threshold == 0.78
    assert loaded.ai_custom_instruction == "按课程 归档"
    assert loaded.ai_enable_cache is False

    # 钳位与非法输入回退
    assert UserSettings.from_dict({"ai_confidence_threshold": 0.1}).ai_confidence_threshold == 0.3
    assert UserSettings.from_dict({"ai_confidence_threshold": 2.5}).ai_confidence_threshold == 0.95
    assert UserSettings.from_dict({"ai_confidence_threshold": "bad"}).ai_confidence_threshold == 0.65
    assert UserSettings.from_dict({"ai_scope": "unknown"}).ai_scope == "smart"
    sanitized = UserSettings.from_dict({"ai_custom_instruction": "第一行\n第二行" + "a" * 300})
    assert "\n" not in sanitized.ai_custom_instruction
    assert len(sanitized.ai_custom_instruction) == 200

    # 旧版缺少 AI 字段的 JSON 完全向后兼容
    legacy_path = tmp_path / "legacy.json"
    legacy_path.write_text(json.dumps({"appearance_mode": "Dark"}), encoding="utf-8")
    legacy = UserSettings.load(legacy_path)
    assert legacy.appearance_mode == "Dark"
    assert legacy.ai_scope == "smart"
    assert legacy.ai_confidence_threshold == 0.65
    assert legacy.ai_custom_instruction == ""
    assert legacy.ai_enable_cache is True


def test_save_env_config_creates_preserves_comments_and_hot_reloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    cfg = _make_config(tmp_path)
    monkeypatch.setenv("MOCK_MODE", "true")

    # 首次创建
    save_env_config(
        mock_mode=False,
        ai_api_key="sk-new-key\nINJECT=1",
        ai_base_url="https://api.example.com/v1",
        ai_model="demo-model",
        ai_timeout_seconds=20.0,
        env_path=env_file,
        config=cfg,
    )
    assert cfg.mock_mode is False
    assert cfg.ai_api_key == "sk-new-keyINJECT=1"
    assert cfg.ai_base_url == "https://api.example.com/v1"
    assert cfg.ai_model == "demo-model"
    assert cfg.ai_timeout_seconds == 20.0

    # 写入带注释和无关键的既有 .env 后再原地更新
    env_file.write_text(
        "# 顶部注释\nMOCK_MODE=true\nSMARTIDY_DATA_DIR=custom_data\nAI_MODEL=old-model\n",
        encoding="utf-8",
    )
    save_env_config(
        mock_mode=True,
        ai_api_key="sk-updated-key",
        ai_base_url="https://api.deepseek.com",
        ai_model="deepseek-v4-flash",
        ai_timeout_seconds=12.5,
        env_path=env_file,
        config=cfg,
    )
    content = env_file.read_text(encoding="utf-8")
    assert "# 顶部注释" in content
    assert "SMARTIDY_DATA_DIR=custom_data" in content
    assert "MOCK_MODE=true" in content
    assert "AI_MODEL=deepseek-v4-flash" in content
    assert "AI_API_KEY=sk-updated-key" in content
    assert "AI_TIMEOUT_SECONDS=12.5" in content
    assert "old-model" not in content


def test_test_ai_connection_scenarios(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. 缺有效 Key 直接拦截不调用 SDK
    no_key_res = probe_ai_connection(_make_config(tmp_path, api_key="your_api_key_here"))
    assert no_key_res.ok is False
    assert "Key" in no_key_res.message

    # 2. 正常探测返回 ok=True 及耗时
    recorded = _install_fake_openai(
        monkeypatch,
        lambda _kw: SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="pong"))]),
    )
    ok_res = probe_ai_connection(_make_config(tmp_path))
    assert ok_res.ok is True
    assert "连接成功" in ok_res.message
    assert ok_res.latency_ms >= 0
    assert recorded["init_kwargs"]["max_retries"] == 0  # type: ignore[index]
    assert recorded["call_kwargs"]["extra_body"] == {"thinking": {"type": "disabled"}}  # type: ignore[index]

    # 3. HTTP 401
    def raise_401(_kw):
        raise _FakeHTTPStatusError(401, "unauthorized")

    _install_fake_openai(monkeypatch, raise_401)
    res_401 = probe_ai_connection(_make_config(tmp_path))
    assert res_401.ok is False
    assert "401" in res_401.message

    # 4. 超时异常
    def raise_timeout(_kw):
        raise TimeoutError("timed out")

    _install_fake_openai(monkeypatch, raise_timeout)
    res_to = probe_ai_connection(_make_config(tmp_path))
    assert res_to.ok is False
    assert "超时" in res_to.message
