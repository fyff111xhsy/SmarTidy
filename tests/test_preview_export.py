"""预览方案导出（Markdown / CSV）单元测试。"""

from __future__ import annotations

import csv
from pathlib import Path

from core.models import PlanItem
from core.reporter import export_preview_plan_csv, export_preview_plan_markdown


def _sample_plans(src_root: Path, dst_root: Path) -> list[PlanItem]:
    existing_dir = dst_root / "01_文档资料" / "发票"
    existing_dir.mkdir(parents=True, exist_ok=True)
    return [
        PlanItem(
            source_path=src_root / "2026阿里云|发票.pdf",
            target_path=existing_dir / "2026阿里云|发票.pdf",
            size_bytes=2048,
            category="01_文档资料/发票",
            action="move",
            source="ai",
            reason="含发票关键词|高置信度",
            selected=True,
            requires_new_dir=False,
            user_approved=True,
            confidence=0.94,
            ai_low_confidence=False,
        ),
        PlanItem(
            source_path=src_root / "mystery.xyz",
            target_path=dst_root / "其他" / "mystery.xyz",
            size_bytes=512,
            category="其他",
            action="move",
            source="mock_ai",
            reason="[离线模拟] 低置信度测试",
            selected=False,
            requires_new_dir=True,
            user_approved=False,
            confidence=0.45,
            ai_low_confidence=True,
        ),
    ]


def test_export_preview_plan_markdown_contains_summary_groups_and_escaped_details(tmp_path: Path) -> None:
    src = tmp_path / "src"
    dst = tmp_path / "lib"
    src.mkdir()
    plans = _sample_plans(src, dst)
    out_md = tmp_path / "exports" / "preview.md"

    export_preview_plan_markdown(
        plans,
        out_md,
        source_root=src,
        target_root=dst,
        notice="AI 智能补全测试",
    )

    text = out_md.read_text(encoding="utf-8")
    assert "# SmarTidy 预览整理方案" in text
    assert "AI 智能补全测试" in text
    assert "**总条目**：2 项 | **已勾选**：1 项" in text
    assert "**低置信度提醒**：1 项" in text
    assert "01_文档资料/发票" in text
    assert "需请示新建" in text
    assert "已有目录" in text
    assert "94%" in text
    # 管道符必须被转义，避免破坏 Markdown 表格
    assert "2026阿里云\\|发票.pdf" in text
    assert "含发票关键词\\|高置信度" in text
    # 导出是纯只读报告，绝不应创建不存在的规划目标目录
    assert not (dst / "其他").exists()


def test_export_preview_plan_csv_outputs_utf8_sig_with_all_columns(tmp_path: Path) -> None:
    src = tmp_path / "src"
    dst = tmp_path / "lib"
    src.mkdir()
    plans = _sample_plans(src, dst)
    out_csv = tmp_path / "exports" / "preview.csv"

    export_preview_plan_csv(plans, out_csv, source_root=src, target_root=dst)

    raw_bytes = out_csv.read_bytes()
    assert raw_bytes.startswith(b"\xef\xbb\xbf")  # UTF-8-SIG BOM

    with out_csv.open("r", newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.reader(fh))
    assert len(rows) == 3
    assert rows[0][0] == "序号"
    assert "分类依据" in rows[0]
    assert rows[1][4] == "AI 建议"
    assert rows[1][5] == "0.94"
    assert rows[1][6] == "否"
    assert rows[2][4] == "离线模拟"
    assert rows[2][6] == "是"
    assert rows[2][8] == "需请示新建"


def test_export_preview_plan_handles_empty_list(tmp_path: Path) -> None:
    out_md = tmp_path / "empty.md"
    out_csv = tmp_path / "empty.csv"
    export_preview_plan_markdown([], out_md, source_root=tmp_path, target_root=tmp_path)
    export_preview_plan_csv([], out_csv, source_root=tmp_path, target_root=tmp_path)

    assert "当前无待整理项" in out_md.read_text(encoding="utf-8")
    with out_csv.open("r", newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.reader(fh))
    assert len(rows) == 1
