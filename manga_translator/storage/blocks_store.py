"""V2.1.6：images + blocks SQLite 持久化层。

解决 project.json 全量加载/重写导致的块级查询性能问题：
- 每叶子目录一个 project.db，与 project.json 同目录
- WAL 模式 + BEGIN IMMEDIATE 事务保证并发安全
- 旧 project.json 中的 images 自动迁移到 SQLite

连接管理：每次调用创建新连接（check_same_thread=False），
配合 BEGIN IMMEDIATE 事务 + busy_timeout 保证多线程并发写安全。

S3：继承 SQLiteStore 基类，覆写 get_connection 以支持 per-project 路径。
"""
from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..models.project import ImageRecord

from .sqlite_base import SQLiteStore

logger = logging.getLogger(__name__)


class _BlocksStore(SQLiteStore):
    """blocks/images SQLite 存储（包内私有，对外通过模块级函数接口）。

    与基类的区别：
    - 每个叶子目录有独立的 project.db，get_connection 需要 leaf_folder 参数
    - _schema_initialized 是 set[str]（按 db_key 去重）
    - 有额外的 schema 迁移函数（_migrate_schema_v2_1_9, _migrate_schema_v2_3_7）
    """

    SCHEMA_SQL = """
        CREATE TABLE IF NOT EXISTS images (
            path        TEXT PRIMARY KEY,
            width       INTEGER NOT NULL DEFAULT 0,
            height      INTEGER NOT NULL DEFAULT 0,
            failed      INTEGER NOT NULL DEFAULT 0,
            sort_order  INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS blocks (
            id              TEXT PRIMARY KEY,
            image_path      TEXT NOT NULL,
            bbox_x1         INTEGER NOT NULL,
            bbox_y1         INTEGER NOT NULL,
            bbox_x2         INTEGER NOT NULL,
            bbox_y2         INTEGER NOT NULL,
            text            TEXT NOT NULL DEFAULT '',
            orientation     TEXT NOT NULL DEFAULT 'horizontal',
            translation     TEXT,
            status          TEXT NOT NULL DEFAULT 'extracted',
            error           TEXT,
            chunk_id        INTEGER,
            embed_bbox_x1   REAL,
            embed_bbox_y1   REAL,
            embed_bbox_x2   REAL,
            embed_bbox_y2   REAL,
            font_path       TEXT,
            mask_path       TEXT,
            ocr_fallback    INTEGER NOT NULL DEFAULT 0,
            mask_dirty      INTEGER NOT NULL DEFAULT 0,
            review_flag     TEXT,
            text_type       TEXT,
            FOREIGN KEY (image_path) REFERENCES images(path)
        );
        CREATE TABLE IF NOT EXISTS schema_meta (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_blocks_image_path ON blocks(image_path);
        CREATE INDEX IF NOT EXISTS idx_blocks_status ON blocks(status);
    """

    _schema_initialized: set[str] = set()

    # ---------- 路径管理 ----------

    @classmethod
    def set_db_path(cls, path: Path | str | None) -> None:
        """仅供测试：重定向数据库路径并重置初始化状态。

        传入 None 恢复默认路径。
        注意：不调 super()，避免基类将 _schema_initialized 覆写为 bool。
        """
        cls._db_path_override = Path(path) if path is not None else None
        cls._schema_initialized.clear()

    @classmethod
    def _resolve_db_path(cls, leaf_folder: str | Path) -> Path:
        """返回指定叶子目录的数据库路径（测试可覆盖）。"""
        if cls._db_path_override is not None:
            return cls._db_path_override
        from .paths import project_dir

        return project_dir(leaf_folder) / "project.db"

    # ---------- 连接管理 ----------

    @classmethod
    def get_connection(cls, leaf_folder: str | Path) -> sqlite3.Connection:
        """创建新的 SQLite 连接（非单例，支持并发事务）。

        每个叶子目录有独立的 project.db，连接时需传入 leaf_folder。
        """
        path = cls._resolve_db_path(leaf_folder)
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        cls._init_pragmas(conn)
        cls._ensure_schema(conn, str(path))
        return conn

    @classmethod
    def _init_pragmas(cls, conn: sqlite3.Connection) -> None:
        """blocks_store 额外需要 foreign_keys。"""
        super()._init_pragmas(conn)
        conn.execute("PRAGMA foreign_keys = ON")

    # ---------- Schema 初始化 ----------

    @classmethod
    def _ensure_schema(cls, conn: sqlite3.Connection, db_key: str) -> None:
        """确保表结构已初始化（幂等）+ 旧 JSON 迁移 + 版本迁移（仅一次）。"""
        conn.execute("PRAGMA journal_mode = WAL")
        if cls.SCHEMA_SQL:
            conn.executescript(cls.SCHEMA_SQL)
        conn.commit()
        cls._ensure_migration(conn, db_key)
        cls._migrate_schema_v2_1_9(conn)
        cls._migrate_schema_v2_3_7(conn)

    @classmethod
    def _ensure_migration(cls, conn: sqlite3.Connection, db_key: str) -> None:
        """确保 JSON 迁移已执行（仅一次，按 db_key 去重）。"""
        if db_key in cls._schema_initialized:
            return
        with cls._init_lock:
            if db_key in cls._schema_initialized:
                return
            cls._migrate_from_json_if_exists(conn, db_key)
            cls._schema_initialized.add(db_key)

    # ---------- 版本迁移 ----------

    @classmethod
    def _migrate_schema_v2_1_9(cls, conn: sqlite3.Connection) -> None:
        """V2.1.9：为已有 blocks 表添加 review_flag 列（幂等）。"""
        try:
            conn.execute("ALTER TABLE blocks ADD COLUMN review_flag TEXT")
            conn.commit()
        except sqlite3.OperationalError:
            # 列已存在，忽略
            conn.rollback()

    @classmethod
    def _migrate_schema_v2_3_7(cls, conn: sqlite3.Connection) -> None:
        """V2.3.7：为已有 blocks 表添加 text_type 列（幂等）。

        V2.3.6 双后端路由依赖 text_type 持久化，旧库无此列导致
        嵌字阶段读回的 text_type 恒为 None，所有块被归入 sfx。
        """
        try:
            conn.execute("ALTER TABLE blocks ADD COLUMN text_type TEXT")
            conn.commit()
        except sqlite3.OperationalError:
            # 列已存在，忽略
            conn.rollback()

    @classmethod
    def _migrate_from_json_if_exists(cls, conn: sqlite3.Connection, db_key: str) -> None:
        """V2.1.6：检测 project.json 中的 images，迁移到 SQLite。

        迁移策略：
        - project.json 中 images 为空：跳过（已迁移或新项目）
        - SQLite 已有数据 + JSON images 为空：跳过（已迁移）
        - SQLite 无数据 + JSON images 非空：执行迁移
        - 迁移成功：JSON 中 images 置空，写入 image_count/block_count
        - 迁移失败：JSON 保持原样，记录 schema_meta 标记
        """
        # 1. 检查上次迁移是否已失败
        cursor = conn.execute(
            "SELECT value FROM schema_meta WHERE key = 'json_migration_failed'"
        )
        if cursor.fetchone() is not None:
            logger.debug("上次 JSON 迁移失败，跳过（请手动处理 project.json）")
            return

        # 2. 检查 SQLite 是否已有数据
        cursor = conn.execute("SELECT COUNT(*) FROM images")
        if cursor.fetchone()[0] > 0:
            return  # 已有数据，跳过

        # 3. 加载 project.json 检查 images 是否非空
        json_path = Path(db_key).parent / "project.json"
        if not json_path.exists():
            return

        try:
            with json_path.open("r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            logger.warning("迁移时读取 project.json 失败: %s", e)
            return

        raw_images = data.get("images", [])
        if not raw_images:
            return  # images 为空，无需迁移

        # 4. 在事务内迁移
        conn.execute("BEGIN IMMEDIATE")
        try:
            for sort_order, img_data in enumerate(raw_images):
                conn.execute(
                    "INSERT OR REPLACE INTO images (path, width, height, failed, sort_order) VALUES (?, ?, ?, ?, ?)",
                    (
                        img_data["path"],
                        img_data.get("width", 0),
                        img_data.get("height", 0),
                        1 if img_data.get("failed", False) else 0,
                        sort_order,
                    ),
                )
                for block_data in img_data.get("blocks", []):
                    _insert_block(conn, block_data)

            block_count = conn.execute("SELECT COUNT(*) FROM blocks").fetchone()[0]
            conn.execute("COMMIT")

            # 5. 更新 project.json：images 置空，写入缓存字段
            data["images"] = []
            data["image_count"] = len(raw_images)
            data["block_count"] = block_count
            with json_path.open("w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)

            logger.info(
                "project.json images 迁移到 SQLite 完成：%d 张图片，%d 个块",
                len(raw_images),
                block_count,
            )
        except (sqlite3.Error, OSError, KeyError) as e:
            conn.execute("ROLLBACK")
            logger.warning("project.json images 迁移失败: %s", e)
            # 记录迁移失败标记，避免反复重试
            conn.execute(
                "INSERT OR REPLACE INTO schema_meta (key, value) VALUES (?, ?)",
                ("json_migration_failed", str(e)[:200]),
            )
            conn.commit()


# 模块级单例
_store = _BlocksStore


def set_db_path(path: Path | str | None) -> None:
    """仅供测试：重定向数据库路径并重置初始化状态。

    传入 None 恢复默认路径。
    """
    _store.set_db_path(path)


def _db_path(leaf_folder: str | Path) -> Path:
    """返回指定叶子目录的数据库路径。"""
    return _store._resolve_db_path(leaf_folder)


def _db_exists(leaf_folder: str | Path) -> bool:
    """检测项目级 project.db 是否存在。"""
    return _db_path(leaf_folder).exists()


def get_connection(leaf_folder: str | Path) -> sqlite3.Connection:
    """创建新的 SQLite 连接（非单例，支持并发事务）。

    每个叶子目录有独立的 project.db，连接时需传入 leaf_folder。
    """
    return _store.get_connection(leaf_folder)


def load_all_images_with_blocks(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """从 SQLite 加载全部 images + blocks，返回与 ImageRecord.from_dict 兼容的 dict 列表。

    返回格式：
    [
        {"path": "page_001.jpg", "width": 1072, "height": 1512, "failed": False, "blocks": [...]},
        ...
    ]
    """
    images_cursor = conn.execute(
        "SELECT path, width, height, failed FROM images ORDER BY sort_order"
    )
    result: list[dict[str, Any]] = []
    for img_row in images_cursor:
        blocks_cursor = conn.execute(
            "SELECT * FROM blocks WHERE image_path = ? ORDER BY id",
            (img_row["path"],),
        )
        blocks = [_row_to_block_dict(row) for row in blocks_cursor]
        result.append(
            {
                "path": img_row["path"],
                "width": img_row["width"],
                "height": img_row["height"],
                "failed": bool(img_row["failed"]),
                "blocks": blocks,
            }
        )
    return result


def _row_to_block_dict(row: sqlite3.Row) -> dict[str, Any]:
    """将 SQLite 行转换为与 TextBlock.from_dict 兼容的 dict。"""
    embed_bbox = None
    if row["embed_bbox_x1"] is not None:
        embed_bbox = [
            row["embed_bbox_x1"],
            row["embed_bbox_y1"],
            row["embed_bbox_x2"],
            row["embed_bbox_y2"],
        ]
    return {
        "id": row["id"],
        "image_path": row["image_path"],
        "bbox": [row["bbox_x1"], row["bbox_y1"], row["bbox_x2"], row["bbox_y2"]],
        "text": row["text"],
        "orientation": row["orientation"],
        "translation": row["translation"],
        "status": row["status"],
        "error": row["error"],
        "chunk_id": row["chunk_id"],
        "embed_bbox": embed_bbox,
        "font_path": row["font_path"],
        "mask_path": row["mask_path"],
        "ocr_fallback": bool(row["ocr_fallback"]),
        "mask_dirty": bool(row["mask_dirty"]),
        "review_flag": row["review_flag"],
        # V2.3.7：text_type 持久化（V2.3.6 路由依赖）
        "text_type": row["text_type"],
    }


def _replace_all_images_and_blocks(
    conn: sqlite3.Connection, images: list[ImageRecord]
) -> None:
    """事务内全量替换 images + blocks（save_project 调用）。"""
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DELETE FROM blocks")
        conn.execute("DELETE FROM images")
        for sort_order, img in enumerate(images):
            conn.execute(
                "INSERT OR REPLACE INTO images (path, width, height, failed, sort_order) VALUES (?, ?, ?, ?, ?)",
                (img.path, img.width, img.height, 1 if img.failed else 0, sort_order),
            )
            for block in img.blocks:
                _insert_block(conn, block.to_dict())
        conn.execute("COMMIT")
    except sqlite3.Error:
        conn.execute("ROLLBACK")
        raise


def _insert_block(conn: sqlite3.Connection, block_data: dict[str, Any]) -> None:
    """插入单个 block（只接受 dict，调用方负责 to_dict() 转换）。"""
    d = block_data
    bbox = d.get("bbox", [0, 0, 0, 0])
    embed_bbox = d.get("embed_bbox")

    conn.execute(
        """INSERT OR REPLACE INTO blocks
           (id, image_path, bbox_x1, bbox_y1, bbox_x2, bbox_y2,
            text, orientation, translation, status, error, chunk_id,
            embed_bbox_x1, embed_bbox_y1, embed_bbox_x2, embed_bbox_y2,
            font_path, mask_path, ocr_fallback, mask_dirty, review_flag,
            text_type)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            d["id"],
            d["image_path"],
            bbox[0],
            bbox[1],
            bbox[2],
            bbox[3],
            d.get("text", ""),
            d.get("orientation", "horizontal"),
            d.get("translation"),
            d.get("status", "extracted"),
            d.get("error"),
            d.get("chunk_id"),
            embed_bbox[0] if embed_bbox else None,
            embed_bbox[1] if embed_bbox else None,
            embed_bbox[2] if embed_bbox else None,
            embed_bbox[3] if embed_bbox else None,
            d.get("font_path"),
            d.get("mask_path"),
            1 if d.get("ocr_fallback", False) else 0,
            1 if d.get("mask_dirty", False) else 0,
            d.get("review_flag"),
            d.get("text_type"),
        ),
    )


def get_block_count(leaf_folder: str | Path) -> int:
    """快速查询块总数（不加载完整数据）。"""
    conn = get_connection(leaf_folder)
    try:
        cursor = conn.execute("SELECT COUNT(*) FROM blocks")
        return cursor.fetchone()[0]
    finally:
        conn.close()


def get_image_count(leaf_folder: str | Path) -> int:
    """快速查询图片总数（不加载完整数据）。"""
    conn = get_connection(leaf_folder)
    try:
        cursor = conn.execute("SELECT COUNT(*) FROM images")
        return cursor.fetchone()[0]
    finally:
        conn.close()