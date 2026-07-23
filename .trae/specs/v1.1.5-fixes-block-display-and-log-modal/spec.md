# 创建块修复 + 日志弹窗 + Del 删除 + 回车确认 设计

日期：2026-07-22

## 背景

v1.1.5 实施后用户反馈：
1. 右键新建文字块确认后提示成功但实际不显示，需退出项目重进才能看到
2. 「查看完整日志」按钮跳转到独立页面，体验不连贯
3. 缺少键盘快捷删除文字块的操作
4. 弹窗需要回车快捷确认

## 改动 1：修复创建块后不显示

### 根因
`refreshProject()` 更新了全局 `window.projectImages`，但 ReviewLayout 的 `this.selectedImage` 仍指向旧引用，`renderSidebar()` 读取 `this.selectedImage.blocks` 拿到旧数据，新块不显示。

### 修复方案
创建块 / 批量 OCR / 批量翻译成功后，从 `window.projectImages` 重新同步：
1. 保存当前 `selectedImage.path`
2. `this.images = window.projectImages`
3. 按 path 重新查找 `this.selectedImage`，找不到则回退到 `this.images[0]`

### 影响文件
- `manga_translator/web/static/app.js`：`_showCreateBlockModal` 确认回调、`batchReocr`、`batchRetranslate`

## 改动 2：「查看完整日志」改为页内弹窗

### 后端
新增 `GET /api/projects/{leaf}/logs` 返回 JSON `{leaf, lines: [...]}`，复用 `log_path()` 读取最近 200 行。

### 前端
- `project.html`：`<a>` 改为 `<button id="view-logs-btn">`，新增 `#logs-modal`
- `app.js`：点击按钮 fetch API，在 modal 内以 monospace 字体显示日志行，支持滚动
- `style.css`：`#logs-modal` 样式
- 移除 `logs.html` 模板和 `pages.py` 的 `project_logs` 路由

### 影响文件
- `manga_translator/web/routes/projects.py`
- `manga_translator/web/templates/project.html`
- `manga_translator/web/static/app.js`
- `manga_translator/web/static/style.css`

## 改动 3：Del 键删除选中块

ReviewLayout 监听 `document keydown Delete`：
- 当 `selectedBlockId` 存在且焦点不在 textarea / input 时触发
- 复用现有 `delBtn` 的删除逻辑（confirm + DELETE 端点 + 本地移除 + 重绘）

### 影响文件
- `manga_translator/web/static/app.js`

## 改动 4：回车确认弹窗

`create-block-modal` 已有回车确认（`app.js:4003`）。无需额外改动，确认即可。

## 测试计划
- 新增测试：日志 API 端点返回正确行数、创建块后 selectedImage 同步、Del 键删除触发
- 全量回归测试确保无回归
