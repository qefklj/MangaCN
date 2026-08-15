"""V1.19.2：测试 chunk 摘要持久化存储（B5）。"""
from __future__ import annotations

import json
import logging
from pathlib import Path


def test_chunk_summary_record_default():
    """V1.19.2：ChunkSummaryRecord 必填字段为 chunk_index / chunk_label，其余有默认值。"""
    from manga_translator.storage.chunk_summary_store import ChunkSummaryRecord

    record = ChunkSummaryRecord(chunk_index=0, chunk_label="1a")
    assert record.chunk_index == 0
    assert record.chunk_label == "1a"
    assert record.image_paths == []
    assert record.block_ids == []
    assert record.summary == ""
    assert record.generated_at == ""


def test_load_file_not_exist_returns_empty(tmp_path: Path):
    """V1.19.2：chunk_summaries.json 不存在时 load 返回空列表。"""
    from manga_translator.storage.chunk_summary_store import ChunkSummaryStore

    store = ChunkSummaryStore(tmp_path)
    assert store.load() == []


def test_save_load_roundtrip(tmp_path: Path):
    """V1.19.2：save 后 load 能读回相同数据。"""
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )

    store = ChunkSummaryStore(tmp_path)
    records = [
        ChunkSummaryRecord(
            chunk_index=0,
            chunk_label="1a",
            image_paths=["page_001.jpg", "page_002.jpg"],
            block_ids=["blk_000_000", "blk_000_001"],
            summary="摘要内容",
            generated_at="2026-07-27T14:30:00",
        ),
        ChunkSummaryRecord(
            chunk_index=1,
            chunk_label="2a",
            image_paths=["page_003.jpg"],
            block_ids=["blk_001_000"],
            summary="",
            generated_at="2026-07-27T14:31:00",
        ),
    ]
    store.save(records, model="qwen3.5:9b")

    loaded = store.load()
    assert len(loaded) == 2
    assert loaded[0].chunk_index == 0
    assert loaded[0].chunk_label == "1a"
    assert loaded[0].image_paths == ["page_001.jpg", "page_002.jpg"]
    assert loaded[0].block_ids == ["blk_000_000", "blk_000_001"]
    assert loaded[0].summary == "摘要内容"
    assert loaded[0].generated_at == "2026-07-27T14:30:00"
    assert loaded[1].chunk_index == 1
    assert loaded[1].summary == ""


def test_save_overwrites_existing(tmp_path: Path):
    """V1.19.2：save 全量覆盖旧记录，不保留旧数据。"""
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )

    store = ChunkSummaryStore(tmp_path)
    # 第一次保存 3 条
    store.save([
        ChunkSummaryRecord(chunk_index=i, chunk_label=f"{i+1}a")
        for i in range(3)
    ])
    # 第二次保存 1 条
    store.save([ChunkSummaryRecord(chunk_index=0, chunk_label="1a")])

    loaded = store.load()
    assert len(loaded) == 1
    assert loaded[0].chunk_index == 0


def test_save_persists_model(tmp_path: Path):
    """V1.19.2：save 写入的 model 字段可通过 _read_model 读回。"""
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )

    store = ChunkSummaryStore(tmp_path)
    store.save(
        [ChunkSummaryRecord(chunk_index=0, chunk_label="1a")],
        model="qwen3.5:9b",
    )
    assert store._read_model() == "qwen3.5:9b"


def test_save_atomic_no_tmp_residue(tmp_path: Path):
    """V1.19.2：save 后 .manga_translator/ 目录下无残留 .tmp 文件。"""
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )

    store = ChunkSummaryStore(tmp_path)
    store.save([ChunkSummaryRecord(chunk_index=0, chunk_label="1a")])

    meta_dir = tmp_path / ".manga_translator"
    tmp_files = list(meta_dir.glob(".chunk_summaries_*.tmp"))
    assert tmp_files == [], f"残留临时文件: {tmp_files}"


def test_get_summary_before_image_first_image(tmp_path: Path):
    """V1.19.2：目标图在第一个 chunk 时返回空字符串（无前文摘要）。"""
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )

    store = ChunkSummaryStore(tmp_path)
    store.save([
        ChunkSummaryRecord(
            chunk_index=0, chunk_label="1a",
            image_paths=["page_001.jpg"], summary="摘要0",
        ),
        ChunkSummaryRecord(
            chunk_index=1, chunk_label="2a",
            image_paths=["page_002.jpg"], summary="摘要1",
        ),
    ])
    assert store.get_summary_before_image("page_001.jpg") == ""


def test_get_summary_before_image_middle_image(tmp_path: Path):
    """V1.19.2：目标图在第 N 个 chunk 时返回第 N-1 个 chunk 的 summary。"""
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )

    store = ChunkSummaryStore(tmp_path)
    store.save([
        ChunkSummaryRecord(
            chunk_index=0, chunk_label="1a",
            image_paths=["page_001.jpg"], summary="摘要0",
        ),
        ChunkSummaryRecord(
            chunk_index=1, chunk_label="2a",
            image_paths=["page_002.jpg"], summary="摘要1",
        ),
        ChunkSummaryRecord(
            chunk_index=2, chunk_label="3a",
            image_paths=["page_003.jpg"], summary="",
        ),
    ])
    # page_002.jpg 在 chunk 1，应返回 chunk 0 的摘要
    assert store.get_summary_before_image("page_002.jpg") == "摘要0"
    # page_003.jpg 在 chunk 2，应返回 chunk 1 的摘要
    assert store.get_summary_before_image("page_003.jpg") == "摘要1"


