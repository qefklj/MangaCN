"""Mask 持久化：SQLite 元数据 + PNG 文件存储。

V1.19.0 新增：OCR mask 引导。
每个文字块的 mask 持久化为 PNG 文件（相对叶子文件夹根目录），
SQLite 记录 mask 文件路径、原图尺寸、bbox 原始坐标等元数据。

架构说明：
- 使用 SQLite 而非 JSON 存储 mask 元数据，因为 mask 数量可能较多（大项目
  数千块），JSON 全量加载/写入性能差、并发冲突风险高。
- SQLite 数据库文件放在 .manga_translator/ 下，与 project.json 同级。
- mask PNG 文件放在 .manga_translator/masks/ 目录下，按图片名+块 ID 命名。
- 独立于 project_store 的 save_project/load_project，避免增加 project.json
  体积和序列化复杂度。
- 使用 check_same_thread=False 支持跨线程访问（如 Web 工作台异步任务）。
"""
from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from ..exceptions import MangaTranslatorError

logger = logging.getLogger(__name__)

# mask 根目录名（相对 project.json 所在目录）
_MASK_DIRNAME = "masks"
# SQLite 数据库文件名
_DB_FILENAME = "mask_meta.db"


def _project_meta_dir(leaf_folder: Path) -> Path:
    """返回叶子文件夹下的 .manga_translator/ 目录。"""
    p = leaf_folder / ".manga_translator"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _db_path(leaf_folder: Path) -> Path:
    """SQLite 数据库完整路径。"""
    return _project_meta_dir(leaf_folder) / _DB_FILENAME


def _mask_dir(leaf_folder: Path) -> Path:
    """mask PNG 存储目录完整路径。"""
    d = _project_meta_dir(leaf_folder) / _MASK_DIRNAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def _relative_mask_path(rel_image_path: str, block_id: str) -> str:
    """生成 mask PNG 相对路径（相对叶子文件夹根目录）。

    格式: .manga_translator/masks/{image_stem}_{block_id}.png
    其中 image_stem 为图片文件名去掉扩展名。
    """
    stem = Path(rel_image_path).stem
    return f".manga_translator/{_MASK_DIRNAME}/{stem}_{block_id}.png"


def save_mask(
    leaf_folder: Path,
    rel_image_path: str,
    block_id: str,
    mask: np.ndarray,
) -> str:
    """将 mask 保存为 PNG 文件，返回相对路径（相对 leaf_folder）。

    Args:
        leaf_folder: 叶子文件夹根目录
        rel_image_path: 图片相对路径（如 "page_001.jpg"）
        block_id: 文字块 ID（如 "blk_000_000"）
        mask: uint8 单通道 numpy 数组（0/255），与原图同尺寸

    Returns:
        mask PNG 相对路径（相对 leaf_folder）
    """
    rel_path = _relative_mask_path(rel_image_path, block_id)
    abs_path = (leaf_folder / rel_path).resolve()
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(abs_path), mask)
    logger.debug("mask 已保存: %s -> %s (%d bytes)", block_id, rel_path, mask.nbytes)
    return rel_path


def save_mask_to_db(
    leaf_folder: Path,
    rel_image_path: str,
    block_id: str,
    mask_path: str,
    image_width: int,
    image_height: int,
    bbox: tuple[int, int, int, int],
) -> None:
    """将 mask 元数据写入 SQLite 数据库。

    Args:
        leaf_folder: 叶子文件夹根目录
        rel_image_path: 图片相对路径
        block_id: 文字块 ID
        mask_path: mask PNG 相对路径（相对 leaf_folder）
        image_width: 原图宽度
        image_height: 原图高度
        bbox: 文字块 bbox (x1, y1, x2, y2)
    """
    db = _db_path(leaf_folder)
    conn = sqlite3.connect(str(db), check_same_thread=False)
    try:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS mask_meta (
                block_id TEXT PRIMARY KEY,
                image_path TEXT NOT NULL,
                mask_path TEXT NOT NULL,
                image_width INTEGER NOT NULL,
                image_height INTEGER NOT NULL,
                bbox_x1 INTEGER NOT NULL,
                bbox_y1 INTEGER NOT NULL,
                bbox_x2 INTEGER NOT NULL,
                bbox_y2 INTEGER NOT NULL
            )"""
        )
        conn.execute(
            """INSERT OR REPLACE INTO mask_meta
               (block_id, image_path, mask_path, image_width, image_height,
                bbox_x1, bbox_y1, bbox_x2, bbox_y2)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                block_id,
                rel_image_path,
                mask_path,
                image_width,
                image_height,
                bbox[0],
                bbox[1],
                bbox[2],
                bbox[3],
            ),
        )
        conn.commit()
    except sqlite3.Error as e:
        raise MangaTranslatorError(f"写入 mask 元数据失败: {e}") from e
    finally:
        conn.close()


def load_mask(
    leaf_folder: Path,
    mask_path: str,
) -> np.ndarray | None:
    """从 PNG 文件加载 mask。

    Args:
        leaf_folder: 叶子文件夹根目录
        mask_path: mask PNG 相对路径（相对 leaf_folder）

    Returns:
        uint8 单通道 numpy 数组（0/255），文件不存在时返回 None
    """
    full_path = (leaf_folder / mask_path).resolve()
    if not full_path.exists():
        return None
    mask = cv2.imread(str(full_path), cv2.IMREAD_GRAYSCALE)
    if mask is None:
        logger.warning("mask 文件无法读取: %s", full_path)
        return None
    return mask


def delete_mask(leaf_folder: Path, block_id: str) -> bool:
    """从数据库和文件系统删除指定 block 的 mask。

    Args:
        leaf_folder: 叶子文件夹根目录
        block_id: 文字块 ID

    Returns:
        True 若 mask 存在并被删除，False 若不存在
    """
    db = _db_path(leaf_folder)
    conn = sqlite3.connect(str(db), check_same_thread=False)
    try:
        # 查询 mask_path
        row = conn.execute(
            "SELECT mask_path FROM mask_meta WHERE block_id = ?",
            (block_id,),
        ).fetchone()
        if row is None:
            return False

        mask_rel_path = row[0]
        # 删除数据库记录
        conn.execute("DELETE FROM mask_meta WHERE block_id = ?", (block_id,))
        conn.commit()

        # 删除文件
        if mask_rel_path:
            full_path = (leaf_folder / mask_rel_path).resolve()
            try:
                full_path.unlink(missing_ok=True)
            except OSError as e:
                logger.warning("删除 mask 文件失败 %s: %s", full_path, e)

        return True
    except sqlite3.Error as e:
        raise MangaTranslatorError(f"删除 mask 元数据失败: {e}") from e
    finally:
        conn.close()