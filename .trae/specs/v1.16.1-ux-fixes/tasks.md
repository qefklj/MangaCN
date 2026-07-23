# Tasks

- [x] Task 1: 移除 output/ 导出模式，改为 inline 模式
  - [x] 修改 `embed.py`：`save_image()` 输出路径从 `output/` 改为原图同目录加 `_cn` 后缀
  - [x] 修改 `project_store.py`：删除 `output_dir()` 函数和 `OUTPUT_DIRNAME` 常量
  - [x] 修改 `config.py`：删除 `output_format` 等 output/ 相关配置
  - [x] 修改 `app.js`：删除旧版导出模式相关 UI 和逻辑
  - [x] 更新所有测试文件中对 output/ 路径的引用

- [x] Task 2: 叶子文件夹检测增强
  - [x] 修改 `project_store.py` `_build_tree_node`：过滤 `output` 和 `.manga_translator` 子目录
  - [x] 新增判定：若目录仅含 `output`/`.manga_translator` 子目录（无其他真实子目录），仍视为叶子

- [x] Task 3: 阶段开关默认全开 + 会话记忆
  - [x] 修改 `app.js`：移除 `initStageSwitchesPanel` 中从 project.json 读取 stage_switches 的逻辑
  - [x] 新增 `sessionStageSwitches` 对象（`{leaf: {stage: {enabled, pause_after}}}`），内存中存储
  - [x] 启动流水线时从 `sessionStageSwitches` 读取，而非从 UI 重新构建
  - [x] 修改 `project.html`：阶段开关 HTML 默认全部 checked

- [x] Task 4: 修复"保存失败，项目不存在"
  - [x] 修改 `projects.py` `update_stage_switches`：`load_project` 返回 None 时自动创建空项目
  - [x] 或者：前端 `bindStageSwitchesChange` 中捕获 404 并忽略

- [x] Task 5: 首页手动刷新按钮
  - [x] 修改 `project.html`（首页模板）：在项目树上方新增刷新按钮
  - [x] 修改 `app.js`：绑定刷新按钮点击事件 → `reloadTree('')`
  - [x] 修改 `style.css`：刷新按钮样式

- [x] Task 6: 返回首页时强制刷新项目树
  - [x] 修改 `app.js`：在项目详情页 `pageshow` 事件或导航逻辑中检测返回首页
  - [x] 确保 `reloadTree('')` 在首页可见时被调用

- [x] Task 7: 全量测试 + README 更新
  - [x] 运行 `py -m pytest -q --tb=line` 确保无回归
  - [x] 更新 `README.md` 版本历史

# Task Dependencies
- Task 2 依赖 Task 1（output/ 移除后才能正确检测叶子）
- Task 7 依赖所有其他 Task
- Task 3、4、5、6 可并行