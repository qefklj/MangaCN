"""漫画汉化工具统一入口。

支持两种调用方式：
    1. 命令行：manga-translator <command>（安装后）
    2. 模块调用：python -m manga_translator <command>
"""
from .cli.main import app

if __name__ == "__main__":
    app()
