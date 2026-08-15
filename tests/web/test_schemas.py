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


def test_pipeline_config_defaults():
    """V1.17.11：未传字段时使用默认值。"""
    from manga_translator.web.schemas import PipelineConfig

    cfg = PipelineConfig(ollama_url="http://localhost:11434", model="qwen3")
    assert cfg.keep_clean_image is False


def test_start_request_inherits_new_fields():
    """V1.17.11：StartRequest 继承 PipelineConfig，自动获得新字段。"""
    from manga_translator.web.schemas import StartRequest

    req = StartRequest(
        ollama_url="http://localhost:11434",
        model="qwen3",
        keep_clean_image=True,
    )
    assert req.keep_clean_image is True


# === V2.0.4.3：BlockResponse ocr_fallback 字段测试 ===


def test_block_response_includes_ocr_fallback_field():
    """BlockResponse 包含 ocr_fallback 字段，默认 False。"""
    from manga_translator.web.schemas import BlockResponse

    resp = BlockResponse(
        id="blk_000_000",
        image_path="page.jpg",
        bbox=[0, 0, 10, 10],
        text="",
        translation=None,
        status="extracted",
        orientation="vertical",
    )
    assert resp.ocr_fallback is False


def test_block_response_ocr_fallback_true():
    """BlockResponse 可设置 ocr_fallback=True。"""
    from manga_translator.web.schemas import BlockResponse

    resp = BlockResponse(
        id="blk_000_000",
        image_path="page.jpg",
        bbox=[0, 0, 10, 10],
        text="",
        translation=None,
        status="extracted",
        orientation="vertical",
        ocr_fallback=True,
    )
    assert resp.ocr_fallback is True
