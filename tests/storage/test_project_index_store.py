"""测试跨项目元信息索引 SQLite 存储层。

V2.1.7 新增：覆盖 upsert / query / delete / rebuild / clear / 并发 / 多 root 等场景。
"""
from __future__ import annotations

import threading
from pathlib import Path

import pytest

from manga_translator.storage.project_index_store import (
    clear_root_index,
    delete_project_index,
    get_connection,
    query_project_index,
    rebuild_index,
    set_index_db_path,
    upsert_project_index,
)


@pytest.fixture(autouse=True)
def _isolate_index_db(tmp_path: Path):
    """每个测试使用独立的临时 index.db。"""
    db_path = tmp_path / "index.db"
    set_index_db_path(db_path)
    yield
    set_index_db_path(None)


def test_upsert_and_query():
    """UPSERT 一行后 query 返回正确数据。"""
    upsert_project_index(
        root_path="/root", leaf_path="ch1", leaf_name="ch1",
        stage="extracted", image_count=10, block_count=85,
        has_errors=False, updated_at="2026-01-01T00:00:00",
    )
    rows = query_project_index("/root")
    assert len(rows) == 1
    assert rows[0]["leaf_path"] == "ch1"
    assert rows[0]["leaf_name"] == "ch1"
    assert rows[0]["stage"] == "extracted"
    assert rows[0]["image_count"] == 10
    assert rows[0]["block_count"] == 85
    assert rows[0]["has_errors"] is False
    assert rows[0]["updated_at"] == "2026-01-01T00:00:00"


def test_upsert_conflict_update():
    """同一 (root_path, leaf_path) 二次 UPSERT 更新而非插入。"""
    upsert_project_index(
        root_path="/root", leaf_path="ch1", leaf_name="ch1",
        stage="extracted", image_count=10, block_count=85,
        has_errors=False, updated_at="2026-01-01T00:00:00",
    )
    upsert_project_index(
        root_path="/root", leaf_path="ch1", leaf_name="ch1",
        stage="translated", image_count=10, block_count=85,
        has_errors=True, updated_at="2026-01-02T00:00:00",
    )
    rows = query_project_index("/root")
    assert len(rows) == 1  # 仍只有一行
    assert rows[0]["stage"] == "translated"
    assert rows[0]["has_errors"] is True
    assert rows[0]["updated_at"] == "2026-01-02T00:00:00"


def test_delete_project_index():
    """DELETE 后 query 不返回该行。"""
    upsert_project_index(
        root_path="/root", leaf_path="ch1", leaf_name="ch1",
        stage="extracted", image_count=10, block_count=85,
        has_errors=False, updated_at="",
    )
    upsert_project_index(
        root_path="/root", leaf_path="ch2", leaf_name="ch2",
        stage="", image_count=0, block_count=0,
        has_errors=False, updated_at="",
    )
    delete_project_index("/root", "ch1")
    rows = query_project_index("/root")
    assert len(rows) == 1
    assert rows[0]["leaf_path"] == "ch2"


def test_query_empty_root():
    """不存在的 root_path 返回空列表。"""
    rows = query_project_index("/nonexistent")
    assert rows == []


def test_query_no_db_returns_empty():
    """index.db 不存在时 query 返回空列表（触发回退）。"""
    set_index_db_path(Path("/nonexistent/path/index.db"))
    rows = query_project_index("/root")
    assert rows == []


def test_rebuild_index(tmp_path: Path):
    """rebuild 后索引行数 = leaves 数。"""
    # 创建叶子并写入 project.json
    leaf1 = tmp_path / "ch1"
    leaf1.mkdir()
    _write_project_json(leaf1, "extracted", 10, 85)
    leaf2 = tmp_path / "ch2"
    leaf2.mkdir()
    _write_project_json(leaf2, "translated", 5, 20)

    count = rebuild_index(str(tmp_path), [leaf1, leaf2])
    assert count == 2

    rows = query_project_index(str(tmp_path))
    assert len(rows) == 2
    paths = {r["leaf_path"] for r in rows}
    assert paths == {"ch1", "ch2"}


