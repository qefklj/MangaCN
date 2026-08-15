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

    monkeypatch.setattr(project_store, "atomic_replace", _fail_replace)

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

    from manga_translator.logging_setup import setup_logging
    from manga_translator.storage.paths import log_path, project_dir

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


def test_setup_logging_lowers_logger_level_to_allow_info(tmp_path: Path):
    """setup_logging 自动放行 logger 级别，确保 INFO 日志不被过滤。

    回归测试：Web 模式未调用 basicConfig，manga_translator logger 默认继承
    root 的 WARNING，会过滤 INFO 记录导致 run.log 为空。setup_logging 应主动
    将 logger 级别降到 level（默认 INFO），仅放宽不收紧。
    """
    import logging

    from manga_translator.logging_setup import setup_logging
    from manga_translator.storage.paths import log_path

    leaf = tmp_path / "log_level_test"
    leaf.mkdir()
    logger = logging.getLogger("manga_translator")
    original_level = logger.level
    # 模拟 Web 模式：logger 级别为 NOTSET，有效级别继承 root 的 WARNING
    logger.setLevel(logging.NOTSET)
    handler = None
    try:
        handler = setup_logging(leaf)  # 默认 level=INFO
        # logger 有效级别应被降到 INFO，放行 INFO 记录到 handler
        assert logger.getEffectiveLevel() <= logging.INFO
        logger.info("info level message should be captured")
        handler.flush()
        content = log_path(leaf).read_text(encoding="utf-8")
        assert "info level message should be captured" in content
    finally:
        if handler is not None:
            handler.close()
            logger.removeHandler(handler)
        logger.setLevel(original_level)


# === 补充测试：覆盖 project_store 未覆盖分支 ===


def test_save_stage_switches_persists_to_project_json(tmp_path: Path):
    """save_stage_switches 直接持久化后，load_project 应读回相同的 stage_switches。"""
    from manga_translator.models.stage import StageSwitch
    from manga_translator.storage.project_store import save_stage_switches

    proj = Project(root_path=str(tmp_path), stage="extracted")
    save_project(proj, tmp_path)

    switches = {"extract": StageSwitch(enabled=False, pause_after=True)}
    save_stage_switches(tmp_path, switches)

    loaded = load_project(tmp_path)
    assert loaded is not None
    assert "extract" in loaded.stage_switches
    assert loaded.stage_switches["extract"].enabled is False
    assert loaded.stage_switches["extract"].pause_after is True


def test_save_stage_switches_raises_when_project_missing(tmp_path: Path):
    """项目不存在时 save_stage_switches 抛 ProjectIOError（语义为 IO 层缺失）。"""
    from manga_translator.exceptions import ProjectIOError
    from manga_translator.models.stage import StageSwitch
    from manga_translator.storage.project_store import save_stage_switches

    with pytest.raises(ProjectIOError):
        save_stage_switches(tmp_path, {"extract": StageSwitch()})


def test_load_project_raises_on_oserror(tmp_path: Path):
    """load_project 在底层 Path.open 抛 OSError 时转抛 ProjectIOError。"""
    from unittest.mock import patch

    from manga_translator.exceptions import ProjectIOError

    proj = Project(root_path=str(tmp_path), stage="extracted")
    save_project(proj, tmp_path)

    with patch("pathlib.Path.open", side_effect=OSError("disk read error")):
        with pytest.raises(ProjectIOError):
            load_project(tmp_path)


def test_atomic_replace_retries_on_permission_error(tmp_path: Path):
    """_atomic_replace 在首次 PermissionError 后重试，第二次成功。"""
    import os
    from unittest.mock import patch

    from manga_translator.storage._fileutil import atomic_replace as _atomic_replace

    src = tmp_path / "src.tmp"
    src.write_bytes(b"data")
    dst = tmp_path / "dst"

    real_replace = os.replace
    call_count = [0]

    def _flaky_replace(src_arg: Path, dst_arg: Path) -> None:
        call_count[0] += 1
        if call_count[0] == 1:
            raise PermissionError("locked")
        real_replace(src_arg, dst_arg)

    with patch("os.replace", side_effect=_flaky_replace) as mocked:
        _atomic_replace(src, dst, max_attempts=3, backoff=0)

    assert mocked.call_count == 2
    assert dst.exists()
    assert not src.exists()


