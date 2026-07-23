# V1.16.9：删除记录后按钮复位 + 导出后缀空格防御 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 修复两个 bug：（1）中止后删除记录，「校正继续」按钮不复位为「开始」；（2）嵌字阶段导出目录名末尾空格导致 `FileNotFoundError`。

**Architecture:** Bug1 在 `TaskManager` 新增 `clear_status` 方法，`delete_project_record` 端点调用它清理内存任务表，前端已有 `location.reload()` 兜底无需改动。Bug2 双层防御：`AppConfig.__post_init__` 与 `export_dir` 都对前缀/后缀做 `rstrip()`，保留前导空格分隔意图。

**Tech Stack:** Python 3.11+ / FastAPI / pytest / vanilla JS（前端仅验证，不改代码）

---

## 文件结构

**修改文件：**
- `manga_translator/web/tasks.py`：`TaskManager` 类新增 `clear_status` 方法
- `manga_translator/web/routes/projects.py`：`delete_project_record` 端点加一行调用
- `manga_translator/config.py`：`AppConfig` 新增 `__post_init__` 方法
- `manga_translator/storage/project_store.py`：`export_dir` 函数加 `.rstrip()`
- `README.md`：追加 V1.16.9 版本历史

**测试文件：**
- `tests/web/test_routes_projects_advanced.py`：新增/扩展删除后状态清理测试
- `tests/core/test_config.py`：新增 export_suffix rstrip 测试
- `tests/storage/test_project_store.py`：新增 export_dir rstrip 测试

---

### Task 1：TaskManager.clear_status 方法（TDD）

**Files:**
- Modify: `manga_translator/web/tasks.py`（`TaskManager` 类内，`cancel` 方法后插入）
- Test: `tests/web/test_tasks.py`（若不存在则创建）

- [ ] **Step 1: 写失败测试**

创建 `tests/web/test_tasks.py`：

```python
"""TaskManager 单元测试。"""
from __future__ import annotations

from pathlib import Path

from manga_translator.web.tasks import TaskManager


def test_clear_status_removes_existing_task():
    """clear_status 清理已存在的任务记录后 get_status 返回 idle 默认状态。"""
    tm = TaskManager(max_workers=1)
    leaf = Path("/tmp/fake_leaf")
    # 模拟已有任务记录：直接注入 _tasks
    from manga_translator.web.tasks import TaskStatus
    tm._tasks[leaf] = TaskStatus(leaf=leaf, status="paused")

    tm.clear_status(leaf)

    status = tm.get_status(leaf)
    assert status.status == "idle"
    assert leaf not in tm._tasks


def test_clear_status_idempotent_for_missing_task():
    """clear_status 对不存在的任务记录不报错（幂等）。"""
    tm = TaskManager(max_workers=1)
    leaf = Path("/tmp/fake_leaf")

    # 不存在也不应抛错
    tm.clear_status(leaf)

    assert leaf not in tm._tasks
```

- [ ] **Step 2: 运行测试验证失败**

Run: `python -m pytest tests/web/test_tasks.py -v`
Expected: FAIL，`AttributeError: 'TaskManager' object has no attribute 'clear_status'`

- [ ] **Step 3: 实现 clear_status 方法**

在 `manga_translator/web/tasks.py` 的 `TaskManager` 类中，`cancel` 方法之后插入：

```python
    def clear_status(self, leaf: Path) -> None:
        """清理指定项目的任务状态记录。

        V1.16.9：用于「删除记录重新开始」场景。delete_project_record 端点删除
        磁盘 .manga_translator/ 元数据后，内存任务表也应同步清理，否则前端
        pollProgress 仍查到旧 task_status（paused/cancelled），按钮不复位为「开始」。
        """
        with self._lock:
            self._tasks.pop(leaf, None)
```

- [ ] **Step 4: 运行测试验证通过**

Run: `python -m pytest tests/web/test_tasks.py -v`
Expected: PASS（2 个测试）

- [ ] **Step 5: 提交**

```bash
git add manga_translator/web/tasks.py tests/web/test_tasks.py
git commit -m "feat(web): TaskManager 新增 clear_status 清理任务表"
```

---

### Task 2：delete_project_record 端点调用 clear_status（TDD）

**Files:**
- Modify: `manga_translator/web/routes/projects.py:395-412`（`delete_project_record` 函数）
- Test: `tests/web/test_routes_projects_advanced.py`（扩展已有测试）

- [ ] **Step 1: 写失败测试**