def test_rebuild_index_deletes_old(tmp_path: Path):
    """rebuild 前手动插入脏数据，rebuild 后被清除。"""
    # 先插入脏数据
    upsert_project_index(
        root_path=str(tmp_path).replace("\\", "/"),
        leaf_path="ghost", leaf_name="ghost",
        stage="", image_count=0, block_count=0,
        has_errors=False, updated_at="",
    )
    # 创建真实叶子
    leaf = tmp_path / "ch1"
    leaf.mkdir()
    _write_project_json(leaf, "extracted", 10, 85)

    count = rebuild_index(str(tmp_path), [leaf])
    assert count == 1

    rows = query_project_index(str(tmp_path))
    assert len(rows) == 1
    assert rows[0]["leaf_path"] == "ch1"


def test_clear_root_index(tmp_path: Path):
    """clear 后该 root 的所有行被删除，其他 root 不受影响。"""
    root1 = str(tmp_path / "root1").replace("\\", "/")
    root2 = str(tmp_path / "root2").replace("\\", "/")

    upsert_project_index(root1, "ch1", "ch1", "extracted", 10, 85, False, "")
    upsert_project_index(root2, "ch1", "ch1", "translated", 5, 20, False, "")

    clear_root_index(root1)

    rows1 = query_project_index(root1)
    assert rows1 == []  # root1 被清空

    rows2 = query_project_index(root2)
    assert len(rows2) == 1  # root2 不受影响


def test_multiple_roots(tmp_path: Path):
    """多个 root_path 共存于同一索引表。"""
    root1 = str(tmp_path / "root1").replace("\\", "/")
    root2 = str(tmp_path / "root2").replace("\\", "/")

    upsert_project_index(root1, "ch1", "ch1", "extracted", 10, 85, False, "")
    upsert_project_index(root2, "ch2", "ch2", "translated", 5, 20, False, "")

    rows1 = query_project_index(root1)
    assert len(rows1) == 1
    assert rows1[0]["leaf_path"] == "ch1"

    rows2 = query_project_index(root2)
    assert len(rows2) == 1
    assert rows2[0]["leaf_path"] == "ch2"


def test_concurrent_upsert(tmp_path: Path):
    """多线程并发 UPSERT 不丢数据。"""
    n_threads = 5
    n_rows_per_thread = 10

    def _upsert_range(start: int):
        for i in range(start, start + n_rows_per_thread):
            upsert_project_index(
                root_path=str(tmp_path).replace("\\", "/"),
                leaf_path=f"ch{i}", leaf_name=f"ch{i}",
                stage="extracted", image_count=i, block_count=i * 10,
                has_errors=False, updated_at="",
            )

    threads = [
        threading.Thread(target=_upsert_range, args=(t * n_rows_per_thread,))
        for t in range(n_threads)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    rows = query_project_index(str(tmp_path))
    assert len(rows) == n_threads * n_rows_per_thread


def test_get_connection_creates_parent_dir(tmp_path: Path):
    """index.db 父目录不存在时自动创建。"""
    db_path = tmp_path / "subdir" / "index.db"
    set_index_db_path(db_path)
    assert not db_path.parent.exists()  # 父目录尚不存在

    conn = get_connection()
    try:
        assert db_path.parent.exists()
        assert db_path.exists()
    finally:
        conn.close()


# ── 辅助函数 ──


def _write_project_json(
    leaf: Path, stage: str, image_count: int, block_count: int,
) -> None:
    """在叶子下创建 project.json（含缓存字段）。"""
    meta_dir = leaf / ".manga_translator"
    meta_dir.mkdir(parents=True)
    import json
    (meta_dir / "project.json").write_text(
        json.dumps({
            "stage": stage,
            "image_count": image_count,
            "block_count": block_count,
            "errors": [],
            "updated_at": "2026-01-01T00:00:00",
        }),
        encoding="utf-8",
    )