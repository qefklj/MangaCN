"""测试 web/schemas.py 的 re-export 行为。"""
from __future__ import annotations


def test_treenode_reexported_from_web_schemas():
    """S1-1：web/schemas.py re-export TreeNode，保持 API 兼容。

    外部代码 'from manga_translator.web.schemas import TreeNode' 仍可用。
    """
    from manga_translator.web.schemas import TreeNode
    from manga_translator.models.tree import TreeNode as ModelTreeNode

    # web/schemas 的 TreeNode 应与 models/tree 的 TreeNode 是同一个类
    assert TreeNode is ModelTreeNode, "web/schemas 应 re-export models.tree.TreeNode"

    # 验证 TreeNode 可正常实例化（Pydantic 模型）
    node = TreeNode(name="test", path=".")
    assert node.name == "test"
    assert node.children == []
    assert node.leaf_info is None
