# v1.1.3 校正界面优化与块增删管理 Spec

## Why

v1.1.2 完成多根目录管理与 UX 修复后，校正界面仍是 v1.0 时期的「缩略图网格 + 全量块表」扁平结构，存在三个核心痛点：

1. **图片太小看不清**：缩略图固定 200px 宽，文字块细节不可见，用户无法在校正界面直接看清 OCR 区域与译文位置关系。
2. **图与表无联动**：点击图中文字块不会高亮对应 OCR 框，点击表中块也不会反向高亮原图位置，用户需在脑中建立映射关系，效率低。
3. **无法增删文字块**：OCR 漏检或误检时用户只能整体重提取，无法在校正阶段直接画框添加新块或删除错误块，限制校对灵活性。

## What Changes

- **新增**：校正界面「左侧大图 + 右侧块表」分屏布局，替换现有缩略图网格
- **新增**：上半区缩略图条带（单页 10 张，可输入设置单页数量），点击切换左侧大图
- **新增**：图中文字块与右侧块表行的双向高亮联动（点击任一方高亮对方）
- **新增**：后端「添加块」「删除块」端点（POST/DELETE `/api/projects/{leaf}/blocks`）
- **新增**：校正大图上可拖拽画框创建新块，画完框后可拖动调整位置
- **新增**：新块支持「自动 OCR」（调用 manga-ocr）与「手动输入」两种方式，用户选择
- **新增**：右侧块表每行加红色删除按钮，所有暂停阶段（awaiting_extract_review / awaiting_review / awaiting_embed_review）都启用增删
- **修改**：`Project` 模型新增 `add_block()` / `remove_block()` 方法
- **修改**：`blocks-table` 删除按钮列，块表保留现有编辑能力
- **保留**：现有 bbox 编辑器（BboxEditor）、OCR 校对模式（OcrReview）、嵌字调整器（EmbedAdjuster）、重新提取按钮、阶段开关面板均不变

## Impact

- Affected specs: v1.1.2-root-mgr-and-ux-fixes（校正继续按钮在新布局下仍需工作）
- Affected code:
  - 后端：`manga_translator/models/project.py`（add/remove 方法）、`manga_translator/web/routes/blocks.py`（POST/DELETE 端点）、`manga_translator/web/schemas.py`（CreateBlockRequest）
  - 前端：`manga_translator/web/templates/project.html`（校正界面重构）、`manga_translator/web/static/app.js`（ReviewLayout class / 画框 / 联动高亮）、`manga_translator/web/static/style.css`（分屏布局样式）

## ADDED Requirements

### Requirement: 校正界面分屏布局

系统 SHALL 提供校正界面「左侧大图 + 右侧块表」分屏布局，替换现有缩略图网格 + 全量块表。

#### Scenario: 进入校正界面
- **WHEN** 用户进入项目详情页
- **THEN** 上半区显示当前页缩略图条带（默认 10 张/页，可通过输入框修改为 5/20/50）
- **AND** 左侧主区域显示当前选中缩略图的放大图（占满可用宽度，保留原宽高比）
- **AND** 右侧固定宽度 480px 显示该图的所有块（OCR 文字框 + 译文框，每块一行可折叠）
- **AND** 底部显示分页控件（上一页 / 下一页 / 当前页码）

#### Scenario: 切换当前大图
- **WHEN** 用户点击上半区某个缩略图
- **THEN** 左侧大图切换为该图
- **AND** 右侧块表切换为该图的所有块
- **AND** URL 不变（不触发页面跳转，纯前端切换）

#### Scenario: 修改单页显示数量
- **WHEN** 用户在缩略图条带右上角输入框输入新数值（5/10/20/50）并回车
- **THEN** 缩略图条带按新数量重新分页
- **AND** 当前选中图的页码自动跳转到包含该图的页

### Requirement: 图块双向联动高亮

系统 SHALL 支持点击图中文字块或右侧块表行任一方时，高亮对方。

#### Scenario: 点击图中块高亮表中行
- **WHEN** 用户点击左侧大图中的某个文字块（红色矩形区域）
- **THEN** 该块在图中显示蓝色高亮边框（其他块保持红色）
- **AND** 右侧块表自动滚动到对应行并添加黄色背景高亮
- **AND** 该块 ID 显示在大图顶部信息栏

#### Scenario: 点击表中行高亮图中块
- **WHEN** 用户点击右侧块表某一行（非编辑区）
- **THEN** 该行添加黄色背景高亮（其他行移除高亮）
- **AND** 左侧大图中对应文字块显示蓝色高亮边框（其他块保持红色）
- **AND** 大图自动滚动到该块位置（如有滚动条）

#### Scenario: 取消高亮
- **WHEN** 用户点击大图空白区域（非块内）
- **THEN** 所有块恢复红色边框
- **AND** 右侧块表所有行移除黄色背景

### Requirement: 添加新块端点

系统 SHALL 提供 `POST /api/projects/{leaf}/blocks` 端点创建新文字块。

#### Scenario: 创建块成功
- **WHEN** 客户端 POST 请求 `/api/projects/{leaf}/blocks`，body 含 `image_path`、`bbox: [x1,y1,x2,y2]`、可选 `text`、可选 `orientation`
- **THEN** 系统在指定图片上创建新 TextBlock
- **AND** 自动生成 block_id（格式 `blk_{img_idx:03d}_{new_block_idx:03d}`，new_block_idx 为该图现有最大 block_idx + 1）
- **AND** 新块 status="extracted"，translation=null
- **AND** 持久化到 project.json
- **AND** 返回 201 Created + 完整 BlockResponse

