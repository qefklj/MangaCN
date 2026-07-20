# Checklist — Web 工作台与校对检查点

> change-id: `add-web-workbench-and-proofreading`
> 用法：每个检查点验证后勾选；失败则在新 tasks.md 中追加修复任务

---

## 数据模型

- [ ] `TextBlock.STATUS_REVIEWED = "reviewed"` 常量已添加且测试通过
- [ ] `Project.STAGE_AWAITING_REVIEW` 与 `STAGE_APPROVED` 常量已添加
- [ ] `Project.errors: list[str]` 字段已添加，默认空列表
- [ ] `Project.to_dict()` / `from_dict()` 正确序列化 errors 字段
- [ ] 旧 project.json（无 errors 字段）可正常加载（向后兼容）
- [ ] `tests/test_models.py` 追加测试全绿

## 流水线检查点

- [ ] `run_full_pipeline(review_checkpoint=True)` 翻译完成后设置 `stage=awaiting_review` 并返回
- [ ] `run_full_pipeline(review_checkpoint=False)` 行为与原版一致（向后兼容）
- [ ] `embed(only_reviewed=True)` 仅嵌字 reviewed 块，translated 块保留原图
- [ ] `embed(only_reviewed=False)` 嵌字所有 translated/reviewed 块（向后兼容）
- [ ] 流水线异常被捕获并写入 `project.errors`
- [ ] `tests/integration/test_full_pipeline.py` 追加 review_checkpoint + errors 测试全绿

## Web 模块骨架

- [ ] `manga_translator/web/__init__.py` 存在
- [ ] `web/app.py` 的 `create_app(root: Path) -> FastAPI` 可被外部调用
- [ ] `web/deps.py` 的 `validate_leaf(leaf)` 防路径穿越（拒绝 `..` 与绝对路径）
- [ ] `web/schemas.py` 含 ProgressResponse / BlockUpdate / TaskStatusResponse / ErrorResponse
- [ ] `web/tasks.py` 的 `TaskManager` 含 ThreadPoolExecutor + 任务表
- [ ] `GET /api/health` 返回 `{"status": "ok"}`
- [ ] `tests/web/test_app.py` 全绿

## 项目列表与详情

- [ ] `GET /` HTML 列表页显示所有叶子文件夹
- [ ] 列表按自然排序
- [ ] 状态徽章颜色区分 6 种状态（未处理/extracted/translated/awaiting_review/embedded/failed）
- [ ] `GET /projects/{leaf}` HTML 详情页显示图片缩略图网格 + 块表 + 进度条
- [ ] `GET /projects/{leaf}/logs` 显示 run.log 内容
- [ ] `tests/web/test_routes_projects.py` 全绿

## 后台任务与进度

- [ ] `POST /api/projects/{leaf}/start` 启动后台流水线，返回 202
- [ ] 重复启动返回 409 + `{"error": "任务正在运行"}`
- [ ] `GET /api/projects/{leaf}/progress` 返回 stage/current/total/ratio/task_status/errors
- [ ] `POST /api/projects/{leaf}/approve` 触发嵌字，返回 202
- [ ] approve 仅在 `stage=awaiting_review` 时可用，其他状态返回 409
- [ ] `tests/web/test_tasks.py` 全绿

## bbox 叠加预览

- [ ] `GET /api/projects/{leaf}/images/{img}/preview?show_bbox=true` 返回 PNG
- [ ] PNG 上每个块用红色矩形框标注 + 块 id 后 4 位
- [ ] `?show_bbox=false` 返回原图字节流（按原 Content-Type）
- [ ] 非法 img_path 返回 400
- [ ] `tests/web/test_routes_images.py` 全绿

## 块编辑 API

- [ ] `PATCH /api/projects/{leaf}/blocks/{block_id}` 可修改 text/translation/status
- [ ] 修改 translation 后 status 自动设为 reviewed
- [ ] 修改 text 不影响 status（除非显式修改）
- [ ] 块不存在返回 404
- [ ] 字段非法返回 422
- [ ] 持久化到 project.json
- [ ] `tests/web/test_routes_blocks.py` 全绿

## 前端交互

- [ ] `web/static/style.css` 含状态徽章 + 项目卡片 + 进度条样式
- [ ] `web/static/app.js` 含启动按钮 + 2 秒轮询 + 进度更新
- [ ] task_status=paused 时显示「通过校对」按钮
- [ ] task_status=failed 时显示错误区
- [ ] task_status=done 时显示「嵌字完成」
- [ ] 块表 text/translation 输入框 blur 时 PATCH 保存
- [ ] 缩略图点击弹出 bbox 预览 modal

## CLI web 子命令

- [ ] `manga-translator web --root <path> --port 8000` 可启动服务
- [ ] 未安装 web extras 时友好报错（退出码 1，无 ImportError 堆栈）
- [ ] `manga-translator run <folder> --review-checkpoint` 透传参数
- [ ] `tests/cli/test_main.py` 追加测试全绿

## 错误处理与日志

- [ ] 全局异常 handler 捕获 MangaTranslatorError 返回 400
- [ ] 未预期异常返回 500 + 通用错误信息
- [ ] `GET /projects/{leaf}/logs` 限制最近 200 行（避免大日志卡死）
- [ ] 详情页错误区显示 `project.errors` 最近 10 条
- [ ] 每个请求记入 `manga_translator.web` logger
- [ ] `tests/web/test_error_handling.py` 全绿

## 端到端集成

- [ ] `tests/integration/test_web_e2e.py` 验证完整流程：列表 → 启动 → paused → PATCH → approve → done
- [ ] 测试不依赖真实 Ollama/OCR（全部 mock）

## 完整测试与覆盖率

- [ ] `python -m pytest tests/ -v` 全绿
- [ ] 总测试数 ≥ 200
- [ ] 覆盖率 ≥ 85%
- [ ] 现有 169 测试无回归

## 文档

- [ ] README 含「Web 工作台」章节
- [ ] README 含「校对流程」章节
- [ ] README 路线图 Phase 3 标记进度
- [ ] README 项目结构含 `web/` 子目录
- [ ] `manga-translator-design.md` 含 Phase 3 设计章节

## 非功能性

- [ ] 单张 2000x3000 图片 bbox 预览生成 ≤ 500ms
- [ ] 同一项目并发启动被拒绝（409）
- [ ] 不同项目可并发执行
- [ ] 路径穿越校验生效（leaf 必须在 root 下）
- [ ] 所有 Web 请求有访问日志
