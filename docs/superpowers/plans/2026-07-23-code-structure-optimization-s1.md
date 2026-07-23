# 代码结构优化 S1 批次（可维护性修复）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 落地 S1 批次 3 项低风险高收益修复：(1) S1-1+S1-2 消除 storage→web 反向依赖（TreeNode 移到 models 层）+ infrastructure docstring 修正；(2) S1-4 统一 OCR 双单例（blocks.py 复用 tasks.py 的 get_detector_and_ocr）；(3) S1-6 消除 13 处 is_running 重复检查（FastAPI Depends 注入）。

**Architecture:** 三个 Task 串行执行，每个走 TDD。Task 1 改数据模型位置 + import 路径；Task 2 删 blocks.py 独立单例改用统一入口；Task 3 新增 Depends 函数 + 改 13 处路由签名。每个 Task 独立 commit。

**Tech Stack:** Python 3.10+ / Pydantic v2 / FastAPI Depends / pytest。

**环境约定：**
- Windows + PowerShell：`git add` 与 `git commit` 必须分两条命令执行。
- 测试分层执行：日常跑相关模块，Task 末尾跑 web 烟雾。
- 同一文件多次 Edit 必须串行调用，不能并行（避免竞态覆盖）。

**Spec 引用：** `docs/superpowers/specs/2026-07-23-code-structure-optimization-design.md` 的 S1-1、S1-2、S1-4、S1-6 小节。

**范围说明：** S1-3（巨型文件拆分）与 S1-5（except Exception 消除）经讨论推到后续批次。S1-2 合并到 Task 1。

---

## 文件结构总览

| 文件 | 任务 | 责任 |
|------|------|------|
| `manga_translator/models/tree.py` | T1 | 新建：TreeNode + LeafInfo Pydantic 模型（从 web/schemas.py 迁移） |
| `manga_translator/web/schemas.py` | T1 | TreeNode 改为 re-export（`from ..models.tree import TreeNode`） |
| `manga_translator/storage/project_store.py` | T1 | import 路径改为 `from ..models.tree import TreeNode` |
| `manga_translator/infrastructure/__init__.py` | T1 | docstring 改为"预留层"说明 |
| `tests/storage/test_project_store.py` | T1 | 验证 storage 不 import web.schemas |
| `tests/web/test_schemas.py` | T1 | 验证 web/schemas re-export TreeNode 可用 |
| `manga_translator/web/routes/blocks.py` | T2 | 删除 `_ocr_instance` + `_get_ocr`，改用 `get_detector_and_ocr` |
| `tests/web/test_routes_blocks.py` | T2 | 验证 OCR 路由用统一单例 |
| `manga_translator/web/deps.py` | T3 | 新增 `ensure_not_running` Depends |
| `manga_translator/web/routes/projects.py` | T3 | 11 处 is_running 检查改用 Depends |
| `manga_translator/web/routes/blocks.py` | T3 | 2 处 is_running 检查改用 Depends |
| `tests/web/test_routes_projects.py` | T3 | 验证 409 行为不变 |

---

## Task 1：S1-1+S1-2 消除 storage→web 反向依赖 + infrastructure docstring

**Files:**
- Create: `manga_translator/models/tree.py`
- Modify: `manga_translator/web/schemas.py:405-444`（TreeNode 定义迁移，改为 re-export）
- Modify: `manga_translator/storage/project_store.py:27-30`（import 路径改）
- Modify: `manga_translator/infrastructure/__init__.py`（docstring 改）
- Test: `tests/storage/test_project_store.py`（新增 import 验证）
- Test: `tests/web/test_schemas.py`（新增 re-export 验证）

**根因回顾：** `storage/project_store.py:30` 有 `from ..web.schemas import TreeNode`，storage（底层）依赖 web（上层），违反分层约定。TreeNode 是 Pydantic BaseModel（有递归引用 + LeafInfo 嵌套类 + model_rebuild），被 storage 深度使用（build_project_tree 返回 TreeNode，构造 TreeNode.LeafInfo）。方案：TreeNode 整体迁移到 models/tree.py（Pydantic 已是项目必装依赖），web/schemas re-export 保持 API 兼容。

### Step 1：写失败测试

- [ ] **1.1 在 `tests/storage/test_project_store.py` 末尾追加 import 验证测试**

先 Read 该文件确认末尾内容，再 Edit 追加：

