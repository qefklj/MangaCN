"""测试项目状态持久化。"""
from __future__ import annotations

from pathlib import Path

import pytest

from manga_translator.exceptions import ProjectCorruptedError
from manga_translator.models.project import ImageRecord, Project, TranslationMeta
from manga_translator.models.text_block import TextBlock
from manga_translator.storage.project_store import (
    load_project,
    project_json_path,
    save_project,
)


def test_save_and_load_project(tmp_path: Path):
    block = TextBlock(
        id="blk_000_000",
        image_path="p001.jpg",
        bbox=(10, 20, 110, 80),
        text="こんにちは",
        translation="你好",
    )
    project = Project(
        root_path=str(tmp_path),
        stage="translated",
        images=[ImageRecord(path="p001.jpg", width=200, height=300, blocks=[block])],
        translation_meta=TranslationMeta(model="test-model"),
    )

    save_project(project)
    json_path = project_json_path(tmp_path)
    assert json_path.exists()

    loaded = load_project(tmp_path)
    assert loaded is not None
    assert loaded.root_path == str(tmp_path)
    assert loaded.stage == "translated"
    assert loaded.images[0].blocks[0].text == "こんにちは"
    assert loaded.images[0].blocks[0].translation == "你好"


def test_load_nonexistent_project(tmp_path: Path):
    assert load_project(tmp_path) is None


def test_load_corrupted_project(tmp_path: Path):
    """损坏的 JSON 抛 ProjectCorruptedError 而非覆盖。"""
    json_path = project_json_path(tmp_path)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text("{invalid json", encoding="utf-8")

    with pytest.raises(ProjectCorruptedError):
        load_project(tmp_path)


def test_save_project_updates_timestamp(tmp_path: Path):
    project = Project(root_path=str(tmp_path), stage="extracted")
    save_project(project)
    loaded = load_project(tmp_path)
    assert loaded is not None
    assert loaded.updated_at != ""


def test_save_project_atomic(tmp_path: Path):
    """保存后不应残留临时文件。"""
    project = Project(root_path=str(tmp_path), stage="extracted")
    save_project(project)
    project_dir = project_json_path(tmp_path).parent
    tmp_files = list(project_dir.glob(".project.*"))
    assert not tmp_files


def test_load_project_handles_invalid_structure(tmp_path: Path):
    """JSON 合法但结构缺字段时抛 ProjectCorruptedError（KeyError 分支）。"""
    from manga_translator.storage.project_store import ensure_project_dirs

    ensure_project_dirs(tmp_path)
    # 缺少 root_path 字段，Project.from_dict 会抛 KeyError
    project_json_path(tmp_path).write_text('{"stage": ""}', encoding="utf-8")

    with pytest.raises(ProjectCorruptedError):
        load_project(tmp_path)


def test_save_project_handles_oserror(tmp_path: Path, monkeypatch):
    """save_project 在 _atomic_replace 失败时抛 ProjectIOError 并清理临时文件。"""
    from manga_translator.exceptions import ProjectIOError
    from manga_translator.storage import project_store

    def _fail_replace(_src: Path, _dst: Path) -> None:
        raise PermissionError("simulated permission denied")

    monkeypatch.setattr(project_store, "_atomic_replace", _fail_replace)

    project = Project(root_path=str(tmp_path), stage="extracted")
    with pytest.raises(ProjectIOError):
        save_project(project)

    # 临时文件应被清理
    project_dir = project_json_path(tmp_path).parent
    tmp_files = list(project_dir.glob(".project.*"))
    assert not tmp_files


def test_delete_project_removes_metadata_dir(tmp_path: Path):
    """delete_project 删除 .manga_translator 目录但保留原图。"""
    from manga_translator.storage.project_store import (
        delete_project,
        ensure_project_dirs,
        project_dir,
    )

    leaf = tmp_path / "to_delete"
    leaf.mkdir()
    (leaf / "page_001.jpg").write_bytes(b"fake image")
    ensure_project_dirs(leaf)
    assert project_dir(leaf).exists()

    delete_project(leaf)

    assert not project_dir(leaf).exists()
    # 原图保留
    assert (leaf / "page_001.jpg").exists()


def test_delete_project_noop_when_absent(tmp_path: Path):
    """delete_project 对无 .manga_translator 的目录不抛异常。"""
    from manga_translator.storage.project_store import delete_project

    leaf = tmp_path / "no_meta"
    leaf.mkdir()
    (leaf / "page_001.jpg").write_bytes(b"fake image")

    # 不抛异常
    delete_project(leaf)
    assert (leaf / "page_001.jpg").exists()


def test_setup_logging_creates_file_handler(tmp_path: Path):
    """setup_logging 返回 FileHandler 并写入日志文件。"""
    import logging

    from manga_translator.storage.project_store import (
        log_path,
        project_dir,
        setup_logging,
    )

    leaf = tmp_path / "log_test"
    leaf.mkdir()
    handler = setup_logging(leaf, level=logging.DEBUG)
    logger = logging.getLogger("manga_translator")
    # 设置 logger 级别以放行 INFO（默认继承 root 的 WARNING 会过滤）
    original_level = logger.level
    logger.setLevel(logging.DEBUG)
    try:
        assert handler.level == logging.DEBUG
        assert log_path(leaf).exists()
        # 写一条日志
        logger.info("test message")
        handler.flush()
        assert log_path(leaf).stat().st_size > 0
    finally:
        handler.close()
        logger.removeHandler(handler)
        logger.setLevel(original_level)

    # .manga_translator/ 目录应已创建
    assert project_dir(leaf).exists()