def test_atomic_replace_raises_after_max_attempts(tmp_path: Path):
    """全部 max_attempts 次 os.replace 都抛 PermissionError 时最终抛 PermissionError。"""
    from unittest.mock import patch

    from manga_translator.storage._fileutil import atomic_replace as _atomic_replace

    src = tmp_path / "src.tmp"
    src.write_bytes(b"data")
    dst = tmp_path / "dst"

    with patch("os.replace", side_effect=PermissionError("locked")) as mocked:
        with pytest.raises(PermissionError):
            _atomic_replace(src, dst, max_attempts=3, backoff=0)

    assert mocked.call_count == 3


def test_build_project_tree_prunes_empty_branch(tmp_path: Path):
    """分支节点所有子目录被剪枝时，build_project_tree 返回空根节点。

    branch/empty/ 结构中，empty 既无图片也无孙目录会被剪枝；
    branch 因所有子节点被剪枝自身也被剪枝（_build_tree_node 返回 None）。
    build_project_tree 对根节点为 None 的情况返回空 TreeNode（children=[]）
    以维持前端可渲染的「无项目」空状态。
    """
    from manga_translator.web.services.project_tree import build_project_tree

    (tmp_path / "branch" / "empty").mkdir(parents=True)
    tree = build_project_tree(tmp_path)
    # branch 因空子目录被剪枝，root 无有效子节点 → 返回空根
    assert tree.children == []


def test_build_leaf_node_falls_back_to_idle_on_attribute_error(tmp_path: Path, caplog):
    """task_manager 不符合 Protocol（缺 get_status）时 leaf_info.task_status 回退 idle 并记录 warning。"""
    import logging

    from manga_translator.web.services.project_tree import build_project_tree

    (tmp_path / "ch1").mkdir()
    (tmp_path / "ch1" / "page_001.jpg").write_bytes(b"fake")

    class _BrokenTaskManager:
        # 故意不实现 get_status，触发 _build_leaf_node 的 AttributeError 回退
        pass

    with caplog.at_level(logging.WARNING, logger="manga_translator.web.services.project_tree"):
        tree = build_project_tree(tmp_path, task_manager=_BrokenTaskManager())

    leaf_node = tree.children[0]
    assert leaf_node.leaf_info is not None
    assert leaf_node.leaf_info.task_status == "idle"
    assert any("task_manager" in rec.message for rec in caplog.records)


def test_save_project_cleans_up_temp_file_on_oserror(tmp_path: Path, monkeypatch):
    """save_project 在 _atomic_replace 失败后清理临时文件；即便 unlink 抛 OSError 也仅吞掉。

    覆盖 _save_project 的 103-104 行：tmp_path.unlink 抛 OSError 时被 except OSError: pass。
    选择 _atomic_replace 失败而非 tmp.write 失败的原因：tmp_path 在 json.dump 之后才赋值，
    若 json.dump 抛 OSError tmp_path 未定义会引发 NameError 而非触发该分支；
    _atomic_replace 失败时 tmp_path 已赋值，方能正确覆盖清理逻辑。
    """
    from manga_translator.exceptions import ProjectIOError
    from manga_translator.storage import project_store

    def _fail_replace(_src: Path, _dst: Path) -> None:
        raise PermissionError("simulated permission denied")

    def _fail_unlink(self: Path, *args: object, **kwargs: object) -> None:
        raise OSError("can't unlink tmp")

    monkeypatch.setattr(project_store, "atomic_replace", _fail_replace)
    monkeypatch.setattr(Path, "unlink", _fail_unlink)

    project = Project(root_path=str(tmp_path), stage="extracted")
    with pytest.raises(ProjectIOError):
        save_project(project)


