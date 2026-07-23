# V1.1 文件夹管理与流程模块化 Spec

## Why

1.0 版本以扁平卡片列表展示项目，缺少目录层级与检索能力，用户在大型漫画库（数百个叶子文件夹）中定位项目困难；流程为「提取→翻译→嵌字」固定串联，用户无法跳过任一阶段或独立运行某阶段；导出文件夹命名固定为 `output/`，无法区分多个版本。

1.1 版本要解决这三类使用痛点：让工具适配真实漫画库的目录结构、提供灵活的流程编排、并支持自定义导出命名。同时提供快捷启动脚本降低小白用户的使用门槛。

## What Changes

### 文件夹管理与浏览

- 首页项目展示由扁平卡片列表改为 **可折叠目录树**，保留原始文件夹层级
- 每个叶子文件夹卡片显示页数（如 `4P`）
- 支持父目录勾选（自动传染所有子叶子）+ Ctrl 多选 + Shift 范围多选
- 顶部增加检索框，按文件夹名模糊匹配
- 批量启动流水线（提取/翻译/嵌字任一阶段），显示批量进度总览

### 流程模块化（每阶段可开关 + 每阶段后可选校对）

- 在项目详情页与全局配置中提供 4 个阶段开关：`extract` / `translate` / `embed` / `export`
- 每个阶段后增加独立「暂停人工校正」开关（取代当前 `checkpoints` 数组，向后兼容）
- 提取阶段支持「修改 bbox 后重新提取单张」与「批量修改完后重新提取所有」
- 嵌字阶段支持调整单块的位置/大小/字体（字体形变本期跳过，UI 标注未来版本）
- 导出阶段独立化，支持配置输出目录命名

### 导出设置

- 默认导出位置：与原叶子文件夹 **同级** 的新文件夹，命名 `原名 (lkj机翻)`
- 全局配置支持自定义命名前缀与后缀，默认前缀空、后缀 ` (lkj机翻)`
- 导出目录与现有 `output/` 子目录模式二选一（向后兼容开关）

### 快捷启动脚本

- `scripts/start-open-webui.bat` / `.sh`：启动 open-webui（检测 docker / pip / uv 三种安装方式）并打开浏览器
- `scripts/start-manga-translator.bat` / `.sh`：启动本工具 web 工作台并自动打开浏览器到 `http://localhost:8000/`

### **BREAKING** Changes

- 首页 API `GET /api/projects` 响应新增 `tree: TreeNode[]` 字段；`projects: list[ProjectSummary]` 保留作扁平兼容（标记 deprecated，90 天后移除）
- `StartRequest.checkpoints: list[str]` 标记 deprecated，新增 `stage_switches: dict[str, StageSwitch]` 与 `pause_after: dict[str, bool]` 取代之；旧字段自动转换为新字段以保持兼容

## Impact

- **Affected specs**: `optimize-web-workbench-ux`（Phase 3，部分场景被本期取代）
- **Affected code**:
  - `manga_translator/web/routes/projects.py` — 项目列表返回结构改造 + 批量启动 + 检索 + 重提取端点
  - `manga_translator/web/routes/pages.py` — 首页渲染目录树
  - `manga_translator/web/routes/config.py` — 新增导出配置读写端点
  - `manga_translator/web/routes/blocks.py` — reembed 扩展接受 font_path / embed_bbox
  - `manga_translator/web/static/app.js` — 首页 UI 重写（目录树组件）+ 项目详情阶段开关面板 + 嵌字预览块级调整
  - `manga_translator/web/static/style.css` — 目录树、多选、批量工具栏样式
  - `manga_translator/web/templates/index.html` — 目录树容器与检索框
  - `manga_translator/web/templates/project.html` — 阶段开关面板
  - `manga_translator/web/templates/settings.html` — 导出命名前后缀字段
  - `manga_translator/web/schemas.py` — 新增 TreeNode / StageSwitch / ExportConfig / BatchStartRequest schemas
  - `manga_translator/pipeline/runner.py` — 支持 stage_switches 与 pause_after 参数
  - `manga_translator/pipeline/extract.py` — 新增 `reextract_image()` 函数
  - `manga_translator/pipeline/embed.py` — 块级 font_path 与 embed_bbox 参数
  - `manga_translator/config.py` — 新增导出命名前后缀配置
  - `manga_translator/storage/project_store.py` — 导出目录命名函数 `export_dir()`
  - `manga_translator/web/tasks.py` — 新增 BatchTaskManager
  - 新增 `scripts/start-open-webui.bat` / `.sh` / `start-manga-translator.bat` / `.sh`

## ADDED Requirements

### Requirement: 嵌套目录树展示

