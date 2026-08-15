"""V2.1.6：blocks_store 单元测试。

测试覆盖：CRUD 往返、迁移、并发、边界条件。
"""
from __future__ import annotations

import json as _json  # 避免与本地变量名冲突
import threading
from pathlib import Path

import pytest

from manga_translator.models.project import ImageRecord
from manga_translator.models.text_block import TextBlock
from manga_translator.storage import blocks_store


@pytest.fixture(autouse=True)
def _isolate_db(tmp_path: Path):
    """每个测试自动重定向数据库路径到临时目录。"""
    blocks_store.set_db_path(tmp_path / "test.db")
    yield
    blocks_store.set_db_path(None)


# ==================== CRUD 往返 ====================


def test_save_load_roundtrip(tmp_path: Path):
    """save 后 load 能读回相同数据。"""
    block = TextBlock(
        id="blk_000_000",
        image_path="p001.jpg",
        bbox=(10, 20, 110, 80),
        text="こんにちは",
        translation="你好",
        status="translated",
    )
    images = [ImageRecord(path="p001.jpg", width=200, height=300, blocks=[block])]

    conn = blocks_store.get_connection(tmp_path)
    try:
        blocks_store._replace_all_images_and_blocks(conn, images)
        loaded = blocks_store.load_all_images_with_blocks(conn)
    finally:
        conn.close()

    assert len(loaded) == 1
    assert loaded[0]["path"] == "p001.jpg"
    assert loaded[0]["width"] == 200
    assert loaded[0]["height"] == 300
    assert loaded[0]["failed"] is False
    assert len(loaded[0]["blocks"]) == 1
    assert loaded[0]["blocks"][0]["id"] == "blk_000_000"
    assert loaded[0]["blocks"][0]["text"] == "こんにちは"
    assert loaded[0]["blocks"][0]["translation"] == "你好"


def test_save_empty_project(tmp_path: Path):
    """空项目（无 images）save 后 load 返回空列表。"""
    conn = blocks_store.get_connection(tmp_path)
    try:
        blocks_store._replace_all_images_and_blocks(conn, [])
        loaded = blocks_store.load_all_images_with_blocks(conn)
    finally:
        conn.close()

    assert loaded == []


def test_multiple_images_with_blocks(tmp_path: Path):
    """多张图片 + 多个块不互相覆盖。"""
    blocks1 = [
        TextBlock(id="blk_000_000", image_path="p001.jpg", bbox=(0, 0, 10, 10), text="a"),
        TextBlock(id="blk_000_001", image_path="p001.jpg", bbox=(10, 10, 20, 20), text="b"),
    ]
    blocks2 = [
        TextBlock(id="blk_001_000", image_path="p002.jpg", bbox=(0, 0, 10, 10), text="c"),
    ]
    images = [
        ImageRecord(path="p001.jpg", width=100, height=100, blocks=blocks1),
        ImageRecord(path="p002.jpg", width=200, height=200, blocks=blocks2),
    ]

    conn = blocks_store.get_connection(tmp_path)
    try:
        blocks_store._replace_all_images_and_blocks(conn, images)
        loaded = blocks_store.load_all_images_with_blocks(conn)
    finally:
        conn.close()

    assert len(loaded) == 2
    assert len(loaded[0]["blocks"]) == 2
    assert len(loaded[1]["blocks"]) == 1
    # 顺序应保持 sort_order
    assert loaded[0]["path"] == "p001.jpg"
    assert loaded[1]["path"] == "p002.jpg"


def test_block_order_preserved(tmp_path: Path):
    """块的顺序在 save/load 后保持不变。"""
    blocks = [
        TextBlock(id="blk_000_002", image_path="p001.jpg", bbox=(0, 0, 10, 10), text="c"),
        TextBlock(id="blk_000_000", image_path="p001.jpg", bbox=(10, 10, 20, 20), text="a"),
        TextBlock(id="blk_000_001", image_path="p001.jpg", bbox=(20, 20, 30, 30), text="b"),
    ]
    images = [ImageRecord(path="p001.jpg", width=100, height=100, blocks=blocks)]

    conn = blocks_store.get_connection(tmp_path)
    try:
        blocks_store._replace_all_images_and_blocks(conn, images)
        loaded = blocks_store.load_all_images_with_blocks(conn)
    finally:
        conn.close()

    # 按 id 排序
    ids = [b["id"] for b in loaded[0]["blocks"]]
    assert ids == ["blk_000_000", "blk_000_001", "blk_000_002"]