def test_setup_logging_removes_stale_handler_even_if_close_fails(tmp_path: Path):
    """setup_logging 在旧 handler.close() 抛 OSError 时仍将其从 logger 移除。"""
    import logging
    from unittest.mock import patch

    from manga_translator.logging_setup import setup_logging
    from manga_translator.storage.paths import ensure_project_dirs, log_path

    leaf = tmp_path / "log_fail"
    leaf.mkdir()
    ensure_project_dirs(leaf)
    log_file = log_path(leaf)
    logger = logging.getLogger("manga_translator")

    # 预先注入一个指向同一日志文件的旧 handler
    stale = logging.FileHandler(log_file, encoding="utf-8")
    logger.addHandler(stale)

    handler = None
    try:
        with patch.object(stale, "close", side_effect=OSError("can't close")):
            handler = setup_logging(leaf)
        # 即使 close 抛 OSError，handler 仍应被移除
        assert stale not in logger.handlers
        assert handler in logger.handlers
    finally:
        if handler is not None and handler in logger.handlers:
            logger.removeHandler(handler)
            handler.close()
        if stale in logger.handlers:
            logger.removeHandler(stale)
        try:
            stale.close()
        except OSError:
            pass


def test_export_dir_rstrips_trailing_spaces_in_suffix(tmp_path: Path):
    """V1.16.9：export_dir 对 dir_name 做 rstrip，去掉尾部空格。

    场景：用户配置 export_suffix=" [klj机翻] "（末尾带空格），Windows mkdir
    会自动 strip 末尾空格，但 pathlib 拼接保留原始空格 → FileNotFoundError。
    防御层即使配置层漏 rstrip 也能保证路径一致。
    """
    from manga_translator.storage.project_store import export_dir

    class FakeCfg:
        use_legacy_output_dir = False
        export_prefix = ""
        export_suffix = " [klj机翻] "  # 末尾带空格

    leaf = tmp_path / "原漫画"
    leaf.mkdir()
    result = export_dir(leaf, FakeCfg())
    # 尾部空格应被 rstrip，前导空格保留
    assert result.name == "原漫画 [klj机翻]"
    assert not result.name.endswith(" "), "目录名不应以空格结尾"


def test_export_dir_rstrips_trailing_spaces_in_prefix(tmp_path: Path):
    """V1.16.9：export_dir 防御层仅 rstrip 整个 dir_name 尾部空格。

    prefix 尾部空格会变成目录名中间空格（如 "prefix 漫画"），mkdir 与 pathlib
    都保留中间空格，路径一致，不会触发 FileNotFoundError。因此 prefix 尾部
    空格的清理职责在 AppConfig.__post_init__ 源头层，防御层不负责。

    本测试验证防御层行为：prefix 尾部空格保留在中间（与 mkdir 行为一致），
    确保防御层不过度清理导致路径与文件系统不一致。
    """
    from manga_translator.storage.project_store import export_dir

    class FakeCfg:
        use_legacy_output_dir = False
        export_prefix = "prefix "  # 尾部带空格
        export_suffix = ""

    leaf = tmp_path / "漫画"
    leaf.mkdir()
    result = export_dir(leaf, FakeCfg())
    # prefix 尾部空格变成中间空格保留，防御层不清理（非 Bug 根因）
    assert result.name == "prefix 漫画", "prefix 尾部空格保留为中间空格"
    assert not result.name.endswith(" "), "dir_name 尾部不应有空格"


def test_export_dir_preserves_leading_spaces_in_suffix(tmp_path: Path):
    """V1.16.9：export_dir 保留 suffix 前导空格（设计意图：与原名分隔）。"""
    from manga_translator.storage.project_store import export_dir

    class FakeCfg:
        use_legacy_output_dir = False
        export_prefix = ""
        export_suffix = " [klj机翻]"  # 前导空格保留

    leaf = tmp_path / "漫画"
    leaf.mkdir()
    result = export_dir(leaf, FakeCfg())
    assert result.name == "漫画 [klj机翻]", "前导空格应保留作为分隔"