在 `tests/web/test_routes_projects_advanced.py` 末尾追加：

```python
def test_delete_project_clears_task_manager_status(client, test_root: Path):
    """V1.16.9：DELETE 项目记录后 task_manager 内存任务表也应清理。

    场景：项目暂停后用户删除记录重新开始，若 task_manager 仍保留 paused 状态，
    前端 pollProgress 会继续显示「校正继续」按钮而非「开始」。
    """
    ch1 = test_root / "ch1"
    from manga_translator.models.project import Project
    from manga_translator.models.stage import STAGE_EXTRACTED
    from manga_translator.storage.project_store import save_project
    proj = Project(root_path=str(ch1), stage=STAGE_EXTRACTED)
    save_project(proj, ch1)

    # 从 client.app.state 取 task_manager，注入一个 paused 状态
    task_manager = client.app.state.task_manager
    leaf_path = ch1
    from manga_translator.web.tasks import TaskStatus
    task_manager._tasks[leaf_path] = TaskStatus(leaf=leaf_path, status="paused")
    assert task_manager.get_status(leaf_path).status == "paused"

    # DELETE 后任务表应被清理
    resp = client.delete("/api/projects/ch1")
    assert resp.status_code == 200

    status = task_manager.get_status(leaf_path)
    assert status.status == "idle", "删除记录后 task_status 应复位为 idle"
```

- [ ] **Step 2: 运行测试验证失败**

Run: `python -m pytest tests/web/test_routes_projects_advanced.py::test_delete_project_clears_task_manager_status -v`
Expected: FAIL，`assert status.status == "idle"` 断言失败，实际仍为 "paused"

- [ ] **Step 3: 实现：在 delete_project_record 中调用 clear_status**

读 `manga_translator/web/routes/projects.py` 中 `delete_project_record` 函数（约 395-412 行）。在 `delete_project(leaf_path)` 调用之后、`return` 之前插入 `task_manager.clear_status(leaf_path)`。

定位现有代码片段：

```python
    delete_project(leaf_path)
    return {"leaf": leaf_path.name, "deleted": True}
```

改为：

```python
    delete_project(leaf_path)
    # V1.16.9：同步清理内存任务表，否则前端 pollProgress 仍查到旧 task_status，
    # 「校正继续」按钮不复位为「开始」
    task_manager.clear_status(leaf_path)
    return {"leaf": leaf_path.name, "deleted": True}
```

- [ ] **Step 4: 运行测试验证通过**

Run: `python -m pytest tests/web/test_routes_projects_advanced.py::test_delete_project_clears_task_manager_status -v`
Expected: PASS

- [ ] **Step 5: 运行整个 DELETE 端点测试组验证无回归**

Run: `python -m pytest tests/web/test_routes_projects_advanced.py -k "delete_project" -v`
Expected: PASS（4 个原有测试 + 1 个新增测试全部通过）

- [ ] **Step 6: 提交**

```bash
git add manga_translator/web/routes/projects.py tests/web/test_routes_projects_advanced.py
git commit -m "fix(web): 删除项目记录时同步清理 task_manager 任务表"
```

---

### Task 3：AppConfig.__post_init__ rstrip export 前后缀（TDD）

**Files:**
- Modify: `manga_translator/config.py`（`AppConfig` 类，新增 `__post_init__` 方法）
- Test: `tests/core/test_config.py`

- [ ] **Step 1: 写失败测试**

在 `tests/core/test_config.py` 末尾追加：

```python
def test_app_config_rstrips_export_suffix_trailing_spaces():
    """V1.16.9：AppConfig 构造时 rstrip export_suffix 尾部空格。

    Windows 目录名末尾空格会被 mkdir 自动 strip，但 pathlib 拼接路径保留
    原始空格，导致 save_image 写入路径与实际目录不一致 → FileNotFoundError。
    保留前导空格（设计意图：与原目录名分隔，如 "原名 [klj机翻]"）。
    """
    cfg = AppConfig(export_suffix=" [klj机翻] ")
    assert cfg.export_suffix == " [klj机翻]", "尾部空格应被 rstrip，前导空格保留"


def test_app_config_rstrips_export_prefix_trailing_spaces():
    """V1.16.9：AppConfig 构造时 rstrip export_prefix 尾部空格。"""
    cfg = AppConfig(export_prefix="prefix ")
    assert cfg.export_prefix == "prefix"


def test_app_config_rstrip_preserves_leading_spaces():
    """V1.16.9：rstrip 仅去尾部空格，前导空格保留作为目录名分隔。"""
    cfg = AppConfig(export_prefix=" lead ", export_suffix=" tail ")
    assert cfg.export_prefix == " lead"
    assert cfg.export_suffix == " tail"


def test_app_config_rstrip_no_change_for_clean_values():
    """V1.16.9：无尾部空格的值不受 rstrip 影响。"""
    cfg = AppConfig(export_prefix="", export_suffix=" [klj机翻]")
    assert cfg.export_prefix == ""
    assert cfg.export_suffix == " [klj机翻]"
```