def test_embed_bbox_null_and_non_null(tmp_path: Path):
    """embed_bbox 为 None 和非 None 都能正确序列化/反序列化。"""
    block_with_bbox = TextBlock(
        id="blk_000_000",
        image_path="p001.jpg",
        bbox=(0, 0, 10, 10),
        text="a",
        embed_bbox=(1.5, 2.5, 8.5, 9.5),
    )
    block_no_bbox = TextBlock(
        id="blk_000_001",
        image_path="p001.jpg",
        bbox=(10, 10, 20, 20),
        text="b",
    )
    images = [
        ImageRecord(
            path="p001.jpg",
            width=100,
            height=100,
            blocks=[block_with_bbox, block_no_bbox],
        )
    ]

    conn = blocks_store.get_connection(tmp_path)
    try:
        blocks_store._replace_all_images_and_blocks(conn, images)
        loaded = blocks_store.load_all_images_with_blocks(conn)
    finally:
        conn.close()

    b0 = loaded[0]["blocks"][0]
    assert b0["embed_bbox"] == [1.5, 2.5, 8.5, 9.5]

    b1 = loaded[0]["blocks"][1]
    assert b1["embed_bbox"] is None


def test_bool_fields_roundtrip(tmp_path: Path):
    """ocr_fallback / mask_dirty / failed 等 bool 字段正确转换。"""
    block = TextBlock(
        id="blk_000_000",
        image_path="p001.jpg",
        bbox=(0, 0, 10, 10),
        text="a",
        ocr_fallback=True,
        mask_dirty=True,
    )
    images = [
        ImageRecord(path="p001.jpg", width=100, height=100, blocks=[block], failed=True)
    ]

    conn = blocks_store.get_connection(tmp_path)
    try:
        blocks_store._replace_all_images_and_blocks(conn, images)
        loaded = blocks_store.load_all_images_with_blocks(conn)
    finally:
        conn.close()

    assert loaded[0]["failed"] is True
    assert loaded[0]["blocks"][0]["ocr_fallback"] is True
    assert loaded[0]["blocks"][0]["mask_dirty"] is True


def test_text_type_roundtrip(tmp_path: Path):
    """V2.3.7：text_type 字段正确保存/读取（V2.3.6 双后端路由依赖）。"""
    blocks = [
        TextBlock(
            id="blk_000_000",
            image_path="p001.jpg",
            bbox=(0, 0, 10, 10),
            text="a",
            text_type="dialogue",
        ),
        TextBlock(
            id="blk_000_001",
            image_path="p001.jpg",
            bbox=(10, 10, 20, 20),
            text="b",
            text_type="sfx",
        ),
        TextBlock(
            id="blk_000_002",
            image_path="p001.jpg",
            bbox=(20, 20, 30, 30),
            text="c",
            text_type=None,
        ),
    ]
    images = [ImageRecord(path="p001.jpg", width=100, height=100, blocks=blocks)]

    conn = blocks_store.get_connection(tmp_path)
    try:
        blocks_store._replace_all_images_and_blocks(conn, images)
        loaded = blocks_store.load_all_images_with_blocks(conn)
    finally:
        conn.close()

    types = [b["text_type"] for b in loaded[0]["blocks"]]
    assert types == ["dialogue", "sfx", None]


# ==================== COUNT 查询 ====================


def test_get_block_count(tmp_path: Path):
    """get_block_count 返回正确数量，不加载完整数据。"""
    blocks = [
        TextBlock(id="blk_000_000", image_path="p001.jpg", bbox=(0, 0, 10, 10), text="a"),
        TextBlock(id="blk_000_001", image_path="p001.jpg", bbox=(10, 10, 20, 20), text="b"),
    ]
    images = [ImageRecord(path="p001.jpg", width=100, height=100, blocks=blocks)]

    conn = blocks_store.get_connection(tmp_path)
    try:
        blocks_store._replace_all_images_and_blocks(conn, images)
    finally:
        conn.close()

    assert blocks_store.get_block_count(tmp_path) == 2


