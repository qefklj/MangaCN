"""测试 web/schemas.py 的 re-export 行为与 PipelineConfig 字段保留。"""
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


def test_pipeline_config_keeps_keep_clean_image():
    """V1.17.11：keep_clean_image=true 解析后保留在 model_dump 中。

    防止 pydantic v2 extra='ignore' 静默丢弃前端配置，导致
    勾选「保留无字版」后 clean/ 子目录未生成。
    """
    from manga_translator.web.schemas import PipelineConfig

    cfg = PipelineConfig(
        ollama_url="http://localhost:11434",
        model="qwen3",
        keep_clean_image=True,
    )
    assert cfg.keep_clean_image is True
    dumped = cfg.model_dump()
    assert dumped["keep_clean_image"] is True


def test_pipeline_config_keeps_inpainter_expand_ratio():
    """V1.17.11：inpainter_expand_ratio=0.05 解析后保留。"""
    from manga_translator.web.schemas import PipelineConfig

    cfg = PipelineConfig(
        ollama_url="http://localhost:11434",
        model="qwen3",
        inpainter_expand_ratio=0.05,
    )
    assert cfg.inpainter_expand_ratio == 0.05
    assert cfg.model_dump()["inpainter_expand_ratio"] == 0.05


def test_pipeline_config_defaults():
    """V1.17.11：未传字段时使用默认值。"""
    from manga_translator.web.schemas import PipelineConfig

    cfg = PipelineConfig(ollama_url="http://localhost:11434", model="qwen3")
    assert cfg.keep_clean_image is False
    assert cfg.inpainter_expand_ratio == 0.03


def test_start_request_inherits_new_fields():
    """V1.17.11：StartRequest 继承 PipelineConfig，自动获得新字段。"""
    from manga_translator.web.schemas import StartRequest

    req = StartRequest(
        ollama_url="http://localhost:11434",
        model="qwen3",
        keep_clean_image=True,
        inpainter_expand_ratio=0.08,
    )
    assert req.keep_clean_image is True
    assert req.inpainter_expand_ratio == 0.08