- [ ] **Step 2: 运行测试验证失败**

Run: `python -m pytest tests/core/test_config.py -k "rstrip" -v`
Expected: FAIL，`AssertionError`，实际 `cfg.export_suffix == " [klj机翻] "`（未 rstrip）

- [ ] **Step 3: 实现 __post_init__**

在 `manga_translator/config.py` 的 `AppConfig` 类中，找到 `def to_dict(self) -> dict[str, Any]:`（约 151 行）。在其**之前**插入 `__post_init__`：

```python
    def __post_init__(self) -> None:
        """V1.16.9：rstrip 导出目录前后缀的尾部空格。

        Windows 文件系统不允许目录名末尾空格，mkdir 会自动 strip 末尾空格创建目录，
        但 Python pathlib 拼接路径保留原始空格字符串，导致 save_image 写入路径与
        实际目录不一致 → FileNotFoundError。

        使用 rstrip（仅去尾部）而非 strip，保留前导空格作为目录名分隔的设计意图，
        如 "原名 [klj机翻]" 中 " [klj机翻]" 前导空格分隔原名与后缀标记。
        """
        self.export_prefix = self.export_prefix.rstrip()
        self.export_suffix = self.export_suffix.rstrip()
```

- [ ] **Step 4: 运行测试验证通过**

Run: `python -m pytest tests/core/test_config.py -k "rstrip" -v`
Expected: PASS（4 个测试）

- [ ] **Step 5: 运行完整 test_config.py 确认无回归**

Run: `python -m pytest tests/core/test_config.py -v`
Expected: PASS（所有原有测试 + 新增测试）

- [ ] **Step 6: 提交**

```bash
git add manga_translator/config.py tests/core/test_config.py
git commit -m "fix(config): AppConfig.__post_init__ rstrip 导出前后缀尾部空格"
```

---

### Task 4：export_dir 防御性 rstrip（TDD）

**Files:**
- Modify: `manga_translator/storage/project_store.py:380-397`（`export_dir` 函数）
- Test: `tests/storage/test_project_store.py`

- [ ] **Step 1: 写失败测试**

在 `tests/storage/test_project_store.py` 末尾追加：

```python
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
    """V1.16.9：export_dir 对 prefix 的尾部空格也做 rstrip。"""
    from manga_translator.storage.project_store import export_dir

    class FakeCfg:
        use_legacy_output_dir = False
        export_prefix = "prefix "  # 尾部带空格
        export_suffix = ""

    leaf = tmp_path / "漫画"
    leaf.mkdir()
    result = export_dir(leaf, FakeCfg())
    assert result.name == "prefix漫画", "prefix 尾部空格应被 rstrip 后再拼接"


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
```

- [ ] **Step 2: 运行测试验证失败**

Run: `python -m pytest tests/storage/test_project_store.py -k "export_dir_rstrips or export_dir_preserves or export_dir_no_change" -v`
Expected: FAIL，`test_export_dir_rstrips_trailing_spaces_in_suffix` 断言失败，实际 `result.name == "原漫画 [klj机翻] "`（末尾仍有空格）

- [ ] **Step 3: 实现：export_dir 加 rstrip**

修改 `manga_translator/storage/project_store.py:380-397` 的 `export_dir` 函数。定位现有代码：

```python
    prefix = getattr(cfg, "export_prefix", "") or ""
    suffix = getattr(cfg, "export_suffix", "") or ""
    dir_name = f"{prefix}{Path(leaf_path).name}{suffix}"
    return Path(leaf_path).parent / dir_name
```

改为：