#### Scenario: 项目不存在
- **WHEN** leaf 对应项目不存在（无 project.json）
- **THEN** 返回 404 Not Found

#### Scenario: 任务运行中
- **WHEN** 该 leaf 有 running 任务
- **THEN** 返回 409 Conflict + "任务运行中，无法修改块"

#### Scenario: bbox 非法
- **WHEN** bbox 不满足 `x2 > x1+10` 或 `y2 > y1+10` 或超出图片边界
- **THEN** 返回 422 Unprocessable Entity + 错误详情

### Requirement: 删除块端点

系统 SHALL 提供 `DELETE /api/projects/{leaf}/blocks/{block_id}` 端点删除文字块。

#### Scenario: 删除块成功
- **WHEN** 客户端 DELETE 请求 `/api/projects/{leaf}/blocks/{block_id}`
- **THEN** 系统从对应图片的 blocks 列表中移除该块
- **AND** 持久化到 project.json
- **AND** 返回 204 No Content

#### Scenario: 块不存在
- **WHEN** block_id 在项目中不存在
- **THEN** 返回 404 Not Found

#### Scenario: 任务运行中
- **WHEN** 该 leaf 有 running 任务
- **THEN** 返回 409 Conflict

### Requirement: 拖拽画框创建新块

系统 SHALL 在校正大图上支持拖拽空白区域画框创建新块。

#### Scenario: 画新框
- **WHEN** 用户在左侧大图空白处（非现有块内）按下鼠标左键并拖拽
- **THEN** 实时显示虚线矩形跟随鼠标
- **AND** 松开鼠标时若矩形面积 ≥ 100 平方像素则弹出「创建新块」确认框
- **AND** 确认框含两个按钮：「自动 OCR」（调用 manga-ocr）与「手动输入」（弹出文本输入框）

#### Scenario: 自动 OCR 创建
- **WHEN** 用户在确认框点击「自动 OCR」
- **THEN** 调用 `POST /api/projects/{leaf}/blocks` 创建块
- **AND** 立即调用 `POST /api/projects/{leaf}/blocks/{new_block_id}/reocr` 对该区域做 OCR
- **AND** 新块出现在右侧块表，text 字段填充 OCR 结果

#### Scenario: 手动输入创建
- **WHEN** 用户在确认框点击「手动输入」
- **THEN** 弹出文本输入框（支持多行）
- **AND** 用户输入文字后回车或点击「确定」
- **AND** 调用 `POST /api/projects/{leaf}/blocks` 创建块（body 含 text 字段）

#### Scenario: 取消画框
- **WHEN** 用户在确认框点击「取消」或按 ESC
- **THEN** 虚线矩形消失，不创建块

### Requirement: 画框可拖动调整位置

系统 SHALL 支持创建新块后拖动调整其位置，且已有块也可拖动。

#### Scenario: 拖动已有块
- **WHEN** 用户在左侧大图某个已有块内部按下鼠标左键并拖拽（不触发画新框）
- **THEN** 该块矩形跟随鼠标移动
- **AND** 松开鼠标时若位置变化，调用 `PATCH /api/projects/{leaf}/blocks/{block_id}` with `{bbox: newBbox}` 持久化
- **AND** 右侧块表对应行不重载（仅 bbox 变化，文字不变）

#### Scenario: 拖动新建块
- **WHEN** 用户刚画完新块（自动 OCR 或手动输入完成后），块仍在编辑态
- **THEN** 用户可立即拖动该块调整位置
- **AND** 松开鼠标时持久化新 bbox

### Requirement: 所有暂停阶段允许增删块

系统 SHALL 在所有暂停阶段（awaiting_extract_review / awaiting_review / awaiting_embed_review）允许用户添加或删除文字块。

#### Scenario: 各暂停阶段增删
- **WHEN** 项目 stage 为 awaiting_extract_review / awaiting_review / awaiting_embed_review 之一
- **THEN** 右侧块表每行显示红色「删除」按钮
- **AND** 左侧大图允许画框创建新块
- **AND** 增删操作调用对应端点，不限制阶段

#### Scenario: 运行中禁用增删
- **WHEN** 项目有 running 任务（task_status="running"）
- **THEN** 删除按钮 disabled
- **AND** 大图禁止画框（鼠标光标变为 not-allowed）

#### Scenario: 增删后状态保持
- **WHEN** 用户在 awaiting_review 阶段删除某块
- **THEN** project.stage 保持 awaiting_review 不变
- **AND** 用户继续点击「校正继续」按钮可正常进入下一阶段

## MODIFIED Requirements

### Requirement: Project 模型

`Project` 类新增 `add_block(image_path, bbox, text=None, orientation="horizontal") -> TextBlock` 与 `remove_block(block_id) -> bool` 方法。

`add_block` 自动生成 block_id（格式 `blk_{img_idx:03d}_{new_block_idx:03d}`），追加到对应 ImageRecord.blocks 末尾。

`remove_block` 从对应 ImageRecord.blocks 列表移除，返回是否找到并移除。块不存在返回 False，调用方负责抛 404。

## REMOVED Requirements

### Requirement: 缩略图网格 + 全量块表扁平布局

**Reason**: 替换为分屏布局，提供更好的图块联动体验
**Migration**: 现有 `.image-grid` 与全量 `table.blocks-table` HTML 结构移除；现有块编辑（PATCH /reocr /reembed）端点保留不变；现有 BboxEditor / OcrReview / EmbedAdjuster modal 保留不变，可通过新界面的按钮入口打开