系统 SHALL 在首页以可折叠目录树形式展示漫画库根目录下的所有文件夹，保留原始目录层级。

#### Scenario: 单层漫画库

- **WHEN** 用户根目录为 `E:\manga\` 且其下有 `火影忍者\第01话\`、`火影忍者\第02话\`、`海贼王\第01话\`
- **THEN** 目录树展示为 `火影忍者` 与 `海贼王` 两个父节点
- **AND** `火影忍者` 展开后显示 `第01话` 与 `第02话` 叶子节点
- **AND** 叶子节点旁显示页数（如 `第01话 (4P)`）

#### Scenario: 折叠状态记忆

- **WHEN** 用户折叠了某父目录后刷新页面
- **THEN** 该父目录保持折叠状态（持久化到 `localStorage`）

#### Scenario: 空目录过滤

- **WHEN** 某父目录下无任何含图片的叶子文件夹
- **THEN** 该父目录不显示在树中

### Requirement: 叶子文件夹页数显示

系统 SHALL 在叶子文件夹卡片与目录树节点旁显示该项目的图片总数，格式为 `NP`（N 为图片数）。

#### Scenario: 已提取项目

- **WHEN** 项目已运行过提取阶段，`project.json` 中 `images` 长度为 4
- **THEN** 显示 `4P`

#### Scenario: 未提取项目

- **WHEN** 项目未运行过提取，需扫描叶子文件夹内图片文件
- **THEN** 实时统计 `.jpg/.jpeg/.png/.webp/.bmp` 文件数并显示 `NP`

### Requirement: 批量多选与父目录传染

系统 SHALL 支持目录树节点的复选框多选，父节点勾选自动传染所有子叶子节点。

#### Scenario: 勾选父目录

- **WHEN** 用户勾选 `火影忍者` 父节点
- **THEN** `火影忍者` 下所有叶子文件夹（`第01话`、`第02话`...）均被勾选
- **AND** 顶部批量工具栏显示「已选 N 项」

#### Scenario: 部分勾选子节点

- **WHEN** 用户在 `火影忍者` 下勾选 1 个叶子，另一个未勾选
- **THEN** `火影忍者` 父节点显示半选状态（`indeterminate`）

#### Scenario: Shift 范围多选

- **WHEN** 用户点击节点 A 后按住 `Shift` 点击节点 B
- **THEN** A 与 B 之间的所有同级节点被勾选

### Requirement: 检索过滤

系统 SHALL 在首页顶部提供检索框，按文件夹名模糊匹配过滤目录树。

#### Scenario: 模糊匹配

- **WHEN** 用户输入「火影」
- **THEN** 目录树仅显示名称包含「火影」的节点及其父路径
- **AND** 匹配的节点自动展开

#### Scenario: 清空检索

- **WHEN** 用户清空检索框
- **THEN** 目录树恢复完整展示

### Requirement: 批量流水线启动

系统 SHALL 支持对多选的叶子文件夹批量启动流水线，显示批量进度总览。

#### Scenario: 批量启动提取

- **WHEN** 用户选中 3 个未提取的叶子文件夹后点击「批量提取」
- **THEN** 后端 `BatchTaskManager` 排队执行 3 个任务（并发数受 `max_workers` 限制）
- **AND** 顶部显示「批量进度：1/3 完成」总览

#### Scenario: 单个失败不阻塞其他

- **WHEN** 批量任务中第 2 个因 OCR 错误失败
- **THEN** 第 3 个任务仍继续执行
- **AND** 失败任务在总览中标红显示

### Requirement: 阶段开关

系统 SHALL 在项目详情页与全局配置中提供 4 个阶段开关，用户可独立启用/禁用 `extract` / `translate` / `embed` / `export`。

#### Scenario: 仅运行提取

- **WHEN** 用户仅勾选 `extract`，关闭其他三个开关
- **THEN** 流水线在提取完成后停止，状态变为 `awaiting_next_stage`
- **AND** 不调用翻译/嵌字/导出

#### Scenario: 跳过翻译

- **WHEN** 用户已提取并勾选 `embed`，关闭 `translate`
- **THEN** 翻译阶段被跳过，`block.translation` 保留为空
- **AND** 嵌字阶段遇到 `translation` 为空的块时跳过该块（不擦除不嵌字），仅处理已有译文的块
- **AND** 用户可在块表手动填写译文后再触发嵌字

### Requirement: 阶段后暂停校对

系统 SHALL 为每个阶段提供独立的「暂停人工校正」开关。

#### Scenario: 提取后暂停

- **WHEN** 用户开启 `extract` 后的「暂停校对」开关
- **THEN** 提取完成后状态变为 `awaiting_extract_review`，等待用户校对后手动触发下一阶段

#### Scenario: 全部不暂停

- **WHEN** 用户关闭所有「暂停校对」开关
- **THEN** 流水线从提取一路跑到导出，不停顿

### Requirement: 提取阶段重做

系统 SHALL 支持修改 bbox 后重新提取单张图片，以及批量修改完后重新提取所有图片。

#### Scenario: 单张重提取

- **WHEN** 用户在 bbox 编辑器中调整某张图的 bbox 后点击「重新提取此图」
- **THEN** 后端对该张图重新执行检测 + OCR，保留其他图的提取结果
- **AND** 该图相关的旧 blocks 被新 blocks 替换

#### Scenario: 全部重提取

- **WHEN** 用户在批量修改完所有 bbox 后点击「重新提取所有」
- **THEN** 后端对项目内所有图重新执行检测 + OCR

### Requirement: 嵌字阶段块级调整

系统 SHALL 在嵌字校对阶段支持调整单块的位置、大小、字体。

#### Scenario: 调整位置

- **WHEN** 用户在嵌字预览中拖拽某块译文到新位置
- **THEN** 译文渲染到新位置，保存到 `block.embed_bbox`

#### Scenario: 调整字体

- **WHEN** 用户为某块选择不同字体
- **THEN** 该块使用新字体重新渲染，不影响其他块

#### Scenario: 字体形变（本期跳过）

- **WHEN** 用户尝试拖拽字体进行形变
- **THEN** UI 不提供此功能（隐藏或标注「未来版本支持」）

### Requirement: 导出目录命名

系统 SHALL 默认将嵌字后图片导出到与原叶子文件夹同级的新文件夹，命名 `原名 (lkj机翻)`。

#### Scenario: 默认命名

- **WHEN** 原叶子文件夹为 `E:\manga\火影忍者\第01话\`
- **THEN** 导出目录为 `E:\manga\火影忍者\第01话 (lkj机翻)\`

#### Scenario: 自定义前后缀

- **WHEN** 用户配置前缀 `[汉化]`、后缀 `-v2`
- **THEN** 导出目录为 `E:\manga\火影忍者\[汉化]第01话-v2\`

#### Scenario: 向后兼容

- **WHEN** 用户在设置中开启「使用原 output/ 子目录模式」
- **THEN** 导出目录为 `E:\manga\火影忍者\第01话\output\`（1.0 行为）

### Requirement: 快捷启动脚本

系统 SHALL 提供 Windows 与 POSIX 两个平台的快捷启动脚本。

#### Scenario: 启动本工具

- **WHEN** 用户双击 `start-manga-translator.bat`
- **THEN** 启动 `manga-translator web` 并自动打开默认浏览器到 `http://localhost:8000/`