```python
    prefix = getattr(cfg, "export_prefix", "") or ""
    suffix = getattr(cfg, "export_suffix", "") or ""
    # V1.16.9：rstrip dir_name 尾部空格，防御配置层漏 rstrip 与 API 直接传参。
    # Windows 目录名末尾空格会被 mkdir 自动 strip，但 pathlib 拼接路径保留
    # 原始空格，导致 save_image 写入路径与实际目录不一致 → FileNotFoundError。
    # 保留前导空格（设计意图：与原目录名分隔，如 "原名 [klj机翻]"）。
    dir_name = f"{prefix}{Path(leaf_path).name}{suffix}".rstrip()
    return Path(leaf_path).parent / dir_name
```

- [ ] **Step 4: 运行测试验证通过**

Run: `python -m pytest tests/storage/test_project_store.py -k "export_dir_rstrips or export_dir_preserves or export_dir_no_change" -v`
Expected: PASS（4 个测试）

- [ ] **Step 5: 运行完整 test_project_store.py 确认无回归**

Run: `python -m pytest tests/storage/test_project_store.py -v`
Expected: PASS

- [ ] **Step 6: 提交**

```bash
git add manga_translator/storage/project_store.py tests/storage/test_project_store.py
git commit -m "fix(storage): export_dir rstrip 目录名尾部空格防御 FileNotFoundError"
```

---

### Task 5：前端 E2E 测试验证 Bug1 修复（可选，验证已有行为）

**Files:**
- Test: `tests/web/test_e2e_browser.py`（扩展已有 E2E 测试）

**说明：** 前端 `deleteProject` 函数已有 `location.reload()` 兜底（app.js:1481），Task 2 后端修复后 reload 会触发 DOMContentLoaded → pollProgress → 查到 idle → 按钮复位。本任务用 E2E 测试验证端到端行为。

- [ ] **Step 1: 写 E2E 测试**

在 `tests/web/test_e2e_browser.py` 末尾追加：

```python
def test_delete_record_resets_button_to_start(live_server, page, test_root):
    """V1.16.9：暂停后删除记录，「校正继续」按钮应复位为「开始」。

    验证：DELETE 端点清理 task_manager 任务表后，reload → pollProgress
    查到 idle → setActionState('idle') → 「开始」按钮可见、「校正继续」隐藏。
    """
    _install_extract_mocks(page)
    leaf = "ch1"
    _start_extract_and_wait_review_layout(live_server, page, leaf)

    # 此时任务应处于 paused（extract_checkpoint 触发），「校正继续」按钮可见
    expect(page.locator("#resume-btn")).to_be_visible()

    # 触发删除记录：点击删除按钮 + 确认
    page.on("dialog", lambda dialog: dialog.accept())
    page.click("#delete-project-btn")

    # 等待 reload 完成 + pollProgress 执行
    page.wait_for_load_state("networkidle")

    # 验证按钮复位：「开始」可见，「校正继续」隐藏
    expect(page.locator("#start-btn")).to_be_visible()
    expect(page.locator("#resume-btn")).to_be_hidden()
```

- [ ] **Step 2: 运行 E2E 测试**

Run: `python -m pytest tests/web/test_e2e_browser.py::test_delete_record_resets_button_to_start -v`
Expected: PASS（若 playwright 未安装则自动 skip）

- [ ] **Step 3: 提交**

```bash
git add tests/web/test_e2e_browser.py
git commit -m "test(web): E2E 验证删除记录后按钮复位为开始"
```

---

### Task 6：README 更新

**Files:**
- Modify: `README.md`（V1.16.9 版本历史章节）

- [ ] **Step 1: 在 README V1.16.8 章节之前插入 V1.16.9**

定位 README.md 中 V1.16.8 章节标题（`## V1.16.8`），在其之前插入：

