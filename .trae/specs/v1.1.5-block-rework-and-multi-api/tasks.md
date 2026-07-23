# Tasks

## Task 1: 右键菜单新建文字块（前端）
- [x] 1.1 在 `app.js` ReviewLayout 中监听 canvas 的 `contextmenu` 事件，阻止浏览器默认右键菜单，显示自定义右键菜单（含「新建文字块」选项）
- [x] 1.2 在 `project.html` 中添加新建文字块弹窗（`#create-block-modal` 改造），包含编号输入框（默认值从当前图片已有块的最大编号 +1 计算，三位数补零）
- [x] 1.3 在 `app.js` 中实现编号插入重排逻辑：若用户输入已有编号，后端负责将该编号及后续块全部 +1
- [x] 1.4 在 `app.js` 中实现 `POST /api/projects/{leaf}/blocks` 调用，创建默认大小 100×100 的文字块，位置在右键点击处
- [x] 1.5 移除旧的画框创建交互代码（`_showCreateBlockModal`、`pendingBbox`、`_bindCanvasMouseEvents` 中的画框逻辑），保留拖拽调整块的功能

## Task 2: 右键菜单新建文字块（后端）
- [x] 2.1 在 `routes/blocks.py` 中修改 `POST /{leaf:path}/blocks` 端点，支持 `block_id` 参数：若新块 ID 与已有块冲突，将冲突块及后续块的 ID 全部 +1 重排
- [x] 2.2 在 `models/project.py` 中新增 `add_block_with_reorder` 方法，处理 ID 插入重排逻辑
- [x] 2.3 新增测试覆盖 ID 重排场景（纯新增、插入重排、编号超出范围）

## Task 3: 批量重新 OCR 与重新翻译（后端）
- [x] 3.1 在 `routes/projects.py` 中新增 `POST /{leaf:path}/reocr` 端点，对指定图片的所有文字块触发 OCR 重新识别
- [x] 3.2 在 `routes/projects.py` 中新增 `POST /{leaf:path}/retranslate` 端点，对指定图片的所有文字块触发重新翻译
- [x] 3.3 新增测试覆盖两个端点

## Task 4: 批量重新 OCR 与重新翻译（前端）
- [x] 4.1 在 `project.html` 文字块列表右上角添加「全部重新 OCR」和「全部重新翻译」两个按钮
- [x] 4.2 在 `app.js` 中绑定按钮事件，调用后端端点，完成后刷新列表和 canvas
- [x] 4.3 按钮在项目运行中（readonly 模式）时禁用

## Task 5: 多翻译后端架构
- [x] 5.1 在 `core/translator.py` 中定义 `TranslatorBackend` 抽象基类（或 Protocol），统一 `translate_batch` / `summarize` / `health_check` 接口
- [x] 5.2 将现有 `Translator` 类重命名为 `OllamaTranslator`，实现 `TranslatorBackend` 接口
- [x] 5.3 新增 `infrastructure/api_translators.py`（或 `core/translator.py` 内），实现 OpenAI 兼容 API 客户端（DeepSeek / Qwen / GPT / Kimi 共用 OpenAI 兼容接口）
- [x] 5.4 在 `config.py` 中新增翻译后端相关字段：`translator_backend`（ollama/deepseek/qwen/gpt/kimi）、`api_key`、`api_base_url`、`api_model`
- [x] 5.5 在 `web/routes/config.py` 中新增翻译后端配置的保存和测试连接端点
- [x] 5.6 在 `web/templates/settings.html` 中添加翻译后端选择下拉框和 API 配置表单
- [x] 5.7 新增测试覆盖多后端切换和 API 翻译

## Task 6: 文字颜色统一
- [x] 6.1 在 `core/text_renderer.py` 中新增 `_extract_text_color` 方法，从原图 bbox 区域提取文字主色调（排除背景色）
- [x] 6.2 修改 `TextRenderer.render` 方法，接受可选的 `text_color` 参数，传入颜色覆盖默认黑色
- [x] 6.3 在 `pipeline/embed.py` 中调用 `_extract_text_color` 提取颜色，传递给 `renderer.render`
- [x] 6.4 新增测试覆盖颜色提取（黑色文字、红色文字、提取失败回退）

## Task 7: 无损导出
- [x] 7.1 在 `config.py` 中将 `optimizer` 默认值从 `"auto"` 改为 `"lossless"`
- [x] 7.2 在 `pipeline/embed.py` 的 `_save_image` 中，JPEG 使用 `quality=100`、PNG 使用 `optimize=True`（无损）
- [x] 7.3 在 `core/image_optimizer.py` 中确保 `lossless` 模式下 PNG 仅走 oxipng（无损压缩），JPEG/WebP 跳过压缩
- [x] 7.4 新增测试覆盖无损导出行为

## Task 8: 文档与全量回归
- [x] 8.1 README.md 新增 `[1.1.5]` 版本历史条目
- [x] 8.2 运行全量测试，确保无回归
- [x] 8.3 web-workbench-guide.md 本次无需更新

# Task Dependencies
- Task 2 依赖 Task 1（前端确定请求格式后后端实现）
- Task 3 独立于 Task 1-2（可并行）
- Task 4 依赖 Task 3
- Task 5 独立于其他任务（可并行）
- Task 6 独立于其他任务（可并行）
- Task 7 独立于其他任务（可并行）
- Task 8 依赖所有前置任务完成