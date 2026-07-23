# V1.16.9：删除记录后按钮复位 + 导出后缀空格防御

## 背景与问题

### Bug 1：中止后删除记录，「校正继续」按钮不复位为「开始」

**复现**：项目运行中点「中止」→ 任务状态变 cancelled → 点删除记录（删 `.manga_translator/`）→ 期望按钮变回「开始」，实际仍显示「校正继续」，无法重新开始工作流。

**根因**：
- `delete_project_record` 端点（`manga_translator/web/routes/projects.py:395`）只调用 `delete_project(leaf_path)` 删除磁盘元数据目录，未清理 `task_manager._tasks[leaf]` 内存任务表。
- 前端 `pollProgress` 轮询 `/api/projects/{leaf}/progress` 时，后端从 `task_manager.get_status(leaf)` 查到旧的 `task_status=cancelled/paused`，继续返回该状态。
- 前端 `setActionState('resumable')` 保留「校正继续」按钮，不切换回 `idle`（「开始」按钮）。

### Bug 2：嵌字阶段报错 `No such file or directory`

**复现**：嵌字时所有图片报错 `[Errno 2] No such file or directory: '...\\(C84) A極振りのC84コピー本!! (艦隊これくしょん -艦これ-) [lkj机翻] \\001.jpg'`，路径中 `]` 与 `\` 之间有空格。

**根因**：
- 用户配置 `export_suffix = " [klj机翻] "`（末尾带空格，用户已确认并临时删除）。
- `export_dir`（`manga_translator/storage/project_store.py:378`）拼接 `dir_name = f"{prefix}{leaf_path.name}{suffix}"`，末尾空格保留。
- Windows 文件系统不允许目录名末尾空格，`out_dir.mkdir()` 时系统自动 strip 末尾空格创建目录 `...[lkj机翻]`。
- Python `pathlib` 拼接 `out_dir / out_name` 仍使用带空格的原始字符串，`save_image` 写入路径 `...[lkj机翻] \001.jpg` 与实际目录 `...[lkj机翻]` 不一致 → `FileNotFoundError`。

## 设计

### 修复 1：删除记录时清理任务表

**后端**：
1. `TaskManager` 新增公共方法 `clear_status(leaf: Path) -> None`，内部 `self._tasks.pop(leaf, None)`，加锁。
2. `delete_project_record` 端点在 `delete_project(leaf_path)` 成功后调用 `task_manager.clear_status(leaf_path)`。

```python
# manga_translator/web/tasks.py
class TaskManager:
    def clear_status(self, leaf: Path) -> None:
        """清理指定项目的任务状态记录。

        用于「删除记录重新开始」场景：磁盘元数据已删除，内存任务表也应同步清理，
        否则前端 pollProgress 仍查到旧 task_status，按钮不复位。
        """
        with self._lock:
            self._tasks.pop(leaf, None)
```

```python
# manga_translator/web/routes/projects.py
@router.delete("/{leaf:path}", status_code=200)
def delete_project_record(...):
    if task_manager.is_running(leaf_path):
        raise HTTPException(status_code=409, detail="任务正在运行，请先中止再删除")
    delete_project(leaf_path)
    task_manager.clear_status(leaf_path)  # V1.16.9：同步清理任务表
    return {"leaf": leaf_path.name, "deleted": True}
```

**前端兜底**：
3. `app.js` 中删除记录的 `fetch` 成功后，主动调用一次 `pollProgress()` 让按钮立即复位，不依赖下次 2s 轮询。

### 修复 2：导出后缀空格防御

**源头修复**：
1. `AppConfig.__post_init__` 中 `rstrip` `export_prefix` / `export_suffix` 尾部空格。

```python
# manga_translator/config.py
@dataclass
class AppConfig:
    # ... 现有字段 ...
    export_prefix: str = ""
    export_suffix: str = " [klj机翻]"

    def __post_init__(self) -> None:
        # V1.16.9：rstrip 尾部空格，避免 Windows 目录名末尾空格导致
        # mkdir 自动 strip 与 pathlib 拼接路径不一致，引发 FileNotFoundError。
        # 保留前导空格（设计意图：与原目录名分隔，如 "原名 [klj机翻]"）。
        self.export_prefix = self.export_prefix.rstrip()
        self.export_suffix = self.export_suffix.rstrip()
