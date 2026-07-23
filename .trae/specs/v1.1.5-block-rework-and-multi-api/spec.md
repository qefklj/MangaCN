# v1.1.5 文字块重建与多翻译后端 Spec

## Why

v1.1.3 引入的画框创建文字块功能存在 bug（创建块实际未成功），且现有交互方式不够直观。同时，翻译后端仅支持 Ollama 限制了用户的模型选择，需要扩展为支持主流 API 提供商的多后端架构。此外，导出质量和颜色一致性也需要优化。

## What Changes

### 1. 新建文字块方式重构
- **BREAKING**：移除画框创建块的交互方式，改为右键菜单 → 新建文字块 → 弹窗输入编号
- 编号默认顺延（如当前最大编号为 008，默认 009；若用户输入 005，则原 005 及后续块编号 +1）
- 在点击位置生成默认大小（≥100px²）文字块，用户后续可拖拽调整大小、选择 OCR 方式

### 2. 文字块列表顶部新增批量操作按钮
- 「全部重新 OCR」：对该图片所有文字块触发重新 OCR 识别
- 「全部重新翻译」：单独翻译该张图片上的所有文字块内容

### 3. 多翻译后端支持
- 新增 DeepSeek、Qwen（通义千问）、GPT（OpenAI）、Kimi（月之暗面）API 接入
- 翻译后端可配置化切换（Ollama 保留作为本地选项）
- 统一的 Translator 接口，各后端实现适配器

### 4. 文字颜色统一
- 嵌字时从原图文字块区域提取原始文字颜色（主色调）
- 译后文字使用相同颜色渲染，保持视觉一致性

### 5. 无损导出
- PNG 图片导出时使用无损模式（`optimize=True` 但不做有损压缩）
- 其他格式（JPEG/WebP）尽量使用高质量/无损设置
- 默认 `optimizer` 模式改为 `lossless`（仅 PNG 走 oxipng 无损压缩，JPEG/WebP 跳过压缩）
- 用户后续自行压缩

## Impact

- Affected specs: v1.1.3-review-ui-and-block-mgmt（文字块创建交互变更）
- Affected code: `web/static/app.js`（ReviewLayout 右键菜单、批量按钮）、`web/templates/project.html`（新建块弹窗、批量按钮）、`web/routes/blocks.py`（块 ID 重排逻辑）、`web/routes/projects.py`（批量 OCR/翻译端点）、`core/translator.py`（多后端适配器）、`config.py`（API 配置字段）、`web/templates/settings.html`（API 设置 UI）、`pipeline/embed.py`（颜色提取 + 无损导出）、`core/image_optimizer.py`（默认模式变更）

## ADDED Requirements

### Requirement: 右键菜单新建文字块
系统 SHALL 在图片校正界面的 canvas 上提供右键菜单，包含「新建文字块」选项。

#### Scenario: 右键新建文字块成功
- **GIVEN** 用户在校正界面查看某张图片
- **WHEN** 用户在图片上右键点击 → 选择「新建文字块」
- **THEN** 弹出对话框，标题为「新建文字块」，包含编号输入框（默认值为当前最大编号 +1，三位数补零如 009）
- **AND** 对话框显示「确定」和「取消」按钮

#### Scenario: 编号顺延
- **GIVEN** 当前图片已有文字块编号 001-008
- **WHEN** 用户右键新建文字块，默认编号显示为 009
- **AND** 用户点击「确定」
- **THEN** 在该位置创建 bbox 为默认大小 100×100 的文字块，编号为 009

#### Scenario: 编号插入重排
- **GIVEN** 当前图片已有文字块编号 001-008
- **WHEN** 用户右键新建文字块，将编号改为 005，点击「确定」
- **THEN** 原 005 块编号变为 006，006 变为 007，...，008 变为 009
- **AND** 新块以编号 005 创建，默认大小 100×100，位置在右键点击处

#### Scenario: 创建块后在列表中自动显示
- **GIVEN** 新建文字块成功
- **THEN** 右侧文字块列表自动刷新，新块出现在列表中
- **AND** canvas 上显示新块的 bbox 矩形框

### Requirement: 批量重新 OCR
系统 SHALL 在文字块列表右上角提供「全部重新 OCR」按钮，对该图片的所有文字块触发重新 OCR 识别。

#### Scenario: 全部重新 OCR 成功
- **GIVEN** 当前图片有多个文字块
- **WHEN** 用户点击「全部重新 OCR」按钮
- **THEN** 系统对该图片上所有文字块依次调用 OCR 重新识别
- **AND** 识别完成后刷新文字块列表，显示更新后的文字内容
- **AND** 显示 toast 提示「已重新 OCR N 个文字块」