def test_export_dir_no_change_for_clean_values(tmp_path: Path):
    """V1.16.9：无尾部空格的配置不受 rstrip 影响。"""
    from manga_translator.storage.project_store import export_dir

    class FakeCfg:
        use_legacy_output_dir = False
        export_prefix = ""
        export_suffix = " [klj机翻]"

    leaf = tmp_path / "漫画"
    leaf.mkdir()
    result = export_dir(leaf, FakeCfg())
    assert result.name == "漫画 [klj机翻]"


def test_export_dir_strips_prefix_leading_spaces(tmp_path: Path):
    """V1.16.10：export_dir 防御层 strip dir_name 开头空格。

    prefix 开头空格会成为 dir_name 开头空格，资源管理器显示时不显示，
    用户体验差（看起来前缀没生效）。防御层 strip 去掉开头空格。
    """
    from manga_translator.storage.project_store import export_dir

    class FakeCfg:
        use_legacy_output_dir = False
        export_prefix = " lead"  # 开头带空格
        export_suffix = ""

    leaf = tmp_path / "漫画"
    leaf.mkdir()
    result = export_dir(leaf, FakeCfg())
    assert result.name == "lead漫画", "prefix 开头空格应被 strip"
    assert not result.name.startswith(" "), "dir_name 不应以空格开头"


def test_storage_does_not_import_web_schemas():
    """S1-1：storage 层不应 import web.schemas，消除反向依赖。

    验证方式：检查 storage.project_store 模块的源码不包含
    'from ..web.schemas import' 或 'web.schemas'。
    """
    import inspect
    from manga_translator.storage import project_store

    source = inspect.getsource(project_store)
    assert "from ..web.schemas import" not in source, \
        "storage 不应反向依赖 web.schemas"
    assert "web.schemas" not in source, \
        "storage 源码中不应出现 web.schemas 引用"


def test_translation_meta_last_chunk_strategy_roundtrip(tmp_path: Path):
    """V1.19.2：TranslationMeta.last_chunk_strategy 能通过 project.json 序列化/反序列化往返。"""
    project = Project(
        root_path=str(tmp_path),
        stage="translated",
        images=[ImageRecord(path="p001.jpg", width=200, height=300)],
        translation_meta=TranslationMeta(
            model="test-model",
            last_chunk_strategy="by_image",
        ),
    )
    save_project(project)

    loaded = load_project(tmp_path)
    assert loaded is not None
    assert loaded.translation_meta.last_chunk_strategy == "by_image"


def test_translation_meta_last_chunk_strategy_old_json_default(tmp_path: Path):
    """V1.19.2：旧 project.json 无 last_chunk_strategy 字段时反序列化为空字符串。"""
    import json

    meta_dir = tmp_path / ".manga_translator"
    meta_dir.mkdir(parents=True)
    # 手动写入无 last_chunk_strategy 字段的旧格式
    old_data = {
        "root_path": str(tmp_path),
        "stage": "translated",
        "images": [],
        "translation_meta": {
            "ollama_url": "http://localhost:11434",
            "model": "test",
            "context_size": 4096,
            "chunk_count": 1,
            "translated_at": "2026-07-27T00:00:00",
        },
    }
    (meta_dir / "project.json").write_text(
        json.dumps(old_data, ensure_ascii=False), encoding="utf-8"
    )

    loaded = load_project(tmp_path)
    assert loaded is not None
    assert loaded.translation_meta.last_chunk_strategy == ""


# ==================== V2.1.6：SQLite 迁移 ====================


def test_project_json_has_no_images_after_save(tmp_path: Path):
    """V2.1.6：save 后 project.json 的 images 字段为空数组。"""
    import json

    block = TextBlock(
        id="blk_000_000",
        image_path="p001.jpg",
        bbox=(10, 20, 110, 80),
        text="こんにちは",
    )
    project = Project(
        root_path=str(tmp_path),
        stage="extracted",
        images=[
            ImageRecord(path="p001.jpg", width=200, height=300, blocks=[block])
        ],
    )
    save_project(project)

    json_path = project_json_path(tmp_path)
    with json_path.open("r", encoding="utf-8") as f:
        data = json.load(f)

    assert data["images"] == []
    assert data["image_count"] == 1
    assert data["block_count"] == 1


