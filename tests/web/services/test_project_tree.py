"""测试 V1.1 build_project_tree 与 export_dir。

测试 V1.1 build_project_tree 与 export_dir。

覆盖 spec v1.1-folder-and-pipeline-modularization 的 Task 31.1 / 31.2：
- build_project_tree：空目录、嵌套结构、project.json page_count、空目录剪枝
- export_dir：默认命名、自定义前后缀、legacy 模式

V1.1 Task 8：补充 task_manager 注入测试，验证 leaf_info.task_status 正确填充。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from manga_translator.config import AppConfig
from manga_translator.models.project import ImageRecord, Project
from manga_translator.storage.project_store import (
    export_dir,
    save_project,
)
from manga_translator.web.services.project_tree import build_project_tree


# === SubTask 31.1: build_project_tree 嵌套结构 ===


def test_build_project_tree_returns_empty_root_for_empty_dir(tmp_path: Path):
    """空目录返回只含根节点的 tree。"""
    tree = build_project_tree(tmp_path)
    assert tree.name == tmp_path.name
    assert tree.children == []


def test_build_project_tree_builds_nested_structure(tmp_path: Path):
    """嵌套目录正确构建为 TreeNode 递归结构。"""
    (tmp_path / "卷1" / "ch1").mkdir(parents=True)
    (tmp_path / "卷1" / "ch1" / "page_001.jpg").write_bytes(b"fake")
    (tmp_path / "卷1" / "ch2").mkdir(parents=True)
    (tmp_path / "卷1" / "ch2" / "page_001.jpg").write_bytes(b"fake")
    (tmp_path / "卷2" / "ch3").mkdir(parents=True)
    (tmp_path / "卷2" / "ch3" / "page_001.png").write_bytes(b"fake")

    tree = build_project_tree(tmp_path)
    assert len(tree.children) == 2  # 卷1, 卷2
    vol1 = next(c for c in tree.children if c.name == "卷1")
    assert len(vol1.children) == 2  # ch1, ch2
    # 叶子节点应有 leaf_info，无 children
    ch1 = vol1.children[0]
    assert ch1.leaf_info is not None
    assert ch1.leaf_info.page_count == 1
    assert ch1.leaf_info.has_project is False
    assert ch1.leaf_info.stage == ""


def test_build_project_tree_reads_page_count_from_project_json(tmp_path: Path):
    """已提取项目从 project.json 读 page_count 与 stage。"""
    leaf = tmp_path / "ch1"
    leaf.mkdir()
    (leaf / "page_001.jpg").write_bytes(b"fake")
    (leaf / "page_002.jpg").write_bytes(b"fake")
    # 创建 project.json，含 2 张图的记录
    proj = Project(
        root_path=str(leaf),
        stage="translated",
        images=[
            ImageRecord(path="page_001.jpg", width=200, height=300),
            ImageRecord(path="page_002.jpg", width=200, height=300),
        ],
    )
    save_project(proj, leaf)

    tree = build_project_tree(tmp_path)
    assert len(tree.children) == 1
    leaf_node = tree.children[0]
    assert leaf_node.leaf_info is not None
    assert leaf_node.leaf_info.has_project is True
    assert leaf_node.leaf_info.page_count == 2
    assert leaf_node.leaf_info.stage == "translated"


def test_build_project_tree_filters_empty_directories(tmp_path: Path):
    """空目录（无图片无子目录）不出现在 tree 中。"""
    (tmp_path / "empty").mkdir()
    # 再加一个含图片的叶子，保证根节点本身不被剪枝
    (tmp_path / "ch1").mkdir()
    (tmp_path / "ch1" / "page_001.jpg").write_bytes(b"fake")

    tree = build_project_tree(tmp_path)
    assert all(c.name != "empty" for c in tree.children)
    assert any(c.name == "ch1" for c in tree.children)


def test_build_project_tree_skips_hidden_directories(tmp_path: Path):
    """以 . 开头的隐藏目录（如 .manga_translator）不进入 tree。"""
    (tmp_path / "ch1").mkdir()
    (tmp_path / "ch1" / "page_001.jpg").write_bytes(b"fake")
    (tmp_path / ".manga_translator").mkdir()
    (tmp_path / ".manga_translator" / "project.json").write_text("{}")

    tree = build_project_tree(tmp_path)
    assert all(not c.name.startswith(".") for c in tree.children)


def test_build_project_tree_with_output_subdir_still_leaf(tmp_path: Path):
    """目录含 output/ 子目录时仍被识别为叶子项目。

    嵌字后会在叶子目录下生成 output/ 子目录，不应使该目录失去叶子身份。
    """
    (tmp_path / "ch1").mkdir()
    (tmp_path / "ch1" / "page_001.jpg").write_bytes(b"fake")
    (tmp_path / "ch1" / "output").mkdir()
    (tmp_path / "ch1" / "output" / "page_001_cn.jpg").write_bytes(b"fake")

    tree = build_project_tree(tmp_path)
    assert len(tree.children) == 1
    ch1 = tree.children[0]
    assert ch1.leaf_info is not None
    assert ch1.leaf_info.page_count == 1
    assert ch1.children == []


def test_build_project_tree_with_output_and_real_subdir_is_branch(tmp_path: Path):
    """目录含 output/ 和真实子目录时仍为分支节点。

    只有当所有子目录都是工具目录（output/.manga_translator）时才视为叶子，
    存在真实子目录（如 ch1/）时仍应识别为分支节点。
    """
    (tmp_path / "ch1").mkdir()
    (tmp_path / "ch1" / "page_001.jpg").write_bytes(b"fake")
    (tmp_path / "ch1" / "output").mkdir()  # 工具目录，应被忽略
    (tmp_path / "ch1" / "sub").mkdir()  # 真实子目录
    (tmp_path / "ch1" / "sub" / "page_001.jpg").write_bytes(b"fake")

    tree = build_project_tree(tmp_path)
    assert len(tree.children) == 1
    ch1 = tree.children[0]
    # 有真实子目录，应识别为分支节点
    assert ch1.leaf_info is None
    assert len(ch1.children) == 1
    assert ch1.children[0].name == "sub"


def test_build_project_tree_handles_corrupted_project_json(tmp_path: Path, caplog):
    """损坏的 project.json 不阻塞整棵树加载，has_project 降级为 False。"""
    leaf = tmp_path / "ch1"
    leaf.mkdir()
    (leaf / "page_001.jpg").write_bytes(b"fake")
    # 写入损坏的 project.json
    from manga_translator.storage.project_store import ensure_project_dirs, project_json_path
    ensure_project_dirs(leaf)
    project_json_path(leaf).write_text("{invalid json", encoding="utf-8")

    # 不抛异常，返回的 tree 中 ch1 仍存在但 has_project=False
    tree = build_project_tree(tmp_path)
    assert len(tree.children) == 1
    leaf_node = tree.children[0]
    assert leaf_node.leaf_info is not None
    assert leaf_node.leaf_info.has_project is False


# === SubTask 8.7: build_project_tree task_status 注入测试 ===


@dataclass
class _StubStatus:
    """模拟 TaskManager.TaskStatus 的最小结构。"""
    status: str = "idle"


class _StubTaskManager:
    """实现 TaskStatusProvider Protocol 的桩实现。

    用 dict 配置 leaf → status 映射；未配置的 leaf 返回 idle。
    避免引入 unittest.mock 让测试逻辑更直观可读。
    """

    def __init__(self, status_map: dict[Path, str] | None = None):
        self._status_map = status_map or {}

    def get_status(self, leaf: Path):
        return _StubStatus(status=self._status_map.get(leaf, "idle"))


def test_build_tree_without_task_manager(tmp_path: Path):
    """task_manager=None 时所有 leaf 的 task_status 应为默认 "idle"。

    保证向后兼容：未注入 task_manager 时 task_status 字段不抛异常、
    不改变现有行为，仅作为默认值占位。
    """
    (tmp_path / "ch1").mkdir()
    (tmp_path / "ch1" / "page_001.jpg").write_bytes(b"fake")
    (tmp_path / "ch2").mkdir()
    (tmp_path / "ch2" / "page_001.jpg").write_bytes(b"fake")

    tree = build_project_tree(tmp_path, task_manager=None)

    # 所有叶子节点的 task_status 必须为 "idle"
    for child in tree.children:
        assert child.leaf_info is not None
        assert child.leaf_info.task_status == "idle"


def test_build_tree_with_task_manager_injects_status(tmp_path: Path):
    """注入 task_manager 后 leaf_info.task_status 反映实时状态。

    构造 ch1=running / ch2=idle 的桩任务管理器，
    验证 build_project_tree 把状态正确写入对应叶子节点。
    """
    ch1 = tmp_path / "ch1"
    ch2 = tmp_path / "ch2"
    ch1.mkdir()
    (ch1 / "page_001.jpg").write_bytes(b"fake")
    ch2.mkdir()
    (ch2 / "page_001.jpg").write_bytes(b"fake")

    stub = _StubTaskManager(status_map={ch1: "running", ch2: "idle"})
    tree = build_project_tree(tmp_path, task_manager=stub)

    leaves_by_name = {c.name: c for c in tree.children}
    assert leaves_by_name["ch1"].leaf_info.task_status == "running"
    assert leaves_by_name["ch2"].leaf_info.task_status == "idle"


def test_build_tree_with_task_manager_nested_status(tmp_path: Path):
    """嵌套目录下 task_manager 注入也能正确定位叶子。

    验证 task_manager 用绝对路径（folder）作为 key 调用 get_status，
    与 TaskManager.get_status(leaf: Path) 签名一致。
    """
    ch1 = tmp_path / "卷1" / "ch1"
    ch2 = tmp_path / "卷1" / "ch2"
    ch1.mkdir(parents=True)
    (ch1 / "page_001.jpg").write_bytes(b"fake")
    ch2.mkdir(parents=True)
    (ch2 / "page_001.jpg").write_bytes(b"fake")

    stub = _StubTaskManager(status_map={ch1: "paused", ch2: "done"})
    tree = build_project_tree(tmp_path, task_manager=stub)

    vol1 = next(c for c in tree.children if c.name == "卷1")
    leaves_by_name = {c.name: c for c in vol1.children}
    assert leaves_by_name["ch1"].leaf_info.task_status == "paused"
    assert leaves_by_name["ch2"].leaf_info.task_status == "done"


# === SubTask 31.2: export_dir 命名规则 ===


def test_export_dir_default_naming():
    """默认命名：原名 + (lkj机翻)，同级目录。"""
    cfg = AppConfig(export_prefix="", export_suffix=" (lkj机翻)")
    leaf = Path("/comics/卷1/ch1")
    result = export_dir(leaf, cfg)
    assert result == Path("/comics/卷1/ch1 (lkj机翻)")


def test_export_dir_custom_prefix_suffix():
    """自定义前后缀。"""
    cfg = AppConfig(export_prefix="汉化_", export_suffix="_v2")
    leaf = Path("/comics/ch1")
    result = export_dir(leaf, cfg)
    assert result == Path("/comics/汉化_ch1_v2")


def test_export_dir_legacy_mode():
    """legacy 模式：getattr 获取 use_legacy_output_dir=True 时返回 leaf_path 自身。"""
    from unittest.mock import patch
    cfg = AppConfig(export_prefix="", export_suffix="")
    leaf = Path("/comics/ch1")
    with patch.object(cfg, "use_legacy_output_dir", True, create=True):
        result = export_dir(leaf, cfg)
    assert result == Path("/comics/ch1")


def test_export_dir_only_prefix():
    """仅设置 prefix，suffix 为空字符串。"""
    cfg = AppConfig(export_prefix="汉化_", export_suffix="")
    leaf = Path("/comics/ch1")
    result = export_dir(leaf, cfg)
    assert result == Path("/comics/汉化_ch1")


def test_export_dir_only_suffix():
    """仅设置 suffix，prefix 为空字符串。"""
    cfg = AppConfig(export_prefix="", export_suffix="_v2")
    leaf = Path("/comics/ch1")
    result = export_dir(leaf, cfg)
    assert result == Path("/comics/ch1_v2")


def test_export_dir_legacy_mode_ignores_prefix_suffix():
    """legacy 模式下 prefix/suffix 被忽略。"""
    from unittest.mock import patch
    cfg = AppConfig(
        export_prefix="汉化_",
        export_suffix="_v2",
    )
    leaf = Path("/comics/ch1")
    with patch.object(cfg, "use_legacy_output_dir", True, create=True):
        result = export_dir(leaf, cfg)
    # legacy 模式直接返回 leaf_path，不看 prefix/suffix
    assert result == Path("/comics/ch1")