```python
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
```

- [ ] **1.2 在 `tests/web/test_schemas.py` 末尾追加 re-export 验证测试**

先 Read 该文件确认是否存在；若不存在则新建。追加：

```python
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
```

### Step 2：运行测试验证失败

- [ ] **2.1 跑测试**

```bash
pytest -q --tb=line tests/storage/test_project_store.py::test_storage_does_not_import_web_schemas tests/web/test_schemas.py::test_treenode_reexported_from_web_schemas -v
```

预期：FAIL
- `test_storage_does_not_import_web_schemas`：storage 源码仍含 `from ..web.schemas import`
- `test_treenode_reexported_from_web_schemas`：`models.tree` 模块不存在，ImportError

### Step 3：实现修复

- [ ] **3.1 新建 `manga_translator/models/tree.py`**

```python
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
```

**重要说明**：原 `web/schemas.py` 中 `LeafInfo` 是 `TreeNode` 的嵌套类（`TreeNode.LeafInfo`）。storage 层使用 `TreeNode.LeafInfo(...)` 构造。为保持兼容，迁移后 `LeafInfo` 作为顶层类，但通过 `TreeNode.LeafInfo = LeafInfo` 别名保持 `TreeNode.LeafInfo` 可访问。

- [ ] **3.2 修改 `manga_translator/web/schemas.py` TreeNode 定义改为 re-export**

`manga_translator/web/schemas.py:405-444` 当前（TreeNode + LeafInfo + model_rebuild 整段）：

```python
class TreeNode(BaseModel):
    """递归目录树节点。
    ...
    """
    name: str
    path: str
    children: list[TreeNode] = Field(default_factory=list)
    leaf_info: LeafInfo | None = None

    class LeafInfo(BaseModel):
        """叶子节点附加信息。
        ...
        """
        path: str
        page_count: int
        stage: str = ""
        has_project: bool = False
        task_status: str = "idle"  # idle | running | paused | done | failed | cancelled


# 显式 rebuild 以解析递归引用（TreeNode.children: list[TreeNode]）
# 与嵌套类前向引用（TreeNode.leaf_info: LeafInfo）。
# Pydantic v2 在 from __future__ import annotations 下会延迟到此处才校验。
TreeNode.model_rebuild()
```

改为（整段替换为 re-export）：

```python
# S1-1：TreeNode 与 LeafInfo 已迁移到 models/tree.py，消除 storage→web 反向依赖。
# 此处 re-export 保持外部 API 兼容：from manga_translator.web.schemas import TreeNode 仍可用。
from ..models.tree import TreeNode, LeafInfo  # noqa: F401
```

**注意**：需确认 `web/schemas.py` 中其他地方是否引用了 `LeafInfo`。用 Grep 搜索 `LeafInfo` 在 `web/schemas.py` 中的所有出现，若有其他引用需保持 import 可用（re-export 已覆盖）。同时确认 `ProjectListResponse.tree: TreeNode | None`（line 119）仍能正常解析——re-export 后 `TreeNode` 在 schemas.py 的命名空间中可用。

- [ ] **3.3 修改 `manga_translator/storage/project_store.py:27-30` import 路径**

当前：

```python
# infrastructure 层 import web/schemas 是 V1.1 显式允许的特例：
# TreeNode 是纯结构定义（无 FastAPI 依赖），让 storage 直接构造 TreeNode
# 可避免路由层再做一次 dict→TreeNode 的转换，降低重复代码。
from ..web.schemas import TreeNode
```

改为：

```python
# S1-1：TreeNode 已迁移到 models/tree.py，消除 storage→web 反向依赖。
# storage 层直接 import models 层的数据模型构造项目树。
from ..models.tree import TreeNode
```

- [ ] **3.4 修改 `manga_translator/infrastructure/__init__.py` docstring**

当前：

```python
"""infrastructure 层：封装外部依赖（transformers、HTTP 客户端等）。

依赖方向（AGENTS.md）：本层实现 ``core`` 层定义的接口，
``core`` 层不直接 import 本层；上层（application / interfaces）
通过依赖注入将本层实例传入 ``core``。
"""
```

改为：

```python
"""infrastructure 层：预留层，未来用于封装外部服务适配器。

S1-2：当前为空占位。外部调用（OCR、翻译、图像优化）直接在 core 层实现。
未来如需抽离远程 OCR API、云存储等适配器，可在此层实现。
"""
```

