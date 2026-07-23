# V1.16.4 阶段开关持久化与状态显示修复 Spec

## Why

V1.16.1 将阶段开关改为会话级内存（`sessionStageSwitches`），导致：
- 返回项目列表再重进后，开关状态复原为默认全开
- 批量操作的阶段勾选状态同样未保存
- 项目详情页状态徽章直接显示英文（如 `awaiting_extract_review`）
- 重进项目后按钮状态不正确（应显示"校正继续"但没有）
- 嵌字结束后页面未正确刷新

## What Changes

- 阶段开关从会话级内存改为 `localStorage` 全局持久化，不按项目区分
- 批量操作勾选状态持久化到 `localStorage`
- 项目详情页初始化时根据真实 `task_status` 设置按钮状态
- 状态徽章通过 `STAGE_LABELS` 映射显示中文
- 修复嵌字结束后页面刷新逻辑

## Impact

- Affected code: `manga_translator/web/static/app.js`, `manga_translator/web/templates/project.html`, `manga_translator/web/templates/index.html`

## ADDED Requirements

### Requirement: 阶段开关全局持久化
系统 SHALL 将项目详情页的 7 个勾选状态保存到 `localStorage`，key 为 `stageSwitches`，不按项目区分。7 个勾选状态包括：
- 4 个阶段 enabled：extract / translate / embed / export
- 3 个 pause_after：extract / translate / embed（export 无 pause_after）

所有项目共用同一套开关配置。

#### Scenario: 用户切换阶段开关后重进
- **WHEN** 用户在项目 A 中取消勾选"翻译后暂停校对"
- **THEN** 该状态写入 `localStorage`
- **AND** 用户返回列表再进入项目 B 时，"翻译后暂停校对"也处于取消勾选状态

#### Scenario: 首次使用（无 localStorage）
- **WHEN** `localStorage` 中无 `stageSwitches` key
- **THEN** 使用 HTML 默认值（全 enabled，无 pause_after）

### Requirement: 批量操作勾选状态持久化
系统 SHALL 将项目列表页的 4 个批量阶段勾选框保存到 `localStorage`，key 为 `batchStageSwitches`。

#### Scenario: 用户修改批量勾选后重进
- **WHEN** 用户取消勾选"批量导出"
- **THEN** 该状态写入 `localStorage`
- **AND** 用户重进页面后"批量导出"仍处于取消勾选状态

### Requirement: 项目详情页初始化恢复按钮状态
系统 SHALL 在项目详情页加载时根据后端返回的 `task_status` 设置按钮状态，而非硬编码 `idle`。

#### Scenario: 重进暂停中的项目
- **WHEN** 项目 `task_status` 为 `paused`
- **THEN** 显示"校正继续"按钮
- **AND** 隐藏"开始"按钮

#### Scenario: 重进运行中的项目
- **WHEN** 项目 `task_status` 为 `running`
- **THEN** 显示"运行中"状态
- **AND** 启动进度轮询

## MODIFIED Requirements

### Requirement: 状态徽章中文显示
`refreshProject()` 和 `pollProgress()` 中的状态徽章 SHALL 通过 `STAGE_LABELS` 映射显示中文，不直接显示英文 `data.stage`。

### Requirement: 嵌字结束后页面刷新
`pollProgress()` 在 `task_status === 'done'` 时 SHALL 调用 `refreshProject()` 刷新完整页面状态，包括块表、状态徽章和按钮状态。

## REMOVED Requirements

### Requirement: 会话级阶段开关内存
**Reason**: 改为 localStorage 全局持久化，不再需要会话级内存
**Migration**: `sessionStageSwitches` 对象及 `buildStageSwitchesFromUI` 中的同步逻辑移除，改为从 localStorage 读写
