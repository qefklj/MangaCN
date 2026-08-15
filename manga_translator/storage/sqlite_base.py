"""SQLite store 公共基类：连接管理 + schema 初始化 + 迁移样板。

S3：各 store 子类只需：
- 声明 DDL 语句（SCHEMA_SQL）
- 按需覆写 _ensure_migration / _migrate_from_json_if_exists
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from pathlib import Path
from typing import ClassVar

logger = logging.getLogger(__name__)


class SQLiteStore:
    """SQLite store 公共基类。

    子类必须覆写：
    - SCHEMA_SQL: 建表 DDL 语句（多条语句可用分号分隔）
    - _default_db_path(): 返回默认数据库路径

    子类可按需覆写：
    - _init_pragmas(conn): 自定义 PRAGMA 设置（默认 synchronous=NORMAL + busy_timeout=5000）
    - _ensure_migration(conn): 迁移逻辑（默认空实现）
    - _migrate_from_json_if_exists(conn): JSON 迁移逻辑（默认空实现）
    """

    SCHEMA_SQL: ClassVar[str] = ""

    _db_path_override: Path | None = None
    _init_lock = threading.Lock()
    _schema_initialized: bool = False

    # ---------- 路径管理 ----------

    @classmethod
    def set_db_path(cls, path: Path | str | None) -> None:
        """仅供测试：重定向数据库路径并重置初始化状态。

        传入 None 恢复默认路径。
        """
        cls._db_path_override = Path(path) if path is not None else None
        cls._schema_initialized = False

    @classmethod
    def _resolve_db_path(cls) -> Path:
        """返回当前数据库路径（测试可覆盖）。"""
        if cls._db_path_override is not None:
            return cls._db_path_override
        return cls._default_db_path()

    @classmethod
    def _default_db_path(cls) -> Path:
        """子类必须覆写：返回默认数据库路径。"""
        raise NotImplementedError

    # ---------- 连接管理 ----------

    @classmethod
    def get_connection(cls) -> sqlite3.Connection:
        """创建新的 SQLite 连接。

        子类若有不同连接参数（如 blocks_store 的 leaf_folder 参数），
        可覆写本方法并在调用 _resolve_db_path 前处理额外参数。
        """
        path = cls._resolve_db_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        cls._init_pragmas(conn)
        cls._ensure_schema(conn)
        return conn

    @classmethod
    def _init_pragmas(cls, conn: sqlite3.Connection) -> None:
        """初始化 PRAGMA 设置。"""
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA busy_timeout = 5000")

    # ---------- Schema 初始化 ----------

    @classmethod
    def _ensure_schema(cls, conn: sqlite3.Connection) -> None:
        """确保表结构已初始化 + 迁移仅执行一次。"""
        conn.execute("PRAGMA journal_mode = WAL")
        if cls.SCHEMA_SQL:
            conn.executescript(cls.SCHEMA_SQL)
        conn.commit()
        cls._ensure_migration(conn)

    @classmethod
    def _ensure_migration(cls, conn: sqlite3.Connection) -> None:
        """子类按需覆写：确保 JSON 迁移已执行（仅一次）。"""
        if cls._schema_initialized:
            return
        with cls._init_lock:
            if cls._schema_initialized:
                return
            cls._migrate_from_json_if_exists(conn)
            cls._schema_initialized = True

    @classmethod
    def _migrate_from_json_if_exists(cls, conn: sqlite3.Connection) -> None:
        """子类按需覆写：从旧 JSON 迁移数据到 SQLite。"""