```markdown
## V1.16.9（2026-07-23）：删除记录后按钮复位 + 导出后缀空格防御

### 修复

- **删除项目记录时同步清理 task_manager 内存任务表**：用户中止任务后删除记录（删 `.manga_translator/` 元数据），期望按钮从「校正继续」复位为「开始」以便重新开始工作流。根因：`delete_project_record` 端点只删磁盘元数据，未清理 `task_manager._tasks[leaf]` 内存任务表，前端 `pollProgress` 仍查到旧 `task_status=paused/cancelled`，按钮卡住。修复：`TaskManager` 新增 `clear_status(leaf)` 公共方法，`delete_project_record` 端点在 `delete_project(leaf_path)` 后调用它同步清理任务表。前端 `deleteProject` 函数已有 `location.reload()` 兜底（reload 触发 DOMContentLoaded → pollProgress → 查到 idle → 按钮复位），无需前端改动。

- **导出目录名末尾空格导致嵌字 FileNotFoundError**：用户配置 `export_suffix = " [klj机翻] "`（末尾带空格）时，嵌字阶段所有图片报错 `[Errno 2] No such file or directory: '...\\[lkj机翻] \\001.jpg'`。根因：Windows 文件系统不允许目录名末尾空格，`mkdir` 自动 strip 末尾空格创建目录 `...[lkj机翻]`，但 Python `pathlib` 拼接路径保留原始空格字符串，`save_image` 写入路径 `...[lkj机翻] \001.jpg` 与实际目录 `...[lkj机翻]` 不一致 → `FileNotFoundError`。双层防御修复：
  - **源头**：`AppConfig.__post_init__` 对 `export_prefix` / `export_suffix` 做 `rstrip()`（保留前导空格作为目录名分隔意图，如 "原名 [klj机翻]"）。
  - **防御层**：`export_dir` 函数对最终 `dir_name` 做 `rstrip()`，即使配置层漏了（旧配置文件、API 直接传参）也不会让尾部空格进入文件系统。

### 测试

- `tests/web/test_tasks.py`：新增 `test_clear_status_removes_existing_task` / `test_clear_status_idempotent_for_missing_task` 验证 `TaskManager.clear_status` 行为。
- `tests/web/test_routes_projects_advanced.py`：新增 `test_delete_project_clears_task_manager_status` 验证 DELETE 端点清理任务表后 `task_status` 复位为 idle。
- `tests/core/test_config.py`：新增 4 个测试验证 `AppConfig.__post_init__` rstrip 行为（尾部空格去除、前导空格保留、无空格值不受影响）。
- `tests/storage/test_project_store.py`：新增 4 个测试验证 `export_dir` rstrip 防御行为。
- `tests/web/test_e2e_browser.py`：新增 `test_delete_record_resets_button_to_start` E2E 验证按钮复位（playwright 未安装时自动 skip）。
```

- [ ] **Step 2: 提交**

```bash
git add README.md
git commit -m "docs: README 追加 V1.16.9 版本历史"
```

---

### Task 7：全量测试验证

**Files:** 无修改

- [ ] **Step 1: 运行核心模块冒烟测试**

Run: `python -m pytest -q --tb=line tests/core tests/pipeline tests/storage tests/test_config.py --ignore=tests/core/test_ocr_safetensors.py`
Expected: PASS（约 299+8 个测试，新增测试通过）

- [ ] **Step 2: 运行 web 模块完整测试**

Run: `python -m pytest -q --tb=line tests/web`
Expected: PASS（约 195+3 个测试，含 E2E 可能 skip）

- [ ] **Step 3: 如有失败，定位修复后重新运行对应模块**

若步骤 1/2 失败，仅重新运行失败测试对应模块，不跑全量覆盖率报告。

- [ ] **Step 4: 最终提交（如有修复）**

```bash
git add -A
git commit -m "test: V1.16.9 全量测试通过"
```

---

## 自审检查

**1. Spec 覆盖：**
- Bug1（按钮不复位）→ Task 1 (clear_status) + Task 2 (端点调用) + Task 5 (E2E 验证) ✓
- Bug2（嵌字目录不存在）→ Task 3 (AppConfig rstrip) + Task 4 (export_dir rstrip) ✓
- 测试策略中的单元/API/E2E/集成测试 → 全部覆盖 ✓
- README 更新 → Task 6 ✓

**2. Placeholder 扫描：** 无 TBD/TODO，每个 step 都有完整代码与命令 ✓

**3. 类型一致性：**
- `clear_status(leaf: Path) -> None` 在 Task 1 定义，Task 2 调用签名一致 ✓
- `__post_init__(self) -> None` 在 Task 3 定义，签名正确 ✓
- `export_dir(leaf_path, cfg) -> Path` 在 Task 4 修改，与现有签名一致 ✓

**4. 注意事项：**
- Task 5 E2E 测试依赖 `_install_extract_mocks` / `_start_extract_and_wait_review_layout` 辅助函数，这些在 V1.16.6 已存在于 `test_e2e_browser.py`，无需重新定义。
- Task 3 中 `AppConfig` 此前没有 `__post_init__`，新增不会影响现有字段初始化（dataclass 默认字段在 `__post_init__` 前已初始化）。
- Task 4 测试使用 `FakeCfg` 而非真实 `AppConfig`，避免 `__post_init__` 已 rstrip 导致测试无法验证防御层（防御层针对配置层漏 rstrip 的场景）。
