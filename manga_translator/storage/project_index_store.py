"""跨项目元信息索引 SQLite 存储层。

V2.1.7 新增：在 ~/.manga_translator/index.db 维护所有项目的元信息索引，
列表页优先查索引跳过全盘扫描。

设计要点：
    - 数据库路径：~/.manga_translator/index.db
    - WAL 模式 + BEGIN IMMEDIATE + busy_timeout = 5000
    - 每次调用创建新连接（非单例），用完即 close
    - 表结构幂等创建（CREATE TABLE IF NOT EXISTS）
    - 写时更新策略：save_project 成功后同步 UPSERT
    - 冷启动修复：Web 服务启动时全盘扫描重建

依赖方向：project_index_store → paths（调 load_project_summary）
         不依赖 project_store，打破循环依赖。

S3：继承 SQLiteStore 基类，仅声明 SCHEMA_SQL。
"""
from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from typing import Any

from .sqlite_base import SQLiteStore

logger = logging.getLogger(__name__)

class _ProjectIndexStore(SQLiteStore):
    """项目索引 SQLite 存储（包内私有，对外通过模块级函数接口）。"""

    SCHEMA_SQL = """
        CREATE TABLE IF NOT EXISTS project_index (
            root_path   TEXT NOT NULL,
            leaf_path   TEXT NOT NULL,
            leaf_name   TEXT NOT NULL,
            stage       TEXT NOT NULL DEFAULT '',
            image_count INTEGER NOT NULL DEFAULT 0,
            block_count INTEGER NOT NULL DEFAULT 0,
            has_errors  INTEGER NOT NULL DEFAULT 0,
            updated_at  TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (root_path, leaf_path)
        );
        CREATE INDEX IF NOT EXISTS idx_project_index_root ON project_index(root_path);
        CREATE INDEX IF NOT EXISTS idx_project_index_stage ON project_index(stage);
    """

    @classmethod
    def _default_db_path(cls) -> Path:
        # V2.5.0：运行时计算而非模块级常量。Path.home() 在导入时固化会
        # 在测试环境（monkeypatch Path.home / HOME）下把路径锁定到已清理的
        # 临时目录，导致后续测试 "unable to open database file"。
        # 运行时计算与 token_stats_store 保持一致，测试隔离自然生效。
        return Path.home() / ".manga_translator" / "index.db"

    @classmethod
    def _init_pragmas(cls, conn: sqlite3.Connection) -> None:
        """project_index 额外需要 foreign_keys。"""
        super()._init_pragmas(conn)
        conn.execute("PRAGMA foreign_keys = ON")


# 模块级单例
_store = _ProjectIndexStore


def set_index_db_path(path: Path | str | None) -> None:
    """设置索引数据库路径（仅供测试使用）。传入 None 恢复默认。"""
    _store.set_db_path(path)


def _db_path() -> Path:
    """返回当前数据库路径（供 query_project_index 检查文件是否存在）。"""
    return _store._resolve_db_path()


def get_connection() -> sqlite3.Connection:
    """创建到 index.db 的连接。

    WAL 模式 + synchronous=NORMAL + busy_timeout=5000 + foreign_keys=ON。
    每次 _ensure_schema 幂等执行。
    """
    return _store.get_connection()


def upsert_project_index(
    root_path: str,
    leaf_path: str,
    leaf_name: str,
    stage: str,
    image_count: int,
    block_count: int,
    has_errors: bool,
    updated_at: str,
) -> None:
    """UPSERT 单个项目索引行。"""
    root_path_norm = str(Path(root_path)).replace("\\", "/")
    conn = _store.get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """
            INSERT INTO project_index
                (root_path, leaf_path, leaf_name, stage, image_count, block_count, has_errors, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(root_path, leaf_path) DO UPDATE SET
                leaf_name   = excluded.leaf_name,
                stage       = excluded.stage,
                image_count = excluded.image_count,
                block_count = excluded.block_count,
                has_errors  = excluded.has_errors,
                updated_at  = excluded.updated_at
            """,
            (
                root_path_norm,
                leaf_path,
                leaf_name,
                stage,
                image_count,
                block_count,
                1 if has_errors else 0,
                updated_at,
            ),
        )
        conn.execute("COMMIT")
    except sqlite3.Error:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def delete_project_index(root_path: str, leaf_path: str) -> None:
    """删除单个项目索引行。"""
    root_path_norm = str(Path(root_path)).replace("\\", "/")
    conn = _store.get_connection()
    try:
        conn.execute(
            "DELETE FROM project_index WHERE root_path = ? AND leaf_path = ?",
            (root_path_norm, leaf_path),
        )
        conn.commit()
    finally:
        conn.close()


def query_project_index(root_path: str) -> list[dict[str, Any]]:
    """查询指定 root 下所有项目索引行，按 leaf_path 排序。

    返回空列表的条件：index.db 不存在 / 表不存在 / 该 root 无数据。
    调用方据此判断是否回退到磁盘扫描。
    """
    if not _store._resolve_db_path().exists():
        return []
    root_path_norm = str(Path(root_path)).replace("\\", "/")
    conn = _store.get_connection()
    try:
        rows = conn.execute(
            "SELECT leaf_path, leaf_name, stage, image_count, block_count, has_errors, updated_at "
            "FROM project_index WHERE root_path = ? ORDER BY leaf_path",
            (root_path_norm,),
        ).fetchall()
        return [
            {
                "leaf_path": row["leaf_path"],
                "leaf_name": row["leaf_name"],
                "stage": row["stage"],
                "image_count": row["image_count"],
                "block_count": row["block_count"],
                "has_errors": bool(row["has_errors"]),
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]
    finally:
        conn.close()


def rebuild_index(root_path: str, leaves: list[Path]) -> int:
    """全量重建指定 root 的索引。

    1. DELETE FROM project_index WHERE root_path = ?
    2. 对每个 leaf 调 load_project_summary 获取摘要（从 paths.py 导入，不依赖 project_store）
    3. 批量 INSERT
    返回写入行数。
    """
    from .paths import load_project_summary

    root_path_norm = str(Path(root_path)).replace("\\", "/")
    conn = _store.get_connection()
    count = 0
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "DELETE FROM project_index WHERE root_path = ?", (root_path_norm,)
        )
        for leaf in leaves:
            rel = str(leaf.relative_to(root_path)).replace("\\", "/")
            summary = load_project_summary(leaf)
            if summary is None:
                stage = ""
                image_count = 0
                block_count = 0
                has_errors = False
                updated_at = ""
            else:
                stage = summary.stage
                image_count = summary.image_count
                block_count = summary.block_count
                has_errors = summary.has_errors
                updated_at = summary.updated_at

            conn.execute(
                """
                INSERT INTO project_index
                    (root_path, leaf_path, leaf_name, stage, image_count, block_count, has_errors, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    root_path_norm,
                    rel,
                    leaf.name,
                    stage,
                    image_count,
                    block_count,
                    1 if has_errors else 0,
                    updated_at,
                ),
            )
            count += 1
        conn.execute("COMMIT")
    except sqlite3.Error:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    return count


def clear_root_index(root_path: str) -> None:
    """清除指定 root 的所有索引行。"""
    root_path_norm = str(Path(root_path)).replace("\\", "/")
    conn = _store.get_connection()
    try:
        conn.execute(
            "DELETE FROM project_index WHERE root_path = ?", (root_path_norm,)
        )
        conn.commit()
    finally:
        conn.close()