def test_project_json_has_cache_fields(tmp_path: Path):
    """V2.1.6：save 后 project.json 包含 image_count / block_count 缓存字段。"""
    import json

    block = TextBlock(
        id="blk_000_000",
        image_path="p001.jpg",
        bbox=(10, 20, 110, 80),
        text="こんにちは",
    )
    project = Project(
        root_path=str(tmp_path),
        stage="extracted",
        images=[
            ImageRecord(path="p001.jpg", width=200, height=300, blocks=[block]),
            ImageRecord(path="p002.jpg", width=200, height=300),
        ],
    )
    save_project(project)

    json_path = project_json_path(tmp_path)
    with json_path.open("r", encoding="utf-8") as f:
        data = json.load(f)

    assert data["image_count"] == 2
    assert data["block_count"] == 1


def test_migrate_old_project_json(tmp_path: Path):
    """V2.1.6：旧格式 project.json（含 images）自动迁移到 SQLite。"""
    import json

    # 手动构造旧格式 project.json
    meta_dir = tmp_path / ".manga_translator"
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
        json.dumps(old_data, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # 需要在 .manga_translator/ 目录下创建 project.db，而非测试目录
    # 重置 set_db_path 为 None，让 blocks_store 使用默认路径
    from manga_translator.storage import blocks_store

    blocks_store.set_db_path(None)

    # 手动清理可能残留的 schema_initialized 状态
    # （其他测试可能已经初始化过同一路径）
    blocks_store._store._schema_initialized.clear()

    loaded = load_project(tmp_path)
    assert loaded is not None
    assert len(loaded.images) == 1
    assert loaded.images[0].blocks[0].text == "こんにちは"
    assert loaded.images[0].blocks[0].translation == "你好"

    # 验证 project.json 的 images 已置空，缓存字段已写入
    json_path = project_json_path(tmp_path)
    with json_path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    assert data["images"] == []
    assert data["image_count"] == 1
    assert data["block_count"] == 1

    # 清理
    import shutil
    shutil.rmtree(meta_dir, ignore_errors=True)
    blocks_store.set_db_path(None)


def test_load_project_migrates_to_sqlite_once(tmp_path: Path):
    """V2.1.6：旧格式 project.json 迁移后，再次 load 不重复迁移。"""
    import json

    from manga_translator.storage import blocks_store

    blocks_store.set_db_path(None)

    meta_dir = tmp_path / ".manga_translator"
    meta_dir.mkdir(parents=True)
    old_data = {
        "root_path": str(tmp_path),
        "stage": "extracted",
        "images": [
            {
                "path": "p001.jpg",
                "width": 100,
                "height": 200,
                "failed": False,
                "blocks": [],
            }
        ],
    }
    (meta_dir / "project.json").write_text(
        json.dumps(old_data, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # 第一次 load：触发迁移
    loaded1 = load_project(tmp_path)
    assert loaded1 is not None
    assert len(loaded1.images) == 1

    # 验证 project.json 已更新
    with (meta_dir / "project.json").open("r", encoding="utf-8") as f:
        data = json.load(f)
    assert data["images"] == []

    # 第二次 load：不应再迁移，数据正确
    loaded2 = load_project(tmp_path)
    assert loaded2 is not None
    assert len(loaded2.images) == 1

    # 清理
    import shutil
    shutil.rmtree(meta_dir, ignore_errors=True)
    blocks_store.set_db_path(None)


def test_load_project_empty_images_no_db(tmp_path: Path):
    """V2.1.6：新项目（无 images 数据，无 project.db）load 返回空 images。"""
    project = Project(root_path=str(tmp_path), stage="extracted")
    save_project(project)

    # 手动删除 project.db（模拟新项目）
    from manga_translator.storage.paths import project_dir
    db_file = project_dir(tmp_path) / "project.db"
    if db_file.exists():
        db_file.unlink()

    loaded = load_project(tmp_path)
    assert loaded is not None
    assert loaded.images == []
    assert loaded.stage == "extracted"


# ==================== V2.1.7：跨项目元信息索引 ====================


def test_build_project_tree_with_summaries(tmp_path: Path):
    """V2.1.7：传入 summaries 时不调 load_project，tree 正确渲染。"""
    from manga_translator.web.services.project_tree import build_project_tree

    leaf = tmp_path / "ch1"
    leaf.mkdir()
    (leaf / "page_001.jpg").write_bytes(b"fake")
    _write_project_json(leaf, "translated", 10, 85)

    from manga_translator.storage.paths import ProjectSummaryData

    summaries = {"ch1": ProjectSummaryData(
        stage="translated", image_count=10, block_count=85,
        has_errors=False, updated_at="2026-01-01T00:00:00",
    )}
    tree = build_project_tree(tmp_path, summaries=summaries)
    assert len(tree.children) == 1
    leaf_node = tree.children[0]
    assert leaf_node.leaf_info is not None
    assert leaf_node.leaf_info.stage == "translated"
    assert leaf_node.leaf_info.page_count == 10


def test_build_project_tree_without_summaries_backward_compat(tmp_path: Path):
    """V2.1.7：不传 summaries 时仍走 load_project（旧行为）。"""
    from manga_translator.web.services.project_tree import build_project_tree

    leaf = tmp_path / "ch1"
    leaf.mkdir()
    (leaf / "page_001.jpg").write_bytes(b"fake")
    proj = Project(
        root_path=str(leaf),
        stage="extracted",
        images=[ImageRecord(path="page_001.jpg", width=200, height=300)],
    )
    save_project(proj, leaf)

    # 不传 summaries → 回退到 load_project
    tree = build_project_tree(tmp_path)
    assert len(tree.children) == 1
    leaf_node = tree.children[0]
    assert leaf_node.leaf_info is not None
    assert leaf_node.leaf_info.stage == "extracted"
    assert leaf_node.leaf_info.page_count == 1


def test_save_project_with_root_path_syncs_index(tmp_path: Path):
    """V2.1.7：save_project(root_path=...) 后 query_project_index 返回最新数据。"""
    from manga_translator.storage.project_index_store import (
        query_project_index,
        set_index_db_path,
    )

    db_path = tmp_path / "index.db"
    set_index_db_path(db_path)

    leaf = tmp_path / "ch1"
    leaf.mkdir()
    (leaf / "page_001.jpg").write_bytes(b"fake")
    block = TextBlock(
        id="blk_000_000",
        image_path="page_001.jpg",
        bbox=(10, 20, 110, 80),
        text="test",
    )
    project = Project(
        root_path=str(leaf),
        stage="extracted",
        images=[ImageRecord(path="page_001.jpg", width=200, height=300, blocks=[block])],
    )
    save_project(project, leaf, root_path=tmp_path)

    root_str = str(tmp_path).replace("\\", "/")
    rows = query_project_index(root_str)
    assert len(rows) == 1
    assert rows[0]["leaf_path"] == "ch1"
    assert rows[0]["stage"] == "extracted"
    assert rows[0]["image_count"] == 1
    assert rows[0]["block_count"] == 1

    set_index_db_path(None)


def test_save_project_without_root_path_skips_index(tmp_path: Path):
    """V2.1.7：save_project() 不传 root_path 时不更新索引。"""
    from manga_translator.storage.project_index_store import (
        query_project_index,
        set_index_db_path,
    )

    db_path = tmp_path / "index.db"
    set_index_db_path(db_path)

    leaf = tmp_path / "ch1"
    leaf.mkdir()
    (leaf / "page_001.jpg").write_bytes(b"fake")
    project = Project(root_path=str(leaf), stage="extracted")
    save_project(project, leaf)  # 不传 root_path

    root_str = str(tmp_path).replace("\\", "/")
    rows = query_project_index(root_str)
    assert rows == []  # 索引未被更新

    set_index_db_path(None)


# ── 辅助函数 ──


def _write_project_json(
    leaf: Path, stage: str, image_count: int, block_count: int,
) -> None:
    """在叶子下创建 project.json（含缓存字段）。"""
    import json
    meta_dir = leaf / ".manga_translator"
    meta_dir.mkdir(parents=True)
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
