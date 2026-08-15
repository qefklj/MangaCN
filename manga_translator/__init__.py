"""漫画汉化工具：日文漫画 OCR 提取 + Ollama 翻译 + 嵌字回填。

模块结构：
    - core/       核心处理引擎（OCR、检测、翻译、修复、渲染）
    - pipeline/   三阶段流水线编排
    - models/     数据模型
    - storage/    JSON 持久化
    - cli/        Typer CLI 入口
    - web/        FastAPI Web 界面（Phase 2）
"""

__version__ = "2.3.1"