### Step 4：运行测试验证通过

- [ ] **4.1 跑 Task 1 新增测试**

```bash
pytest -q --tb=line tests/storage/test_project_store.py::test_storage_does_not_import_web_schemas tests/web/test_schemas.py::test_treenode_reexported_from_web_schemas -v
```

预期：PASS（2 个测试全过）。

- [ ] **4.2 跑 storage 与 web 模块全量回归**

```bash
pytest -q --tb=line tests/storage tests/web tests/test_config.py -v
```

预期：全部 PASS。重点验证：
- storage 的 build_project_tree 仍正常构造 TreeNode
- web 路由的 ProjectListResponse.tree 序列化正常
- 无 ImportError 或 model_rebuild 相关错误

- [ ] **4.3 Grep 验证 storage 不再 import web.schemas**

用 Grep 工具搜索 `from ..web.schemas import` 在 `manga_translator/storage/` 下应无结果。

### Step 5：提交

- [ ] **5.1 git add**

```bash
git add manga_translator/models/tree.py manga_translator/web/schemas.py manga_translator/storage/project_store.py manga_translator/infrastructure/__init__.py tests/storage/test_project_store.py tests/web/test_schemas.py
```

- [ ] **5.2 git commit**

```bash
git commit -m "refactor(models): S1-1+S1-2 TreeNode 迁移到 models/tree.py 消除 storage→web 反向依赖，infrastructure docstring 改为预留层"
```

---

## Task 2：S1-4 OCR 双单例统一

**Files:**
- Modify: `manga_translator/web/routes/blocks.py:42-50`（删除 `_ocr_instance` + `_get_ocr`）与 `:183`（改用 `get_detector_and_ocr`）
- Test: `tests/web/test_routes_blocks.py`（新增统一单例验证）

**根因回顾：** `blocks.py:43` 的 `_ocr_instance` 与 `tasks.py:672` 的 `_ocr_singleton` 是两份独立模块级单例，加载同一份 manga-ocr 模型（~200MB+），内存翻倍。`tasks.py:674` 的 `get_detector_and_ocr()` 已有锁保护，应作为唯一 OCR 加载入口。

### Step 1：写失败测试

- [ ] **1.1 在 `tests/web/test_routes_blocks.py` 末尾追加统一单例验证测试**

先 Read 该文件确认末尾内容，再 Edit 追加：

```python
def test_blocks_uses_unified_ocr_singleton(monkeypatch):
    """S1-4：blocks.py 应使用 tasks.get_detector_and_ocr 统一单例，
    不应保留独立的 _ocr_instance。

    验证方式：
    1. blocks 模块不应有 _ocr_instance 或 _get_ocr 符号
    2. blocks 模块应 import get_detector_and_ocr
    """
    import inspect
    from manga_translator.web.routes import blocks

    # blocks 模块不应有独立单例
    assert not hasattr(blocks, "_ocr_instance"), "blocks 不应保留独立 _ocr_instance"
    assert not hasattr(blocks, "_get_ocr"), "blocks 不应保留独立 _get_ocr 函数"

    # blocks 模块源码应 import get_detector_and_ocr
    source = inspect.getsource(blocks)
    assert "get_detector_and_ocr" in source, "blocks 应使用 get_detector_and_ocr 统一单例"
```

### Step 2：运行测试验证失败

- [ ] **2.1 跑测试**

```bash
pytest -q --tb=line tests/web/test_routes_blocks.py::test_blocks_uses_unified_ocr_singleton -v
```

预期：FAIL——blocks 模块仍有 `_ocr_instance` 与 `_get_ocr`。

### Step 3：实现修复

- [ ] **3.1 修改 `manga_translator/web/routes/blocks.py` 删除独立单例改用统一入口**

`manga_translator/web/routes/blocks.py:42-50` 当前：

```python
# 模块级 OCR 单例，懒加载
_ocr_instance: OCR | None = None


def _get_ocr() -> OCR:
    global _ocr_instance
    if _ocr_instance is None:
        _ocr_instance = OCR()
    return _ocr_instance
```

改为（整段删除，替换为 import）：

```python
# S1-4：OCR 单例统一使用 tasks.get_detector_and_ocr()，避免双单例内存翻倍。
from ..tasks import get_detector_and_ocr
```

- [ ] **3.2 修改 `manga_translator/web/routes/blocks.py:183` OCR 调用点**