#### Scenario: 启动 open-webui

- **WHEN** 用户双击 `start-open-webui.bat`
- **THEN** 检测 open-webui 是否已安装（docker / pip / uv 三种方式依次探测）
- **AND** 启动 open-webui 服务并打开浏览器到 `http://localhost:8080/`

#### Scenario: open-webui 未安装

- **WHEN** 检测不到 open-webui
- **THEN** 脚本输出安装提示（`pip install open-webui` 或 `docker run -d -p 3000:8080 ...`）并退出

## MODIFIED Requirements

### Requirement: 项目列表 API

（原：返回扁平 `projects` 列表）

系统 SHALL 同时返回 `tree`（嵌套目录树）与 `projects`（扁平列表，deprecated）。

#### Scenario: 默认返回树

- **WHEN** 调用 `GET /api/projects`
- **THEN** 响应包含 `tree: TreeNode[]` 与 `projects: ProjectSummary[]`（扁平兼容）

#### Scenario: 检索参数

- **WHEN** 调用 `GET /api/projects?q=火影`
- **THEN** `tree` 与 `projects` 均按 `q` 模糊过滤

### Requirement: 流水线启动请求

（原：`checkpoints: list[str]`）

系统 SHALL 接受 `stage_switches: dict[str, StageSwitch]` 与 `pause_after: dict[str, bool]`，同时保留 `checkpoints` 向后兼容。

#### Scenario: 旧客户端使用 checkpoints

- **WHEN** 请求体仅包含 `checkpoints: ["review"]`
- **THEN** 后端自动转换为 `pause_after: {"review": true}`
- **AND** 4 个阶段开关默认全开

## REMOVED Requirements

### Requirement: 扁平项目卡片列表

**Reason**: 1.1 版本改为目录树展示，扁平卡片不再作为主入口
**Migration**: 前端不再渲染 `<div class="project-grid">`，改为 `<div class="project-tree">`。后端 `projects` 字段保留 90 天兼容期供第三方客户端迁移。
