# V1.16.1 Bug 修复 Spec

## Why
多项前端/后端 bug 影响日常使用：进入项目弹保存错误、导出 output/ 导致项目消失、阶段开关不记忆、项目列表刷新失效。

## What Changes
- 移除 output/ 导出模式，改为 inline 模式（原图同目录加 `_cn` 后缀）
- 叶子文件夹检测：`output/` 或 `.manga_translator/` 存在时不再使父目录失去叶子资格
- 阶段开关：每次打开默认全开，本次会话内对每个项目分别记忆（不持久化到 project.json）
- 修复"保存失败，项目不存在"：PATCH 端点对不存在的项目自动创建空 project.json
- 首页新增手动刷新按钮
- 项目页返回首页时强制刷新项目树
- 移除旧版 output/ 导出相关代码和配置

## Impact
- Affected code: `embed.py`, `project_store.py`, `projects.py`, `tasks.py`, `app.js`, `project.html`, `style.css`, `config.py`, `pages.py`
- **BREAKING**: 移除 output/ 导出模式，旧输出目录中的文件不再可见

---

## ADDED Requirements

### Requirement: Inline 导出模式
系统 SHALL 将嵌字结果保存到原图同目录，文件名加 `_cn` 后缀。

#### Scenario: 单张图片嵌字
- **GIVEN** 项目图片 `page_001.jpg` 已完成翻译
- **WHEN** 嵌字阶段执行
- **THEN** 输出文件为 `page_001_cn.jpg`，位于原图同目录

#### Scenario: 文件名含数字后缀
- **GIVEN** 图片名为 `image_01.png`
- **WHEN** 嵌字阶段执行
- **THEN** 输出文件为 `image_01_cn.png`

### Requirement: 叶子文件夹检测增强
系统 SHALL 在 `build_project_tree` 中将仅含 `output/` 或 `.manga_translator/` 子目录的文件夹视为叶子项目。

#### Scenario: 项目有 output/ 子目录
- **GIVEN** 文件夹 `ch1/` 包含 `page_001.jpg`、`output/`、`.manga_translator/`
- **WHEN** 构建项目树
- **THEN** `ch1` 被识别为叶子项目，`output/` 和 `.manga_translator/` 不进入树

#### Scenario: 项目有真实子目录
- **GIVEN** 文件夹 `series/` 包含 `ch1/`（有图片）、`output/`
- **WHEN** 构建项目树
- **THEN** `series` 被识别为分支节点，`ch1` 为叶子

### Requirement: 阶段开关会话记忆
系统 SHALL 在每次打开项目时默认阶段开关全部启用，用户在本次会话内的切换仅在内存中保留。

#### Scenario: 首次进入项目
- **GIVEN** 用户打开项目详情页
- **WHEN** 页面加载完成
- **THEN** 四个阶段开关（提取/翻译/嵌字/导出）全部启用

#### Scenario: 同会话内切换后重进
- **GIVEN** 用户在项目中关闭了"翻译"开关
- **WHEN** 用户返回首页再重新进入同一项目
- **THEN** 阶段开关恢复默认全部启用（不记忆上次设置）

### Requirement: 项目不存在时自动创建
系统 SHALL 在 PATCH `/api/projects/{leaf}/stage-switches` 时，若项目不存在则自动创建空 project.json。

#### Scenario: 首次进入项目切换开关
- **GIVEN** 项目文件夹存在但无 project.json
- **WHEN** 用户切换阶段开关
- **THEN** 系统自动创建 project.json 并保存开关，不再返回 404

### Requirement: 首页手动刷新按钮
系统 SHALL 在首页项目列表上方提供手动刷新按钮，点击后重新加载项目树。

#### Scenario: 点击刷新按钮
- **GIVEN** 用户在首页
- **WHEN** 点击刷新按钮
- **THEN** 项目树重新加载，显示最新状态

### Requirement: 返回首页时刷新项目树
系统 SHALL 在用户从项目详情页返回首页时强制刷新项目树。

#### Scenario: 从项目页返回
- **GIVEN** 用户在项目详情页
- **WHEN** 点击导航栏"首页"或浏览器后退
- **THEN** 首页项目树自动刷新

---

## REMOVED Requirements

### Requirement: output/ 导出模式
**Reason**: 用户反馈 output/ 目录导致项目从列表消失，且 inline 模式更直观。
**Migration**: 旧 output/ 目录中的文件保留在磁盘上，但不再被项目树识别。用户可手动清理。