`manga_translator/web/routes/blocks.py:179-186` 当前：

```python
    try:
        with Image.open(img_path) as img:
            x1, y1, x2, y2 = block.bbox
            crop = img.crop((x1, y1, x2, y2))
            ocr = _get_ocr()
            text = ocr.recognize(crop)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"OCR 识别失败: {e}")
```

改为：

```python
    try:
        with Image.open(img_path) as img:
            x1, y1, x2, y2 = block.bbox
            crop = img.crop((x1, y1, x2, y2))
            _, ocr = get_detector_and_ocr()
            text = ocr.recognize(crop)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"OCR 识别失败: {e}")
```

**注意**：`except Exception` 是 S1-5 的范围，本 Task 不改。仅改 `_get_ocr()` → `get_detector_and_ocr()`。

- [ ] **3.3 确认 blocks.py 顶部 import 区不再需要 OCR 直接 import**

用 Grep 搜索 `from.*import.*OCR` 在 `blocks.py` 中的出现。若 `OCR` 仅用于类型注解且已用 `from __future__ import annotations`，可保留 import 或改用 TYPE_CHECKING。若 `OCR` 不再被直接引用（仅通过 `get_detector_and_ocr` 返回），可移除顶层 import。Read blocks.py 顶部确认。

### Step 4：运行测试验证通过

- [ ] **4.1 跑 Task 2 新增测试**

```bash
pytest -q --tb=line tests/web/test_routes_blocks.py::test_blocks_uses_unified_ocr_singleton -v
```

预期：PASS。

- [ ] **4.2 跑 blocks 模块全量回归**

```bash
pytest -q --tb=line tests/web/test_routes_blocks.py -v
```

预期：全部 PASS，原有 blocks 路由测试不受影响。

### Step 5：提交

- [ ] **5.1 git add**

```bash
git add manga_translator/web/routes/blocks.py tests/web/test_routes_blocks.py
```

- [ ] **5.2 git commit**

```bash
git commit -m "refactor(blocks): S1-4 OCR 双单例统一，blocks.py 改用 tasks.get_detector_and_ocr 避免内存翻倍"
```

---

## Task 3：S1-6 is_running 检查重复消除

**Files:**
- Modify: `manga_translator/web/deps.py`（新增 `ensure_not_running` Depends）
- Modify: `manga_translator/web/routes/projects.py`（11 处 is_running 检查改 Depends）
- Modify: `manga_translator/web/routes/blocks.py`（2 处 is_running 检查改 Depends）
- Test: `tests/web/test_routes_projects.py`（验证 409 行为不变）

**根因回顾：** `projects.py` 11 处 + `blocks.py` 2 处 = 13 处复制粘贴 `if task_manager.is_running(leaf_path): raise HTTPException(409, "任务正在运行")`。应抽为 FastAPI Depends 注入。

**关键设计：** FastAPI 同一请求内 Depends 结果会被缓存。`ensure_not_running` 内部依赖 `validate_leaf` 和 `get_task_manager`，路由函数再声明同样的 Depends 不会重复执行。

### Step 1：写失败测试

- [ ] **1.1 在 `tests/web/test_routes_projects.py` 末尾追加 Depends 验证测试**

先 Read 该文件确认末尾内容，再 Edit 追加：

```python
def test_is_running_check_uses_depends_not_manual():
    """S1-6：is_running 检查应通过 Depends 注入，不再手动 if 检查。

    验证方式：projects.py 与 blocks.py 源码中不应再有
    'if task_manager.is_running(leaf_path):' 模式（手动检查）。
    """
    import inspect
    from manga_translator.web.routes import projects, blocks

    projects_source = inspect.getsource(projects)
    blocks_source = inspect.getsource(blocks)

    # 不应再有手动 is_running 检查
    assert "if task_manager.is_running(leaf_path):" not in projects_source, \
        "projects.py 不应再有手动 is_running 检查，应改用 Depends"
    assert "if task_manager.is_running(leaf_path):" not in blocks_source, \
        "blocks.py 不应再有手动 is_running 检查，应改用 Depends"

    # deps.py 应有 ensure_not_running
    from manga_translator.web import deps
    assert hasattr(deps, "ensure_not_running"), "deps.py 应有 ensure_not_running 函数"
```

### Step 2：运行测试验证失败

- [ ] **2.1 跑测试**

