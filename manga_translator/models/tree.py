"""数据模型：TreeNode 递归目录树节点（Pydantic BaseModel）。

S1-1：从 web/schemas.py 迁移到此，消除 storage→web 反向依赖。
storage 层直接 import 此模型构造项目树；web/schemas.py re-export
保持外部 API 兼容（from manga_translator.web.schemas import TreeNode 仍可用）。

使用 Pydantic BaseModel 而非 dataclass：TreeNode 是 Web API 响应模型，
需要自动 JSON 序列化与校验；Pydantic 已是项目必装依赖（非 web extras）。
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class TreeNode(BaseModel):
    """递归目录树节点。

    children 与 leaf_info 二者互斥：分支节点仅 children 非空，
    叶子节点仅 leaf_info 非空；前端据此决定渲染为可展开节点还是可勾选叶子。
    path 为相对 root 的相对路径，根目录用 "." 与 POSIX 风格一致，
    便于跨 Windows/POSIX 路径分隔符统一处理。
    """

    name: str
    path: str
    children: list[TreeNode] = Field(default_factory=list)
    leaf_info: LeafInfo | None = None


class LeafInfo(BaseModel):
    """叶子节点附加信息。

    page_count 已提取项目从 project.json 读取 images 数；
    未提取时由 storage 层实时扫描图片文件数，避免读 project.json 误判。
    has_project 标识是否已存在 project.json，
    前端据此提示「断点续做」或「新建项目」。

    task_status 反映 TaskManager 实时任务状态（idle/running/paused/done/
    failed/cancelled），让前端区分「磁盘上 stage」与「正在运行」：
    例如 stage=translated 但 task_status=running 表示正在嵌字，
    前端可据此禁用启动按钮、显示进度条。默认 "idle" 保持向后兼容，
    未注入 task_manager 时前端按磁盘 stage 渲染即可。
    """

    path: str
    page_count: int
    stage: str = ""
    has_project: bool = False
    task_status: str = "idle"  # idle | running | paused | done | failed | cancelled


# 显式 rebuild 以解析递归引用（TreeNode.children: list[TreeNode]）
# 与嵌套类前向引用（TreeNode.leaf_info: LeafInfo）。
# Pydantic v2 在 from __future__ import annotations 下会延迟到此处才校验。
# 注意：LeafInfo 从嵌套类改为顶层类（原 web/schemas.py 中 LeafInfo 是 TreeNode 的嵌套类），
# 但通过下面的别名保持向后兼容：TreeNode.LeafInfo 仍可访问。
TreeNode.LeafInfo = LeafInfo  # type: ignore[attr-defined]
TreeNode.model_rebuild()
