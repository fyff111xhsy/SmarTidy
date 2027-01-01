"""SQLite 历史批次与操作日志持久化模块。

文件作用：
- 自动建表管理 `batches`（批次摘要）和 `operations`（单文件移动明细）。
- 为“历史与撤销”页面及 `executor.undo_batch()` 提供逆序回滚数据源。
- 数据库文件默认存放在 `data/smarttidy.db`（已加入 `.gitignore`，不会上传个人路径到仓库）。
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import closing
from pathlib import Path

from core.models import ExecutionReport


class HistoryDB:
    """轻量 SQLite 历史记录存储（线程安全 + 显式关闭连接）。"""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=5.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS batches (
                    batch_id TEXT PRIMARY KEY,
                    root_dir TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    total_selected INTEGER NOT NULL,
                    success_count INTEGER NOT NULL,
                    skipped_count INTEGER NOT NULL,
                    failed_count INTEGER NOT NULL,
                    is_undone INTEGER DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS operations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    batch_id TEXT NOT NULL,
                    source_path TEXT NOT NULL,
                    target_path TEXT NOT NULL,
                    action TEXT NOT NULL,
                    status TEXT NOT NULL,
                    message TEXT DEFAULT '',
                    FOREIGN KEY (batch_id) REFERENCES batches(batch_id)
                );

                CREATE TABLE IF NOT EXISTS ai_cache (
                    cache_key TEXT PRIMARY KEY,
                    target_dir TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    reason TEXT DEFAULT '',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                """
            )

    def save_report(self, report: ExecutionReport) -> None:
        """持久化一次执行批次及其所有操作记录。"""
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO batches (
                    batch_id, root_dir, total_selected, success_count, skipped_count, failed_count
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    report.batch_id,
                    str(report.root_dir),
                    report.total_selected,
                    report.success_count,
                    report.skipped_count,
                    report.failed_count,
                ),
            )
            conn.executemany(
                """
                INSERT INTO operations (batch_id, source_path, target_path, action, status, message)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        report.batch_id,
                        rec.source_path,
                        rec.target_path,
                        rec.action,
                        rec.status,
                        rec.message,
                    )
                    for rec in report.records
                ],
            )

    def list_batches(self) -> list[dict]:
        """按时间倒序返回历史批次摘要。"""
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM batches ORDER BY created_at DESC, rowid DESC"
            ).fetchall()
            return [dict(row) for row in rows]

    def get_batch(self, batch_id: str) -> dict | None:
        """查询单个批次摘要。"""
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM batches WHERE batch_id = ?",
                (batch_id,),
            ).fetchone()
            return dict(row) if row is not None else None

    def get_batch_operations(self, batch_id: str) -> list[dict]:
        """查询某批次的所有操作记录（逆序供 Undo 回滚）。"""
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM operations WHERE batch_id = ? ORDER BY id DESC",
                (batch_id,),
            ).fetchall()
            return [dict(row) for row in rows]

    def mark_operation_status(self, op_id: int, status: str, message: str = "") -> None:
        """更新单条操作记录的状态（如 undone / undo_conflict），保证部分撤销幂等性。"""
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                "UPDATE operations SET status = ?, message = ? WHERE id = ?",
                (status, message, op_id),
            )

    def mark_batch_undone(self, batch_id: str) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute("UPDATE batches SET is_undone = 1 WHERE batch_id = ?", (batch_id,))

    def delete_batch(self, batch_id: str) -> bool:
        """级联删除单个批次的数据库历史记录（绝不触碰磁盘上已归档的用户文件）。"""
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute("DELETE FROM operations WHERE batch_id = ?", (batch_id,))
            cursor = conn.execute("DELETE FROM batches WHERE batch_id = ?", (batch_id,))
            return cursor.rowcount > 0

    def delete_undone_batches(self) -> list[str]:
        """批量删除所有已撤销的历史记录，返回被删除的 batch_id 列表。"""
        with self._lock, closing(self._connect()) as conn, conn:
            rows = conn.execute("SELECT batch_id FROM batches WHERE is_undone = 1").fetchall()
            batch_ids = [str(row["batch_id"]) for row in rows]
            if not batch_ids:
                return []
            placeholders = ",".join("?" for _ in batch_ids)
            conn.execute(f"DELETE FROM operations WHERE batch_id IN ({placeholders})", batch_ids)
            conn.execute(f"DELETE FROM batches WHERE batch_id IN ({placeholders})", batch_ids)
            return batch_ids

    # ---------- AI 分类结果缓存（线程安全） ----------
    def get_ai_cache(self, cache_key: str) -> dict[str, object] | None:
        """查询单条 AI 分类缓存；未命中返回 None。"""
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT cache_key, target_dir, confidence, reason, created_at FROM ai_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
            return dict(row) if row is not None else None

    def get_ai_cache_many(self, cache_keys: list[str]) -> dict[str, dict[str, object]]:
        """批量查询 AI 分类缓存（自动分块规避 SQLite 变量数量上限）。"""
        if not cache_keys:
            return {}
        unique_keys = list(dict.fromkeys(cache_keys))
        result: dict[str, dict[str, object]] = {}
        chunk_size = 500
        with self._lock, closing(self._connect()) as conn:
            for start in range(0, len(unique_keys), chunk_size):
                chunk = unique_keys[start : start + chunk_size]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT cache_key, target_dir, confidence, reason, created_at "
                    f"FROM ai_cache WHERE cache_key IN ({placeholders})",
                    chunk,
                ).fetchall()
                for row in rows:
                    row_dict = dict(row)
                    result[str(row_dict["cache_key"])] = row_dict
        return result

    def put_ai_cache(
        self,
        cache_key: str,
        target_dir: str,
        confidence: float,
        reason: str,
    ) -> None:
        """写入或覆盖单条 AI 分类缓存。"""
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO ai_cache (cache_key, target_dir, confidence, reason, created_at)
                VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                """,
                (cache_key, target_dir, float(confidence), reason),
            )

    def put_ai_cache_many(self, entries: list[tuple[str, str, float, str]]) -> None:
        """批量写入或覆盖 AI 分类缓存。"""
        if not entries:
            return
        with self._lock, closing(self._connect()) as conn, conn:
            conn.executemany(
                """
                INSERT OR REPLACE INTO ai_cache (cache_key, target_dir, confidence, reason, created_at)
                VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                """,
                [(k, d, float(c), r) for k, d, c, r in entries],
            )

    def count_ai_cache(self) -> int:
        """返回当前缓存条目总数。"""
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute("SELECT COUNT(*) FROM ai_cache").fetchone()
            return int(row[0]) if row is not None else 0

    def clear_ai_cache(self) -> int:
        """清空全部 AI 分类缓存，返回被清除的条数。"""
        with self._lock, closing(self._connect()) as conn, conn:
            cursor = conn.execute("DELETE FROM ai_cache")
            return max(0, int(cursor.rowcount))