```bash
pytest -q --tb=line tests/web/test_routes_projects.py::test_is_running_check_uses_depends_not_manual -v
```

预期：FAIL——projects.py 与 blocks.py 仍有手动 is_running 检查，deps.py 无 ensure_not_running。

### Step 3：实现修复

- [ ] **3.1 在 `manga_translator/web/deps.py` 末尾追加 `ensure_not_running`**

`manga_translator/web/deps.py` 末尾追加：

```python
def ensure_not_running(
    leaf_path: Path = Depends(validate_leaf),
    task_manager: TaskManager = Depends(get_task_manager),
) -> None:
    """S1-6：校验项目当前无运行中任务，否则抛 409。

    替代路由函数内手动的 'if task_manager.is_running(leaf_path): raise HTTPException(409)'
    重复代码。FastAPI 同一请求内 Depends 结果缓存，validate_leaf 与
    get_task_manager 不会重复执行。

    用法：路由签名注入 '_check: None = Depends(ensure_not_running)'。
    若路由还需 leaf_path / task_manager 做其他事，可同时声明
    'leaf_path: Path = Depends(validate_leaf)'，FastAPI 会复用缓存结果。
    """
    if task_manager.is_running(leaf_path):
        raise HTTPException(status_code=409, detail="任务正在运行")
```

- [ ] **3.2 修改 `manga_translator/web/routes/projects.py` 11 处 is_running 检查**

对 projects.py 中每一处 `if task_manager.is_running(leaf_path): raise HTTPException(409, "任务正在运行")`：

1. 删除该 if 块（2 行）
2. 在路由函数签名中添加 `_check: None = Depends(ensure_not_running)`

需要先在 projects.py 顶部 import 区添加：

```python
from ..deps import ensure_not_running
```

然后用 Grep 定位所有 11 处（行号：322, 381, 411, 458, 517, 540, 562, 645, 719, 785, 913），逐一：

**示例（start_pipeline，line 306-323）：**

当前：
```python
@router.post("/{leaf:path}/start", status_code=202)
def start_pipeline(
    leaf_path: Path = Depends(validate_leaf),
    cfg: StartRequest = ...,
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """..."""
    if task_manager.is_running(leaf_path):
        raise HTTPException(status_code=409, detail="任务正在运行")

    checkpoints = cfg.checkpoints or []
```

改为：
```python
@router.post("/{leaf:path}/start", status_code=202)
def start_pipeline(
    leaf_path: Path = Depends(validate_leaf),
    _check: None = Depends(ensure_not_running),
    cfg: StartRequest = ...,
    task_manager: TaskManager = Depends(get_task_manager),
) -> dict:
    """..."""
    checkpoints = cfg.checkpoints or []
```

**注意**：
- `_check: None = Depends(ensure_not_running)` 放在 `leaf_path` 之后（因为 ensure_not_running 内部也依赖 validate_leaf，FastAPI 会缓存）
- 删除函数体内的 `if task_manager.is_running(leaf_path): raise HTTPException(...)` 两行
- 若路由函数体内不再使用 `task_manager`（仅用于 is_running 检查），可移除 `task_manager: TaskManager = Depends(get_task_manager)` 参数。但需逐个确认——有些路由可能还用 task_manager 做其他事（如 start_pipeline 用它启动任务）。**保守策略：保留所有 task_manager 参数，仅删除 if 检查**，避免误删导致功能丢失。

- [ ] **3.3 修改 `manga_translator/web/routes/blocks.py` 2 处 is_running 检查**

blocks.py 中 2 处（line 339, 406）同样处理：

1. 顶部 import `from ..deps import ensure_not_running`
2. 路由签名添加 `_check: None = Depends(ensure_not_running)`
3. 删除 `if task_manager.is_running(leaf_path): raise HTTPException(409, "任务正在运行")`

**注意**：blocks.py 在 Task 2 已 import `get_detector_and_ocr` from `..tasks`，需确认 `from ..deps import ensure_not_running` 不与现有 import 冲突。

### Step 4：运行测试验证通过

- [ ] **4.1 跑 Task 3 新增测试**

```bash
pytest -q --tb=line tests/web/test_routes_projects.py::test_is_running_check_uses_depends_not_manual -v
```

预期：PASS。

- [ ] **4.2 跑 projects + blocks 模块全量回归**

