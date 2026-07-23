"""infrastructure 层：封装外部依赖（transformers、HTTP 客户端等）。

依赖方向（AGENTS.md）：本层实现 ``core`` 层定义的接口，
``core`` 层不直接 import 本层；上层（application / interfaces）
通过依赖注入将本层实例传入 ``core``。
"""
