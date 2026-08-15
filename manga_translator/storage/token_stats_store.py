"""V2.1.5：token_stats SQLite 持久化层。

解决 V2.1.4 阶段串行+项目并发模型下的并发写风险：
- 每个 get_connection() 创建新连接（非单例），支持并发事务
- WAL 模式 + BEGIN IMMEDIATE + busy_timeout 保证写串行化
- 滑动平均的 load → compute → save 在事务内原子执行
- 旧 token_stats.json 自动迁移到 SQLite

连接管理：每次调用 get_connection() 创建新连接（check_same_thread=False），
配合 BEGIN IMMEDIATE 事务 + busy_timeout 保证多线程并发写安全。
表结构初始化仅执行一次，PRAGMA 是连接级设置每次执行。

S3：继承 SQLiteStore 基类，覆写 SCHEMA_SQL 与 JSON 迁移逻辑。
"""
from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path
from typing import Any

from .sqlite_base import SQLiteStore

logger = logging.getLogger(__name__)


class _TokenStatsStore(SQLiteStore):
    """token_stats SQLite 存储（包内私有，对外通过模块级函数接口）。

    与基类的区别：
    - 默认路径为 ~/.manga_translator/token_stats.db
    - 包含旧 token_stats.json 到 SQLite 的迁移逻辑
    """

    SCHEMA_SQL = """
        CREATE TABLE IF NOT EXISTS token_stats (
            model          TEXT PRIMARY KEY,
            cjk_ratio      REAL NOT NULL,
            ascii_ratio    REAL NOT NULL,
            base_overhead  INTEGER NOT NULL,
            sample_count   INTEGER NOT NULL,
            last_updated   TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS schema_meta (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
    """

    @classmethod
    def _default_db_path(cls) -> Path:
        """返回默认数据库路径（运行时计算，测试 monkeypatch Path.home 可生效）。"""
        return Path.home() / ".manga_translator" / "token_stats.db"

    @classmethod
    def _migrate_from_json_if_exists(cls, conn: sqlite3.Connection) -> None:
        """V2.1.5：检测旧 token_stats.json，迁移到 SQLite 后重命名为 .bak。"""
        _migrate_token_stats_json(conn)


# 模块级单例
_store = _TokenStatsStore


def set_db_path(path: Path | str | None) -> None:
    """仅供测试：重定向数据库路径并重置 schema 初始化状态。

    传入 None 恢复默认路径（~/.manga_translator/token_stats.db）。
    """
    _store.set_db_path(path)


def _db_path() -> Path:
    """返回当前数据库路径（测试可覆盖）。"""
    return _store._resolve_db_path()


def get_connection() -> sqlite3.Connection:
    """创建新的 SQLite 连接（非单例，支持并发事务）。

    每个连接独立管理事务，WAL 模式允许多个连接并发读写。
    PRAGMA 是连接级设置，每次创建新连接都要执行。
    表结构初始化（CREATE TABLE IF NOT EXISTS）仅执行一次。
    """
    return _store.get_connection()


def _migrate_token_stats_json(conn: sqlite3.Connection) -> None:
    """V2.1.5：检测旧 token_stats.json，迁移到 SQLite 后重命名为 .bak。

    迁移策略：
    - JSON 文件不存在：跳过
    - JSON 文件损坏：记日志，不迁移，让用户手动处理
    - 上次迁移已失败（schema_meta 有 json_migration_failed 标记）：跳过
    - SQLite 已有数据 + JSON 存在：以 SQLite 为准，不重复迁移
    - 迁移成功：JSON 重命名为 token_stats.json.bak（不立即删除，保留回滚凭证）
    """
    json_path = Path.home() / ".manga_translator" / "token_stats.json"
    if not json_path.exists():
        return

    # 检查上次迁移是否已失败（避免重复尝试损坏的 JSON）
    cursor = conn.execute(
        "SELECT value FROM schema_meta WHERE key = 'json_migration_failed'"
    )
    if cursor.fetchone() is not None:
        logger.debug("上次 JSON 迁移失败，跳过本次迁移（请手动处理 token_stats.json）")
        return

    # 检查 SQLite 是否已有数据（避免重复迁移）
    cursor = conn.execute("SELECT COUNT(*) FROM token_stats")
    if cursor.fetchone()[0] > 0:
        logger.info("SQLite token_stats 已有数据，跳过 JSON 迁移")
        return

    try:
        with json_path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        models = data.get("models", {})
        for model, stats_dict in models.items():
            conn.execute(
                """INSERT OR REPLACE INTO token_stats
                   (model, cjk_ratio, ascii_ratio, base_overhead, sample_count, last_updated)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    model,
                    stats_dict["cjk_ratio"],
                    stats_dict["ascii_ratio"],
                    stats_dict["base_overhead"],
                    stats_dict["sample_count"],
                    stats_dict.get("last_updated", ""),
                ),
            )
        conn.commit()
        # 迁移成功后重命名 JSON（不删除，保留作为回滚凭证）
        backup_path = json_path.with_suffix(".json.bak")
        json_path.rename(backup_path)
        logger.info(
            "token_stats.json 迁移到 SQLite 完成，原文件重命名为 %s",
            backup_path.name,
        )
    except (json.JSONDecodeError, OSError, KeyError) as e:
        logger.warning("token_stats.json 迁移失败，保留原文件: %s", e)
        # 记录迁移失败状态，避免下次启动重复尝试迁移
        conn.execute(
            "INSERT OR REPLACE INTO schema_meta (key, value) VALUES (?, ?)",
            ("json_migration_failed", str(e)[:200]),
        )
        conn.commit()


def select_token_stats(conn: sqlite3.Connection, model: str) -> dict[str, Any] | None:
    """查询单个 model 的统计。返回 dict 或 None。"""
    cursor = conn.execute(
        "SELECT cjk_ratio, ascii_ratio, base_overhead, sample_count, last_updated "
        "FROM token_stats WHERE model = ?",
        (model,),
    )
    row = cursor.fetchone()
    if row is None:
        return None
    return {
        "cjk_ratio": row[0],
        "ascii_ratio": row[1],
        "base_overhead": row[2],
        "sample_count": row[3],
        "last_updated": row[4],
    }


def upsert_token_stats(
    conn: sqlite3.Connection,
    model: str,
    cjk_ratio: float,
    ascii_ratio: float,
    base_overhead: int,
    sample_count: int,
    last_updated: str,
) -> None:
    """插入或更新单个 model 的统计。"""
    conn.execute(
        """INSERT OR REPLACE INTO token_stats
           (model, cjk_ratio, ascii_ratio, base_overhead, sample_count, last_updated)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (model, cjk_ratio, ascii_ratio, base_overhead, sample_count, last_updated),
    )


class SQLiteTokenStatsRepository:
    """core.token_stats.TokenStatsRepository 的 SQLite 实现。

    封装现有模块级函数，管理连接生命周期。
    """

    def select(self, model: str) -> dict[str, Any] | None:
        conn = get_connection()
        try:
            return select_token_stats(conn, model)
        finally:
            conn.close()

    def upsert(
        self,
        model: str,
        cjk_ratio: float,
        ascii_ratio: float,
        base_overhead: int,
        sample_count: int,
        last_updated: str,
    ) -> None:
        import sqlite3

        conn = get_connection()
        conn.execute("BEGIN IMMEDIATE")
        try:
            upsert_token_stats(conn, model, cjk_ratio, ascii_ratio, base_overhead, sample_count, last_updated)
            conn.execute("COMMIT")
        except sqlite3.Error:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()