```bash
pytest -q --tb=line tests/web/test_routes_projects.py tests/web/test_routes_blocks.py -v
```

预期：全部 PASS。重点验证 409 行为：
- 对运行中的项目调用 start/abort/extract 等仍返回 409
- 对非运行项目正常执行

- [ ] **4.3 跑 web 模块全量回归**

```bash
pytest -q --tb=line tests/web -v
```

预期：全部 PASS。

### Step 5：提交

- [ ] **5.1 git add**

```bash
git add manga_translator/web/deps.py manga_translator/web/routes/projects.py manga_translator/web/routes/blocks.py tests/web/test_routes_projects.py
```

- [ ] **5.2 git commit**

```bash
git commit -m "refactor(web): S1-6 is_running 检查改用 FastAPI Depends 注入，消除 13 处重复代码"
```

---

## Self-Review

### 1. Spec coverage

- **S1-1 storage 反向依赖**：Task 1 全覆盖（新建 models/tree.py + web/schemas re-export + storage import 改路径）✓
- **S1-2 infrastructure 空层**：Task 1 Step 3.4 合并处理 ✓
- **S1-4 OCR 双单例**：Task 2 全覆盖（删 blocks.py 独立单例 + 改用 get_detector_and_ocr）✓
- **S1-6 is_running 去重**：Task 3 全覆盖（新增 ensure_not_running + 改 13 处路由）✓
- **S1-3/S1-5**：经讨论推到后续批次，本 plan 不覆盖 ✓

### 2. Placeholder scan

扫描全文无 TBD / TODO 等占位符。所有代码块均为完整可执行内容。

Task 3 Step 3.2 中"逐一修改 11 处"虽未列出每处的完整代码（因模式相同），但给出了示例（start_pipeline）+ 明确的行号列表 + 通用规则（删 if 块 + 加 _check 参数）。subagent 可按此规则逐一处理。

### 3. Type consistency

- `TreeNode` 在 models/tree.py 定义为 Pydantic BaseModel，与 web/schemas re-export 一致 ✓
- `LeafInfo` 从嵌套类改为顶层类，通过 `TreeNode.LeafInfo = LeafInfo` 别名保持 storage 层 `TreeNode.LeafInfo(...)` 调用兼容 ✓
- `get_detector_and_ocr()` 返回 `tuple[Detector, OCR]`，blocks.py 用 `_, ocr = get_detector_and_ocr()` 解构 ✓
- `ensure_not_running` 返回 None，路由签名用 `_check: None = Depends(ensure_not_running)` ✓

### 4. 风险检查

- **Task 1 风险**：LeafInfo 从嵌套类改顶层类，`TreeNode.LeafInfo = LeafInfo` 别名是否完全兼容？需验证 storage 层 `TreeNode.LeafInfo(...)` 构造正常。Step 4.2 回归测试覆盖。
- **Task 2 风险**：blocks.py 移除 `OCR` 顶层 import 后，若 `OCR` 仍用于类型注解需保留。Step 3.3 已包含 Grep 确认。
- **Task 3 风险**：13 处路由签名变化，若某路由的 `task_manager` 仅用于 is_running 检查，移除参数后可能影响 FastAPI 依赖注入。保守策略：保留所有 task_manager 参数，仅删除 if 检查。

---

## 执行交付

Plan 已保存到 `docs/superpowers/plans/2026-07-23-code-structure-optimization-s1.md`。

**执行方式：** Subagent-Driven（用户已确认）
- 每个 Task 派发独立 subagent 执行
- Task 间做两阶段 review（代码 review + 测试 review）
- Task 1 完成并 review 通过后再派发 Task 2，以此类推

**S1 完成后验收：**
1. `grep -r "from ..web.schemas import" manga_translator/storage/` 无结果
2. `grep "_ocr_instance" manga_translator/web/routes/blocks.py` 无结果
3. `grep "if task_manager.is_running(leaf_path):" manga_translator/web/routes/` 无结果
4. `manga_translator/models/tree.py` 存在且定义 TreeNode + LeafInfo
5. `manga_translator/web/deps.py` 含 `ensure_not_running` 函数
6. `pytest -q --tb=line tests/web tests/storage` 全部 PASS
7. `git status` 工作区干净（S1 三个 commit 已提交）

S1 验收通过后，再讨论 S1-3（巨型文件拆分）与 S1-5（except Exception 消除）的后续批次。
