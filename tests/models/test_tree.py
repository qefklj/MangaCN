"""TreeNode / LeafInfo 数据模型单元测试。

参照 tests/models/test_project.py 的测试风格：
纯函数测试，无外部依赖，不创建临时文件。
"""
from __future__ import annotations

from manga_translator.models.tree import LeafInfo, TreeNode


class TestTreeNodeDefaults:
    """TreeNode 默认值。"""

    def test_default_children_empty(self):
        """默认 children 为空列表。"""
        node = TreeNode(name="dir", path=".")
        assert node.children == []

    def test_default_leaf_info_none(self):
        """默认 leaf_info 为 None。"""
        node = TreeNode(name="dir", path=".")
        assert node.leaf_info is None


class TestTreeNodeChildren:
    """TreeNode 递归 children 构造。"""

    def test_single_child(self):
        """单个子节点。"""
        child = TreeNode(name="page.jpg", path="page.jpg")
        parent = TreeNode(name="dir", path=".", children=[child])
        assert len(parent.children) == 1
        assert parent.children[0].name == "page.jpg"

    def test_nested_children(self):
        """嵌套子节点。"""
        leaf = TreeNode(name="page.jpg", path="dir/page.jpg")
        child = TreeNode(name="dir", path="dir", children=[leaf])
        root = TreeNode(name=".", path=".", children=[child])
        assert len(root.children) == 1
        assert len(root.children[0].children) == 1
        assert root.children[0].children[0].name == "page.jpg"

    def test_leaf_info_exclusive_with_children(self):
        """叶子节点有 leaf_info 时 children 为空。"""
        info = LeafInfo(path=".", page_count=5, stage="translated", has_project=True)
        leaf = TreeNode(name="page.jpg", path="page.jpg", leaf_info=info)
        assert leaf.leaf_info is not None
        assert leaf.leaf_info.page_count == 5
        assert leaf.leaf_info.stage == "translated"
        assert leaf.leaf_info.has_project is True
        assert leaf.children == []


class TestLeafInfo:
    """LeafInfo 默认值与自定义。"""

    def test_default_task_status_idle(self):
        """默认 task_status='idle'。"""
        info = LeafInfo(path=".", page_count=0)
        assert info.task_status == "idle"

    def test_custom_task_status(self):
        """自定义 task_status。"""
        info = LeafInfo(path=".", page_count=0, task_status="running")
        assert info.task_status == "running"

    def test_minimal_leaf_info(self):
        """最小 LeafInfo 构造。"""
        info = LeafInfo(path="dir", page_count=10)
        assert info.path == "dir"
        assert info.page_count == 10
        assert info.stage == ""
        assert info.has_project is False


class TestSerialization:
    """序列化/反序列化往返。"""

    def test_leaf_node_roundtrip(self):
        """叶子节点 model_dump → model_validate 往返。"""
        info = LeafInfo(path=".", page_count=3, stage="done", has_project=True)
        leaf = TreeNode(name="page.jpg", path="page.jpg", leaf_info=info)
        data = leaf.model_dump()
        restored = TreeNode.model_validate(data)
        assert restored.name == leaf.name
        assert restored.path == leaf.path
        assert restored.leaf_info is not None
        assert restored.leaf_info.page_count == 3
        assert restored.leaf_info.stage == "done"
        assert restored.leaf_info.has_project is True
        assert restored.children == []

    def test_branch_node_roundtrip(self):
        """分支节点 model_dump → model_validate 往返。"""
        child = TreeNode(name="page.jpg", path="dir/page.jpg")
        parent = TreeNode(name="dir", path="dir", children=[child])
        data = parent.model_dump()
        restored = TreeNode.model_validate(data)
        assert restored.name == "dir"
        assert len(restored.children) == 1
        assert restored.children[0].name == "page.jpg"
        assert restored.leaf_info is None

    def test_nested_tree_roundtrip(self):
        """多层嵌套树 model_dump → model_validate 往返。"""
        leaf = TreeNode(name="p1.jpg", path="a/p1.jpg")
        sub = TreeNode(name="a", path="a", children=[leaf])
        root = TreeNode(name=".", path=".", children=[sub])
        data = root.model_dump()
        restored = TreeNode.model_validate(data)
        assert restored.name == "."
        assert len(restored.children) == 1
        assert restored.children[0].name == "a"
        assert len(restored.children[0].children) == 1
        assert restored.children[0].children[0].name == "p1.jpg"


class TestBackwardCompat:
    """向后兼容性。"""

    def test_leaf_info_type_alias(self):
        """TreeNode.LeafInfo 兼容旧引用。"""
        assert TreeNode.LeafInfo is LeafInfo