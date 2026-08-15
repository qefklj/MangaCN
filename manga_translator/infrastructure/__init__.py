"""infrastructure 层：封装外部服务适配器和 vendored 代码。

V2.1.15：从 core/ 迁入 comic_text_detector/（vendored）和 inpainter/（外部适配器）。
core/ 仅保留纯业务逻辑和混合模块（OCR/翻译适配器暂留 core，待未来 spec 拆分）。

子模块：
- vendored/：内嵌的第三方库快照（原 PyPI/GitHub 已下线，内嵌后冻结）
- inpainter/：图像修复后端（ONNX Runtime / PyTorch JIT 推理适配）

依赖方向：pipeline / cli / web → infrastructure（单向）；infrastructure 不反向依赖 core / pipeline / web。
"""