def test_get_summary_before_image_no_match(tmp_path: Path):
    """V1.19.2：目标图不在任何 chunk 时返回空字符串。"""
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )

    store = ChunkSummaryStore(tmp_path)
    store.save([
        ChunkSummaryRecord(
            chunk_index=0, chunk_label="1a",
            image_paths=["page_001.jpg"], summary="摘要0",
        ),
    ])
    assert store.get_summary_before_image("page_999.jpg") == ""


def test_get_summary_before_image_file_not_exist(tmp_path: Path):
    """V1.19.2：摘要文件不存在时 get_summary_before_image 返回空字符串。"""
    from manga_translator.storage.chunk_summary_store import ChunkSummaryStore

    store = ChunkSummaryStore(tmp_path)
    assert store.get_summary_before_image("page_001.jpg") == ""


def test_get_summary_by_chunk_index_found(tmp_path: Path):
    """V1.19.2：按 chunk_index 查询存在的记录。"""
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )

    store = ChunkSummaryStore(tmp_path)
    store.save([
        ChunkSummaryRecord(
            chunk_index=0, chunk_label="1a", summary="摘要0",
        ),
        ChunkSummaryRecord(
            chunk_index=1, chunk_label="2a", summary="摘要1",
        ),
    ])
    assert store.get_summary_by_chunk_index(0) == "摘要0"
    assert store.get_summary_by_chunk_index(1) == "摘要1"


def test_get_summary_by_chunk_index_not_found(tmp_path: Path):
    """V1.19.2：chunk_index 不存在时返回空字符串。"""
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )

    store = ChunkSummaryStore(tmp_path)
    store.save([ChunkSummaryRecord(chunk_index=0, chunk_label="1a", summary="摘要0")])
    assert store.get_summary_by_chunk_index(99) == ""


def test_update_summary_existing(tmp_path: Path):
    """V1.19.2：update_summary 更新已存在记录的 summary 字段。"""
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )

    store = ChunkSummaryStore(tmp_path)
    store.save(
        [ChunkSummaryRecord(chunk_index=0, chunk_label="1a", summary="旧摘要")],
        model="qwen3.5:9b",
    )
    store.update_summary(0, "新摘要")

    assert store.get_summary_by_chunk_index(0) == "新摘要"
    # model 字段应保留
    assert store._read_model() == "qwen3.5:9b"


def test_update_summary_not_exist_ignored(tmp_path: Path, caplog):
    """V1.19.2：update_summary 对不存在的 chunk_index 记 warning 并忽略。"""
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )

    store = ChunkSummaryStore(tmp_path)
    store.save([ChunkSummaryRecord(chunk_index=0, chunk_label="1a", summary="摘要0")])

    with caplog.at_level(logging.WARNING):
        store.update_summary(99, "新摘要")

    # 原记录不变
    assert store.get_summary_by_chunk_index(0) == "摘要0"
    # 记录数不变
    assert len(store.load()) == 1
    # 有 warning 日志
    assert any("chunk_index=99" in msg for msg in caplog.messages)


def test_clear_deletes_file(tmp_path: Path):
    """V1.19.2：clear 后 chunk_summaries.json 不存在。"""
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )

    store = ChunkSummaryStore(tmp_path)
    store.save([ChunkSummaryRecord(chunk_index=0, chunk_label="1a")])
    assert (tmp_path / ".manga_translator" / "chunk_summaries.json").exists()

    store.clear()
    assert not (tmp_path / ".manga_translator" / "chunk_summaries.json").exists()


def test_clear_file_not_exist_no_error(tmp_path: Path):
    """V1.19.2：clear 文件不存在时不报错。"""
    from manga_translator.storage.chunk_summary_store import ChunkSummaryStore

    store = ChunkSummaryStore(tmp_path)
    # 不应抛异常
    store.clear()
    assert not (tmp_path / ".manga_translator" / "chunk_summaries.json").exists()


def test_load_corrupted_returns_empty(tmp_path: Path):
    """V1.19.2：损坏的 JSON 文件时 load 返回空列表（不抛异常）。"""
    from manga_translator.storage.chunk_summary_store import ChunkSummaryStore

    meta_dir = tmp_path / ".manga_translator"
    meta_dir.mkdir(parents=True)
    (meta_dir / "chunk_summaries.json").write_text("{invalid json", encoding="utf-8")

    store = ChunkSummaryStore(tmp_path)
    assert store.load() == []


def test_load_sorted_by_chunk_index(tmp_path: Path):
    """V1.19.2：load 返回的记录按 chunk_index 升序排序。"""
    from manga_translator.storage.chunk_summary_store import (
        ChunkSummaryRecord,
        ChunkSummaryStore,
    )

    # 手动写入乱序记录，验证 load 排序
    meta_dir = tmp_path / ".manga_translator"
    meta_dir.mkdir(parents=True)
    data = {
        "version": 1,
        "model": "test",
        "records": [
            {"chunk_index": 2, "chunk_label": "3a", "summary": "摘要2"},
            {"chunk_index": 0, "chunk_label": "1a", "summary": "摘要0"},
            {"chunk_index": 1, "chunk_label": "2a", "summary": "摘要1"},
        ],
    }
    (meta_dir / "chunk_summaries.json").write_text(
        json.dumps(data, ensure_ascii=False), encoding="utf-8"
    )

    store = ChunkSummaryStore(tmp_path)
    loaded = store.load()
    assert [r.chunk_index for r in loaded] == [0, 1, 2]