# AGENTS.md

## 项目结构（src 布局）

```
src/myapp/
├── domain/          # 领域模型与业务规则，不依赖任何外部框架
├── application/     # 用例编排，调用 domain 完成业务流程
├── infrastructure/  # 数据库、外部 API、配置实现
└── interfaces/      # CLI / API / 消息入口
```

依赖方向：interfaces → application → domain；infrastructure 实现 domain 定义的接口。上层不依赖下层的具体实现。

## 常用命令

```bash
# 环境
python -m venv .venv
.venv\Scripts\activate          # Windows
source .venv/bin/activate       # macOS/Linux
pip install -r requirements.txt

# 运行
python -m myapp

# 测试
pytest -v --cov=src --cov-report=term

# 检查
ruff check src tests
black src tests
mypy src
```
## 任务接收：
接收到新任务时，按以下流程执行：
理解任务：分析任务需要执行的关键步骤。
查询市场：根据步骤所需能力，查询 MCP 市场和技能市场是否有合适的资源能提升效率或质量。
反馈用户：以纯文字简洁列出推荐的 MCP / Skill 名称、一句话用途说明、是否建议安装。无合适资源时简要说明即可。
确认后安装：用户确认后再安装使用，不擅自引入依赖。

## 关键约定

- **中文思考**：请用中文展示你的思考过程和推理步骤‌。
- **分层依赖**：严格遵守 interfaces → application → domain 的方向，infrastructure 实现 domain 接口。反向依赖禁止。
- **配置管理**：用 pydantic-settings 从 `.env` 加载，生成类型安全的配置对象。
- **数据库访问**：通过仓储模式抽象，domain 层不直接依赖 ORM。
- **外部调用**：封装在 infrastructure 中，提供可替换的适配器。
- **测试**：核心业务覆盖率 ≥ 90%，整体 ≥ 80%。测试命名 `test_{单元描述}_{场景}`。
- **提交信息**：遵循约定式提交（feat: / fix: / refactor: 等）。
- **新功能或原有功能逻辑修改**：同步修改Readme.md。