#### Scenario: 无文字块时点击
- **GIVEN** 当前图片无文字块
- **WHEN** 用户点击「全部重新 OCR」
- **THEN** 显示 toast 提示「当前图片无文字块」

### Requirement: 批量重新翻译
系统 SHALL 在文字块列表右上角提供「全部重新翻译」按钮，单独翻译该张图片上的所有文字块。

#### Scenario: 全部重新翻译成功
- **GIVEN** 当前图片有多个已 OCR 的文字块
- **WHEN** 用户点击「全部重新翻译」按钮
- **THEN** 系统调用当前配置的翻译后端，翻译该图片上所有文字块
- **AND** 翻译完成后刷新文字块列表，显示更新后的译文
- **AND** 显示 toast 提示「已重新翻译 N 个文字块」

#### Scenario: 无文字块时点击
- **GIVEN** 当前图片无文字块
- **WHEN** 用户点击「全部重新翻译」
- **THEN** 显示 toast 提示「当前图片无文字块」

### Requirement: 多翻译后端
系统 SHALL 支持配置和切换多种翻译后端，包括 Ollama（本地）、DeepSeek API、Qwen API、OpenAI API、Kimi API。

#### Scenario: 翻译后端配置
- **GIVEN** 用户在设置页面
- **WHEN** 用户选择翻译后端为「DeepSeek」
- **AND** 填写 API Key、模型名称（如 deepseek-chat）
- **AND** 点击保存
- **THEN** 后续翻译请求使用 DeepSeek API

#### Scenario: 翻译后端切换
- **GIVEN** 当前翻译后端为 Ollama
- **WHEN** 用户在设置页面切换为「GPT」
- **AND** 填写 API Key、Base URL、模型名称
- **AND** 点击保存
- **THEN** 后续翻译请求使用 OpenAI 兼容 API

#### Scenario: API 连接测试
- **GIVEN** 用户填写了 API 配置
- **WHEN** 用户点击「测试连接」
- **THEN** 系统向该 API 发送一个简短的测试请求
- **AND** 显示测试结果（成功/失败及原因）

### Requirement: 文字颜色统一
系统 SHALL 在嵌字时从原图文字块区域提取原始文字的主色调，并将译后文字以相同颜色渲染。

#### Scenario: 提取文字颜色并渲染
- **GIVEN** 一个文字块有 bbox 区域，原图该区域文字为黑色
- **WHEN** 嵌字阶段渲染该块的译文
- **THEN** 译文颜色与原图文字颜色一致（黑色）
- **AND** 如果提取失败，回退为默认黑色

#### Scenario: 多色场景
- **GIVEN** 原图某文字块区域文字为红色
- **WHEN** 嵌字阶段渲染该块的译文
- **THEN** 译文颜色为红色

### Requirement: 无损导出
系统 SHALL 在导出图片时使用无损或最高质量设置。

#### Scenario: PNG 无损导出
- **GIVEN** 输出格式为 PNG
- **WHEN** 嵌字阶段保存图片
- **THEN** 使用 `image.save(path, "PNG", optimize=True)` 无损保存
- **AND** 不经过有损压缩工具（pngquant）

#### Scenario: JPEG 高质量导出
- **GIVEN** 输出格式为 JPEG
- **WHEN** 嵌字阶段保存图片
- **THEN** 使用 `quality=100`（最高质量）保存
- **AND** 不经过 jpegoptim 压缩

#### Scenario: 默认优化器模式变更
- **GIVEN** 配置中 optimizer 为默认值
- **WHEN** 系统加载配置
- **THEN** optimizer 默认值为 `lossless`（而非 `auto`）
- **AND** lossless 模式下 PNG 仅走 oxipng 无损压缩，JPEG/WebP 跳过压缩

## MODIFIED Requirements

### Requirement: 文字块创建（原 v1.1.3 画框创建）
**原行为**：拖动鼠标画框（≥100px²）→ 弹出 OCR 选择框 → 创建块
**新行为**：右键图片 → 选择「新建文字块」→ 弹出编号输入框 → 创建默认大小块

## REMOVED Requirements

### Requirement: 画框创建文字块交互
**Reason**：交互方式不直观，且存在创建失败的 bug。改为右键菜单方式更符合用户操作习惯。
**Migration**：无。画框创建功能原本就未稳定工作。