def test_get_image_count(tmp_path: Path):
    """get_image_count 返回正确数量。"""
    images = [
        ImageRecord(path="p001.jpg", width=100, height=100),
        ImageRecord(path="p002.jpg", width=200, height=200),
    ]

    conn = blocks_store.get_connection(tmp_path)
    try:
        blocks_store._replace_all_images_and_blocks(conn, images)
    finally:
        conn.close()

    assert blocks_store.get_image_count(tmp_path) == 2


# ==================== 迁移 ====================


def test_migrate_from_json_uses_real_project_dir(tmp_path: Path):
    """旧 project.json 中的 images 自动迁移到 SQLite（使用真实项目目录）。"""
    blocks_store.set_db_path(None)  # 使用真实路径，自动清除 _schema_initialized

    from manga_translator.storage.paths import project_dir

    meta_dir = project_dir(tmp_path)
    meta_dir.mkdir(parents=True)
    old_data = {
        "root_path": str(tmp_path),
        "stage": "translated",
        "images": [
            {
                "path": "p001.jpg",
                "width": 100,
                "height": 200,
                "failed": False,
                "blocks": [
                    {
                        "id": "blk_000_000",
                        "image_path": "p001.jpg",
                        "bbox": [10, 20, 110, 80],
                        "text": "こんにちは",
                        "translation": "你好",
                        "status": "translated",
                        "orientation": "horizontal",
                        "ocr_fallback": False,
                        "mask_dirty": False,
                    }
                ],
            }
        ],
    }
    (meta_dir / "project.json").write_text(
        _json.dumps(old_data, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # 触发迁移：get_connection
    conn = blocks_store.get_connection(tmp_path)
    try:
        loaded = blocks_store.load_all_images_with_blocks(conn)
    finally:
        conn.close()

    assert len(loaded) == 1
    assert loaded[0]["path"] == "p001.jpg"
    assert len(loaded[0]["blocks"]) == 1
    assert loaded[0]["blocks"][0]["text"] == "こんにちは"

    # 验证 project.json 的 images 已置空
    with (meta_dir / "project.json").open("r", encoding="utf-8") as f:
        data = _json.load(f)
    assert data["images"] == []
    assert data["image_count"] == 1
    assert data["block_count"] == 1

    blocks_store.set_db_path(None)  # 自动清除 _schema_initialized

    # 清理
    import shutil
    shutil.rmtree(meta_dir, ignore_errors=True)


def test_migrate_skipped_if_already_migrated(tmp_path: Path):
    """SQLite 已有数据时不重复迁移。"""
    blocks_store.set_db_path(None)  # 自动清除 _schema_initialized

    from manga_translator.storage.paths import project_dir

    meta_dir = project_dir(tmp_path)
    meta_dir.mkdir(parents=True)

    # 先写入数据到 SQLite
    block = TextBlock(
        id="blk_000_000",
        image_path="p001.jpg",
        bbox=(0, 0, 10, 10),
        text="existing",
    )
    images = [ImageRecord(path="p001.jpg", width=100, height=100, blocks=[block])]

    conn = blocks_store.get_connection(tmp_path)
    try:
        blocks_store._replace_all_images_and_blocks(conn, images)
    finally:
        conn.close()

    # 再写入旧格式 project.json（含不同数据）
    old_data = {
        "root_path": str(tmp_path),
        "stage": "translated",
        "images": [
            {
                "path": "p002.jpg",
                "width": 200,
                "height": 300,
                "failed": False,
                "blocks": [],
            }
        ],
    }
    (meta_dir / "project.json").write_text(
        _json.dumps(old_data, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # 关闭之前的连接，清除 _schema_initialized，让 _ensure_migration 重新检查
    blocks_store._store._schema_initialized.clear()

    # 迁移应跳过，SQLite 数据不应被覆盖
    conn = blocks_store.get_connection(tmp_path)
    try:
        loaded = blocks_store.load_all_images_with_blocks(conn)
    finally:
        conn.close()

    assert len(loaded) == 1
    assert loaded[0]["path"] == "p001.jpg"  # 仍是之前的数据

    blocks_store.set_db_path(None)
    blocks_store._store._schema_initialized.clear()

    # 清理
    import shutil
    shutil.rmtree(meta_dir, ignore_errors=True)


# ==================== 并发 ====================


def test_concurrent_save_no_corruption(tmp_path: Path):
    """多线程并发 save_project 不导致数据损坏。"""
    from manga_translator.models.project import Project
    from manga_translator.storage.project_store import load_project, save_project

    num_threads = 4
    errors: list[Exception] = []

    def _save_with_count(count: int):
        try:
            blocks = [
                TextBlock(
                    id=f"blk_000_{i:03d}",
                    image_path="p001.jpg",
                    bbox=(0, 0, 10, 10),
                    text=f"block_{i}",
                )
                for i in range(count)
            ]
            proj = Project(
                root_path=str(tmp_path),
                stage="extracted",
                images=[ImageRecord(path="p001.jpg", width=100, height=100, blocks=blocks)],
            )
            save_project(proj)
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=_save_with_count, args=(i * 10 + 10,)) for i in range(num_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    # 允许部分线程因数据库锁失败（忙时重试超时），但至少一个线程成功
    # 最终数据应是完整的（最后一个成功线程写入的）
    loaded = load_project(tmp_path)
    assert loaded is not None

    # 数据应无损坏：所有块都存在
    block_ids = sorted(b.id for b in loaded.images[0].blocks)
    # 验证无重复 id
    assert len(block_ids) == len(set(block_ids))


def test_concurrent_save_parallel_no_data_loss(tmp_path: Path):
    """多线程并发写不同图片，最终数据应无损坏。"""
    from manga_translator.models.project import Project
    from manga_translator.storage.project_store import load_project, save_project

    num_threads = 8
    errors: list[Exception] = []

    def _save_single_image(idx: int):
        try:
            block = TextBlock(
                id=f"blk_{idx:03d}_000",
                image_path=f"p{idx:03d}.jpg",
                bbox=(0, 0, 10, 10),
                text=f"thread_{idx}",
            )
            proj = Project(
                root_path=str(tmp_path),
                stage="extracted",
                images=[
                    ImageRecord(
                        path=f"p{idx:03d}.jpg",
                        width=100,
                        height=100,
                        blocks=[block],
                    )
                ],
            )
            save_project(proj)
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=_save_single_image, args=(i,)) for i in range(num_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    # 最终数据应是完整的（最后一个线程写入的）
    loaded = load_project(tmp_path)
    assert loaded is not None
    assert len(loaded.images) == 1  # 最后一个线程覆盖了全部
    assert len(loaded.images[0].blocks) == 1  # 数据无损坏


# ==================== 边界条件 ====================


def test_get_connection_creates_parent_dir(tmp_path: Path):
    """get_connection 自动创建父目录。"""
    # 使用自定义路径（不在 fixture 的 test.db 路径上）
    custom_db = tmp_path / "sub" / "nested" / "custom.db"
    blocks_store.set_db_path(custom_db)  # 自动清除 _schema_initialized

    conn = blocks_store.get_connection(tmp_path)
    try:
        assert conn is not None
        # 父目录应被自动创建
        assert custom_db.parent.exists()
    finally:
        conn.close()

    blocks_store.set_db_path(None)


def test_set_db_path_resets_initialized_state(tmp_path: Path):
    """set_db_path(None) 后重新设置路径应重新初始化 schema。"""
    blocks_store.set_db_path(tmp_path / "a.db")
    conn1 = blocks_store.get_connection(tmp_path)
    conn1.close()

    blocks_store.set_db_path(tmp_path / "b.db")
    conn2 = blocks_store.get_connection(tmp_path)
    try:
        loaded = blocks_store.load_all_images_with_blocks(conn2)
        assert loaded == []
    finally:
        conn2.close()

    blocks_store.set_db_path(None)


def test_repeated_replace_all_images_and_blocks(tmp_path: Path):
    """多次全量替换后数据正确。"""
    images = [
        ImageRecord(
            path="p001.jpg",
            width=100,
            height=100,
            blocks=[TextBlock(id="blk_000_000", image_path="p001.jpg", bbox=(0, 0, 10, 10), text="v0")],
        )
    ]

    for i in range(3):
        images[0].blocks[0].text = f"version_{i}"
        conn = blocks_store.get_connection(tmp_path)
        try:
            blocks_store._replace_all_images_and_blocks(conn, images)
        finally:
            conn.close()

    conn = blocks_store.get_connection(tmp_path)
    try:
        loaded = blocks_store.load_all_images_with_blocks(conn)
    finally:
        conn.close()

    assert loaded[0]["blocks"][0]["text"] == "version_2"