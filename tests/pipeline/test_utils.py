"""测试流水线工具：自然排序、图片扫描、叶子文件夹发现。"""
from __future__ import annotations

from pathlib import Path

from PIL import Image

from manga_translator.pipeline.utils import (
    discover_leaf_folders,
    natural_sort_key,
    scan_images,
)


def test_natural_sort_key():
    """自然排序：page_2 < page_10。"""
    paths = ["page_10.jpg", "page_2.jpg", "page_1.jpg"]
    sorted_paths = sorted(paths, key=natural_sort_key)
    assert sorted_paths == ["page_1.jpg", "page_2.jpg", "page_10.jpg"]


def test_natural_sort_with_subdirs():
    """子目录也应按自然排序。"""
    paths = ["ch10/p1.jpg", "ch2/p1.jpg", "ch1/p1.jpg"]
    sorted_paths = sorted(paths, key=natural_sort_key)
    assert sorted_paths == ["ch1/p1.jpg", "ch2/p1.jpg", "ch10/p1.jpg"]


def test_scan_images(tmp_path: Path):
    """扫描应返回所有支持的图片，按自然排序。"""
    # 创建几张图片，故意乱序命名
    for name in ["page_10.jpg", "page_2.jpg", "page_1.png", "page_3.webp", "ignore.txt"]:
        (tmp_path / name).write_bytes(b"") if not name.endswith((".jpg", ".png", ".webp")) else \
        Image.new("RGB", (10, 10)).save(tmp_path / name)

    images = scan_images(tmp_path)
    names = [p.name for p in images]
    assert names == ["page_1.png", "page_2.jpg", "page_3.webp", "page_10.jpg"]


def test_scan_images_empty_folder(tmp_path: Path):
    assert scan_images(tmp_path) == []


def test_scan_images_nonexistent_folder(tmp_path: Path):
    assert scan_images(tmp_path / "nonexistent") == []


def test_discover_leaf_folders_flat(tmp_leaf_folder: Path):
    """单个叶子文件夹直接被发现。"""
    leaves = discover_leaf_folders(tmp_leaf_folder)
    assert len(leaves) == 1
    assert leaves[0] == tmp_leaf_folder


def test_discover_leaf_folders_nested(tmp_nested_root: Path):
    """嵌套目录：每个含图的子文件夹都是叶子。"""
    leaves = discover_leaf_folders(tmp_nested_root)
    assert len(leaves) == 2
    leaf_names = {l.name for l in leaves}
    assert leaf_names == {"ch1", "ch2"}


def test_discover_leaf_folders_ignores_hidden(tmp_path: Path):
    """隐藏目录（.开头）不被视为叶子。"""
    root = tmp_path / "root"
    root.mkdir()
    hidden = root / ".hidden"
    hidden.mkdir()
    # 隐藏目录放图，但应被忽略
    Image.new("RGB", (10, 10)).save(hidden / "p.jpg")

    leaves = discover_leaf_folders(root)
    # 隐藏目录不算叶子；root 本身也无图
    assert leaves == []


def test_discover_leaf_folders_deep_nesting(tmp_path: Path):
    """深层嵌套也应正确发现叶子。"""
    root = tmp_path / "manga"
    deep = root / "vol1" / "ch1"
    deep.mkdir(parents=True)
    Image.new("RGB", (10, 10)).save(deep / "p001.jpg")

    leaves = discover_leaf_folders(root)
    assert len(leaves) == 1
    assert leaves[0] == deep


def test_discover_leaf_folders_no_images(tmp_path: Path):
    """无图片的目录不视为叶子。"""
    root = tmp_path / "empty"
    root.mkdir()
    (root / "text.txt").write_text("hello")
    assert discover_leaf_folders(root) == []


# ==================== V2.1.7：叶子定义统一 ====================


def test_discover_leaf_folders_skips_output_dir(tmp_path: Path):
    """V2.1.7：output/ 子目录含图片时不被当作叶子。"""
    root = tmp_path / "manga"
    root.mkdir()
    leaf = root / "ch1"
    leaf.mkdir()
    (leaf / "page_001.jpg").write_bytes(b"fake")
    # output/ 目录含图片，但不被视为叶子
    output = root / "output"
    output.mkdir()
    (output / "out.png").write_bytes(b"fake")

    leaves = discover_leaf_folders(root)
    assert len(leaves) == 1
    assert leaves[0] == leaf


def test_discover_leaf_folders_skips_manga_translator_dir(tmp_path: Path):
    """V2.1.7：.manga_translator/ 不被当作叶子。"""
    root = tmp_path / "manga"
    root.mkdir()
    leaf = root / "ch1"
    leaf.mkdir()
    (leaf / "page_001.jpg").write_bytes(b"fake")
    # .manga_translator/ 目录含图片，但不被视为叶子
    meta = root / ".manga_translator"
    meta.mkdir()
    (meta / "preview.png").write_bytes(b"fake")

    leaves = discover_leaf_folders(root)
    assert len(leaves) == 1
    assert leaves[0] == leaf


def test_tool_dirs_is_public_constant():
    """V2.1.7：TOOL_DIRS 可从外部 import。
    V2.1.12：常量源定义迁至 config.py，pipeline.utils 保留 re-export 兼容。
    """
    from manga_translator.pipeline.utils import TOOL_DIRS
    assert TOOL_DIRS == frozenset({"output", ".manga_translator"})


def test_tool_dirs_source_is_config_module():
    """V2.1.12：TOOL_DIRS 源定义在 config.py，所有调用方都应从 config 导入。"""
    from manga_translator.config import TOOL_DIRS as cfg_tool_dirs
    from manga_translator.pipeline.utils import TOOL_DIRS as utils_tool_dirs
    assert cfg_tool_dirs is utils_tool_dirs  # 同一对象，re-export 验证