```

**防御性修复**：
2. `export_dir` 函数对最终 `dir_name` 做 `rstrip()`，即使配置层漏了（如旧配置文件、API 直接传参）也不会让尾部空格进入文件系统。

```python
# manga_translator/storage/project_store.py
def export_dir(leaf_path: str | Path, cfg) -> Path:
    use_legacy = bool(getattr(cfg, "use_legacy_output_dir", False))
    if use_legacy:
        return Path(leaf_path)
    prefix = getattr(cfg, "export_prefix", "") or ""
    suffix = getattr(cfg, "export_suffix", "") or ""
    # V1.16.9：rstrip dir_name 尾部空格，防御配置层漏 rstrip 与 API 直接传参。
    # Windows 目录名末尾空格会被 mkdir 自动 strip，但 pathlib 拼接路径保留
    # 原始空格，导致 save_image 写入路径与实际目录不一致 → FileNotFoundError。
    # 保留前导空格（设计意图：与原目录名分隔）。
    dir_name = f"{prefix}{Path(leaf_path).name}{suffix}".rstrip()
    return Path(leaf_path).parent / dir_name
```

## 数据流

### Bug 1 修复后数据流

```
用户点删除记录
  → DELETE /api/projects/{leaf}
  → delete_project_record:
      1. is_running 检查（运行中拒绝）
      2. delete_project(leaf_path)          # 删磁盘 .manga_translator/
      3. task_manager.clear_status(leaf_path)  # V1.16.9：清内存任务表
      4. 返回 {deleted: true}
  → 前端 fetch 成功
  → pollProgress()  # V1.16.9：前端兜底立即查询
  → GET /api/projects/{leaf}/progress
  → task_manager.get_status(leaf) 返回默认 idle（任务表已清）
  → setActionState('idle')  # 按钮变回「开始」
```

### Bug 2 修复后数据流

```
用户保存配置（export_suffix = " [klj机翻] "）
  → AppConfig.__post_init__ rstrip → export_suffix = " [klj机翻]"
嵌字阶段
  → export_dir(leaf_path, cfg)
  → dir_name = "原名 [klj机翻]".rstrip() → "原名 [klj机翻]"  # 防御层，保留前导空格
  → out_dir = leaf_path.parent / "原名 [klj机翻]"
  → out_dir.mkdir(parents=True, exist_ok=True)  # 创建 "原名 [klj机翻]" 目录
  → save_image(working, out_dir / "001.jpg", ...)  # 路径一致，写入成功
```

## 错误处理

- `clear_status` 内部 `pop` 不存在 key 不报错（`pop(leaf, None)`），无需 try/except。
- `__post_init__` strip 对非字符串字段无害（`export_prefix`/`export_suffix` 类型为 `str`，默认空字符串）。
- `export_dir` 的 `strip()` 对无空格的 dir_name 无副作用。

## 测试策略

### Bug 1 测试

- **单元测试**：`TaskManager.clear_status` 清理后 `get_status` 返回默认 idle 状态。
- **API 测试**：`DELETE /api/projects/{leaf}` 后 `GET /api/projects/{leaf}/progress` 返回 `task_status=idle`。
- **E2E 测试**（已有框架）：中止 → 删除记录 → 验证「开始」按钮可见、「校正继续」按钮隐藏。

### Bug 2 测试

- **单元测试**：`export_dir` 对带末尾空格的 suffix 返回无尾部空格的路径（保留前导空格）。
- **配置测试**：`AppConfig(export_suffix=" [klj机翻] ")` 构造后 `export_suffix == " [klj机翻]"`（rstrip 仅去尾部空格，保留前导空格分隔意图）。
- **集成测试**：带空格 suffix 嵌字时目录创建成功且图片写入成功。

## 影响范围

- `manga_translator/web/tasks.py`：新增 `clear_status` 方法
- `manga_translator/web/routes/projects.py`：`delete_project_record` 加一行调用
- `manga_translator/config.py`：`AppConfig.__post_init__` 加 rstrip
- `manga_translator/storage/project_store.py`：`export_dir` 加 `.rstrip()`
- `manga_translator/web/static/app.js`：删除成功后调 `pollProgress()`
- 测试：新增 4-5 个测试用例
