"""全局配置：CLI 与 Web 共享。

配置来源优先级（高到低）：
    1. CLI / Web 调用时显式传入的参数
    2. 工作区 `.manga_translator.toml`
    3. 用户目录 `~/.manga_translator/config.toml`
    4. 内置默认值

模型缓存默认放在工作区 `.models/` 下，避免占用 C 盘。
"""
from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

try:
    import tomllib  # Python 3.11+
    _HAS_TOMLIB = True
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore[no-redef]
    _HAS_TOMLIB = False

import tomli_w

from .exceptions import ConfigError
from .models.project import DEFAULT_CONTEXT_SIZE, DEFAULT_OLLAMA_URL

# 修复后端选项
INPAINTER_SOLID_FILL = "solid_fill"
INPAINTER_DOMINANT_FILL = "dominant_fill"
INPAINTER_GRID_FILL = "grid_fill"
INPAINTER_LAMA_MPE = "lama_mpe"
INPAINTER_LAMA_LARGE = "lama_large"
INPAINTER_BIG_LAMA_MANGA = "big_lama_manga"
INPAINTER_LAMA_MANGA = "lama_manga"
INPAINTER_LAMA_MANGA_DYNAMIC = "lama_manga_dynamic"
INPAINTER_SD_INPAINTING = "sd_inpainting"
INPAINTER_OPTIONS = (INPAINTER_SOLID_FILL, INPAINTER_DOMINANT_FILL, INPAINTER_GRID_FILL, INPAINTER_LAMA_MPE, INPAINTER_LAMA_LARGE, INPAINTER_BIG_LAMA_MANGA, INPAINTER_LAMA_MANGA, INPAINTER_LAMA_MANGA_DYNAMIC, INPAINTER_SD_INPAINTING)

# 输出格式
OUTPUT_FORMAT_KEEP = "keep"
OUTPUT_FORMAT_PNG = "png"
OUTPUT_FORMAT_JPEG = "jpeg"
OUTPUT_FORMAT_WEBP = "webp"
OUTPUT_FORMAT_OPTIONS = (OUTPUT_FORMAT_KEEP, OUTPUT_FORMAT_PNG, OUTPUT_FORMAT_JPEG, OUTPUT_FORMAT_WEBP)

# 优化器模式
OPTIMIZER_AUTO = "auto"
OPTIMIZER_OFF = "off"
OPTIMIZER_LOSSLESS = "lossless"
OPTIMIZER_LOSSY = "lossy"
OPTIMIZER_OPTIONS = (OPTIMIZER_AUTO, OPTIMIZER_OFF, OPTIMIZER_LOSSLESS, OPTIMIZER_LOSSY)

# 翻译后端
BACKEND_OLLAMA = "ollama"
BACKEND_DEEPSEEK = "deepseek"
BACKEND_QWEN = "qwen"
BACKEND_GPT = "gpt"
BACKEND_KIMI = "kimi"
BACKEND_OPTIONS = (BACKEND_OLLAMA, BACKEND_DEEPSEEK, BACKEND_QWEN, BACKEND_GPT, BACKEND_KIMI)

# 默认字体（包内内置）
# V2.0：从 .otf 改为 .ttc，匹配实际打包的思源黑体 TTC 文件
DEFAULT_FONT_NAME = "NotoSansCJKsc-Regular.ttc"

# 工具自身产生的子目录名，在叶子判定时忽略
# V2.1.12：从 pipeline/utils.py 迁入，打破 storage → pipeline 反向依赖
TOOL_DIRS = frozenset({"output", ".manga_translator"})


def _workspace_root() -> Path:
    """当前工作目录。"""
    return Path.cwd()


def _package_root() -> Path:
    """manga_translator 包安装目录（项目根）。"""
    return Path(__file__).resolve().parent.parent


def _user_config_path() -> Path:
    """用户级配置路径：~/.manga_translator/config.toml。"""
    return Path.home() / ".manga_translator" / "config.toml"


def _workspace_config_path() -> Path:
    """工作区级配置路径：./.manga_translator.toml。"""
    return _workspace_root() / ".manga_translator.toml"


def _default_models_dir() -> Path:
    """模型缓存默认目录：包安装目录 .models/（不受 CWD 影响）。"""
    return _package_root() / ".models"


@dataclass
class AppConfig:
    """应用配置。所有字段均可通过 TOML 覆盖。"""

    # Ollama
    ollama_url: str = DEFAULT_OLLAMA_URL
    ollama_model: str = "qwen2.5:7b"
    context_size: int = DEFAULT_CONTEXT_SIZE

    # V1.1.5：多翻译后端（Task 5）
    translator_backend: str = BACKEND_OLLAMA
    api_key: str = ""              # OpenAI 兼容 API Key
    api_base_url: str = ""         # OpenAI 兼容 API 基础地址
    api_model: str = ""            # OpenAI 兼容 API 模型名

    # OCR / 检测
    orientation: str = "auto"  # auto | vertical | horizontal
    manga_ocr_model: str = "kha-white/manga-ocr-base"
    # V1.19.4：OCR 后端选择
    # V2.0.4.2：所有后端恒定使用 comic-text-detector 检测，区别仅在识别引擎
    # V2.0.4.5：paddleocr_vl 已移除（与 paddleocr_vl_manga 重复），新增 qwen3_vl_8b 后端
    # manga_ocr：comic-text-detector 检测 + manga-ocr 识别（适合有文字泡场景）
    # paddleocr：comic-text-detector 检测 + PaddleOCR PP-OCRv4 识别（CPU 可用，轻量）
    # paddleocr_vl_manga：comic-text-detector 检测 + PaddleOCR-VL 漫画特化识别（V2.0.3）
    # qwen3_vl_4b / qwen3_vl_8b：Qwen3-VL 整图检测+识别（不走 comic-text-detector，需 Ollama）
    ocr_backend: str = "manga_ocr"
    # V2.2.2：倾斜文本检测（classic 流程）
    # 启用后 CTD 检测完成会用 PP-OCRv6Det 检测倾斜文本，丢弃包含倾斜中心的 bbox
    enable_skew_detection: bool = True
    # 倾斜角度阈值（度），既不接近 0°（水平）也不接近 -90°（竖排）的文本视为倾斜
    # 默认 5.0：角度偏差 ≥5° 的文本被判定为倾斜
    skew_angle_threshold: float = 5.0
    # V2.0.4.3：VL/PaddleOCR 后端 bbox 扩边比例
    # 仅影响识别裁剪范围，不影响 TextBlock.bbox 和 mask 贴回
    # 0=不扩边，0.1=每边扩10%边长（推荐），范围 [0.0, 1.0]
    vl_expand_ratio: float = 0.1
    # V2.0.4.4：Qwen3-VL OCR 后端使用的 Ollama 模型名
    # V2.0.4.5：改为空字符串，由 ocr_backend（qwen3_vl_4b / qwen3_vl_8b）自动绑定默认模型
    # 高级用户可在 config.toml 手动填写覆盖（留空=用后端默认模型）
    qwen_vl_model: str = ""
    # V2.3.0：VL OCR 后端双模式配置（Ollama + 通用 API）
    # vl_backend：VL 调用方式，ollama=本地 Ollama，api=OpenAI 兼容 API
    # vl_ollama_url：VL Ollama 模式独立 URL（不再复用全局 ollama_url，与 LLM 翻译解耦）
    # vl_api_key / vl_api_base_url / vl_api_model：VL API 模式配置（OpenAI 兼容 /v1/chat/completions）
    vl_backend: str = "ollama"
    vl_ollama_url: str = DEFAULT_OLLAMA_URL
    vl_api_key: str = ""
    vl_api_base_url: str = ""
    vl_api_model: str = ""

    # 嵌字
    inpainter: str = INPAINTER_SOLID_FILL
    font_path: str = ""  # 空字符串表示使用内置字体
    jpeg_quality: int = 100  # S2-6：与 embed 实际行为对齐（用户优先质量）
    # Phase 2 嵌字增强
    inpainter_device: str = "auto"              # auto | cuda | cpu
    output_format: str = OUTPUT_FORMAT_KEEP
    optimizer: str = OPTIMIZER_LOSSLESS
    # S0-1：默认空字符串，避免硬编码开发机路径。部署时通过 config.toml 或设置页配置。
    optimizer_tools_dir: str = ""
    webp_quality: int = 100  # 与 embed._save_with_pillow 的 WebP quality=100 对齐
    png_lossy_quality: str = "90-99"

    # 路径
    models_dir: str = ""  # 空字符串表示使用默认 .models/
    hf_home: str = ""  # 空字符串表示使用 models_dir/hf

    # Web
    web_host: str = "127.0.0.1"
    web_port: int = 8000
    web_root: str = ""  # 空字符串表示使用 cwd
    # S2-9/S3-4：原硬编码在各模块的魔法数统一提到配置层
    # V2.1.4：阶段串行+项目并发模型，默认 1（串行），可调 1-3
    # 4070s 12GB 轻量配置支持 2-3 并发；调高会增加 VRAM 占用
    task_max_workers: int = 1          # web/app.py TaskManager/BatchTaskManager 线程池大小
    http_timeout: float = 5.0          # translator/config 路由 HTTP 连接测试超时（秒）
    batch_poll_interval: float = 0.5   # BatchTaskManager 轮询间隔（秒）
    max_web_roots: int = 20            # web/routes/config.py 历史根目录列表最大长度
    # 多根目录列表：V1.3 起 Web 工作台支持挂载多个根目录，便于在多个漫画项目间切换。
    # 保留 web_root 用于旧 TOML 向后兼容：load_config 时若 web_roots 为空且 web_root 非空，
    # 会透明迁移 web_root 至 web_roots 首位，旧配置无需手动改写。
    web_roots: list[str] = field(default_factory=list)

    # Phase 3.1：Web 工作台独立运行模式新增字段
    inpainter_name: str = INPAINTER_SOLID_FILL  # 默认修复后端（Web 工作台使用，与 CLI 的 inpainter 字段并行）
    orientation_override: str | None = None  # 排版方向覆盖（None/auto/vertical/horizontal）
    # V1.18.5：inpainter_expand_ratio 已移除（与 V1.18.2「只填回 bbox」逻辑冲突）
    # 推理扩边改由 V1.18.2 档位算法自动决定（档1扩到 1024²、档3按 1/6 上下文扩边）
    # V1.18.2：LaMa 大图分块修复阈值与 Topaz 超分配置
    # 整图/分块切换：原图总像素 ≤ 此值走整图修复，否则走 bbox 为单位的分块策略
    lama_large_image_threshold: int = 1048576
    # bbox 长宽均 ≤ 此值时，从中心点扩至 1024×1024（推荐 683 = 1024×2/3，留 1/3 作上下文）
    lama_bbox_side_threshold: int = 683
    # bbox 长+宽 ≤ 此值时触发小 bbox 合并判定（加速推理，贴回仍按单 bbox）
    lama_bbox_merge_threshold: int = 720
    # bbox 长+宽 ≤ 此值时保比扩边；> 此值时整数比例缩放后走 Topaz 超分
    lama_bbox_sum_threshold: int = 1400
    # Topaz Gigapixel AI 可执行文件路径（档 3 超分回原像素用）
    topaz_exe_path: str = r"C:\APP\Topaz Gigapixel AI 8.4.2\gigapixel.exe"
    # V1.18.1：SolidFill/DominantFill 共享的避角采样参数
    # corner_trim_ratio: bbox 长宽方向中心采样区比例（0~0.5），0.2 表示裁掉两侧各 20% 的角部
    # ring_ratio: 采样环带向外扩展系数，按 (w+h)*ring_ratio 计算，0.05 即 1/20
    solid_fill_corner_trim_ratio: float = 0.2
    solid_fill_ring_ratio: float = 0.05
    # V1.18.6：grid_fill 后端配置（网格背景填充）
    # V1.19.3：grid_fill_period 哨兵值从 0 改为 1（1=自动检测，避免前端 falsy 清空）
    # grid_fill_interval_ratio: 带宽倍数，带宽 = 检测周期 × ratio，默认 1.0
    grid_fill_period: int = 1
    grid_fill_interval_ratio: float = 1.0
    # V2.3.5：SD inpainting 后端配置（anything-4.0 + LCM-LoRA）
    # sd_num_steps: LCM 推理步数（4-8，推荐 6，再多反而变糊）
    # sd_guidance_scale: CFG 引导强度（1.0-2.0，推荐 1.5，超过 2.0 必崩）
    # sd_prompt: 修复提示词（指导背景生成方向）
    sd_num_steps: int = 6
    sd_guidance_scale: float = 1.5
    sd_prompt: str = "anime background, clean, no text, seamless texture"
    # V2.3.6：文字类型路由 + SD denoise 配置
    # dialogue_inpainter: 气泡内文本（dialogue）专用修复后端
    # sfx_inpainter: 游离文本（sfx）专用修复后端，留空=沿用全局 inpainter_name
    # text_type_override: auto（按判定器）/ dialogue（强制全部当气泡）/ sfx（强制全部当游离）
    # sd_denoise: SD 重绘强度（0.1-2.0，默认 0.6）。
    #   V2.3.7：推理前对 mask 区域做环带颜色预填充（cv2.inpaint TELEA），
    #   SD 从带颜色的 latent 出发重绘，避免完全重绘在 CG 彩漫大块游离文字上
    #   从纯噪声生成渐变灰块。推理层对 strength 仍按 diffusers 语义 clamp 到 1.0，
    #   配置 >1.0 等同 1.0。
    #   effective_steps = max(steps, ceil(steps/denoise)) 补偿步数，保证实际去噪步数不缩水
    dialogue_inpainter: str = INPAINTER_DOMINANT_FILL
    sfx_inpainter: str = ""
    text_type_override: str = "auto"
    sd_denoise: float = 0.6
    # V2.3.8.6：SD 蒙版膨胀系数（推理蒙版与贴回蒙版统一使用）
    # mode: "ratio" = 按图片长边比例（默认 0.015，1920 长边 ≈ 27px）
    #       "fixed" = 固定像素
    # 用于文字 mask 蒙版的膨胀，覆盖背景边缘给 SD 生成锚点
    sd_mask_dilate_mode: str = "ratio"
    sd_mask_dilate_ratio: float = 0.015
    sd_mask_dilate_px: int = 27
    # V2.3.9：SD 修复色块检测与重修复
    # 检测修复 mask 区域是否出现纯色/慢渐变纯色块；检测到则用
    # guidance × denoise 组合依次重修复（步数不变），通过即采用该次结果；
    # 9 组全失败回退首次结果，并在状态栏声明「含色块」。
    sd_color_block_detect: bool = True
    sd_color_block_guidances: list[float] = field(
        default_factory=lambda: [1.1, 1.5, 1.9]
    )
    sd_color_block_denoises: list[float] = field(
        default_factory=lambda: [0.6, 0.8, 1.0]
    )
    sd_color_block_grad_threshold: float = 10.0
    sd_color_block_area_ratio: float = 0.7
    sd_color_block_min_side: int = 32
    # V1.18.6：填充扩边比例（仅影响贴回，0=不扩边）
    # 修复后填充结果向外扩展比例，消除 bbox 边缘残留的文字点
    # 仅控制贴回范围，不影响采样和推理
    fill_expand_ratio: float = 0.05
    # V1.19.0：OCR mask 引导
    ocr_use_mask: bool = True  # 默认启用 mask 引导
    ocr_mask_dilate: int = 5  # 默认膨胀 5 像素（覆盖 bbox 边缘噪声）
    # V2.1.7.3：PaddleOCR 推理设备
    # auto：自动检测 paddlepaddle-gpu 可用性，可用则用 GPU，否则 cpu
    # gpu：强制 GPU（加载失败抛 OCRError）
    # cpu：强制 CPU（轻量模式，paddleocr 注释里写"CPU 可用"）
    paddle_device: str = "auto"
    # V2.2.3：bbox 重叠合并阈值
    # 大框覆盖小框面积占小框面积的比例超过此值时取并集合并为大框
    # 0.5=一半重叠就合并（默认），1.0=完全包含才合并，范围 [0.5, 1.0]
    bbox_contain_threshold: float = 0.5
    # V1.19.0：翻译思考模式与超时
    translation_think_mode: bool = False  # 全局默认关闭思考
    translation_timeout: int = 2  # 分钟，可选 2 / 8 / 20
    # V1.17.10：是否保留无字版中间产物（整图修复后、嵌字前的干净底图）
    # True 时保存到导出目录的 clean/ 子目录，供用户检查修复质量或单独使用
    # False 时仅在内存中处理，不落盘
    keep_clean_image: bool = False
    # V1.19.2：摘要预算可调（带上下限线性公式）
    # summary_budget = clamp(floor(context_size × ratio), min, max)
    # 默认 ratio=0.05：context_size=8192 时摘要预算 409 token（与旧版 400 接近）
    # min=200：约 100 字中文，保证最简摘要能容纳"人物 + 事件"
    # max=800：约 400 字中文，避免大上下文时摘要挤占输入预算
    summary_budget_ratio: float = 0.05
    summary_budget_min: int = 200
    summary_budget_max: int = 800
    # V1.19.2：分块策略
    # "by_image"：按图切，同图 block 尽量在同 chunk，单图超预算时内部按 block 切
    # "by_block"：纯按 token 贪心切（旧行为），对低上下文友好
    chunk_strategy: str = "by_image"
    # V1.19.2：自适应 token 计数（仅 ollama 后端生效）
    # 开启后翻译流程结束自动学习 cjk_ratio/ascii_ratio/base_overhead 系数
    # 学习结果持久化到 ~/.manga_translator/token_stats.json，下次翻译用学习后的系数
    enable_adaptive_token_counting: bool = False

    # V1.16：嵌字描边配置（黑白双层效果，无字版模式下尤其有用）
    # embed_stroke_width 默认 0 不描边，向后兼容旧调用方；
    # embed_stroke_color 以 "R,G,B" 字符串存储，便于 TOML 序列化与配置页输入框，
    # 嵌字阶段由 tasks 层解析为 tuple[int, int, int] 传给 TextRenderer。
    embed_stroke_width: int = 0
    embed_stroke_color: str = "255,255,255"
    # V1.1：导出文件夹命名规则（Task 3）
    # 默认后缀带前导空格「 [lkj机翻]」是为了与 V1.0 实际使用习惯保持一致，
    # 避免导出目录与原漫画目录同名紧贴导致用户难以辨认
    export_prefix: str = ""
    export_suffix: str = " [klj机翻]"

    # V2.1.0：LLM 翻译预设参数
    llm_system_prompt: str = (
        "你是一位专业的日文漫画翻译，擅长将日文对白翻译为简体中文。"
    )
    llm_user_prompt_template: str = "将下列日文对白翻译为简体中文。\n\n要求：\n- 保持角色语气与情感\n- 译文简洁，适合漫画气泡（避免冗长）\n- 考虑上下文连贯性\n- 严格输出 JSON 数组，每项 {{\"id\": \"<原id>\", \"translation\": \"<译文>\"}}\n- JSON 中的引号必须使用 ASCII 标准双引号 (\")，禁止使用中文引号\n- 不要输出 JSON 以外的任何内容\n\n{context_section}待翻译文本：\n{payload}"
    llm_temperature: float = 0.3
    llm_top_p: float = 0.9
    llm_top_k: int = 40
    llm_repeat_penalty: float = 1.1
    llm_seed: int = 0  # 0=随机，非0=固定种子
    # V2.1.0：LLM 摘要预设参数
    llm_summary_system_prompt: str = "你是漫画剧情摘要助手。"
    llm_summary_temperature: float = 0.5
    # V2.1.0：VL OCR 预设参数
    vl_recognize_prompt: str = (
        "识别图中文字，保持原文不翻译。"
        "仅输出文字，多行用换行分隔，无文字输出空行。"
    )
    vl_temperature: float = 0.0
    vl_num_predict: int = 512
    vl_repeat_penalty: float = 1.3

    # 额外自由字段（透传，不强制 schema）
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """V1.16.10：strip 前缀首尾空格、rstrip 后缀尾部空格。

        两类空格问题：
        1. 后缀尾部空格 → FileNotFoundError：Windows 文件系统不允许目录名末尾
           空格，mkdir 自动 strip 末尾空格创建目录，但 pathlib 拼接路径保留
           原始空格字符串，save_image 写入路径与实际目录不一致。
        2. 前缀开头空格 → 资源管理器不显示：Windows 资源管理器显示目录名时
           会 strip 开头空格，导致 prefix 开头空格不可见，用户体验差
           （看起来前缀没生效）。

        处理策略：
        - export_prefix：strip() 去掉首尾空格（prefix 紧贴原名，无分隔需求）
        - export_suffix：rstrip() 仅去尾部空格，保留前导空格作为目录名分隔
          （如 "原名 [klj机翻]" 中前导空格分隔原名与后缀标记，资源管理器
          正常显示目录名中间空格）
        """
        self.export_prefix = self.export_prefix.strip()
        self.export_suffix = self.export_suffix.rstrip()

        # V1.19.1：全量 clamp 数值配置到合法范围，防止过高值导致卡死。
        # 用 clamp 替代 raise：raise 会导致项目无法加载（卡死），
        # clamp 自动修正到合法值并继续运行，用户无感知但不会卡死。
        # SolidFill 系列
        self.solid_fill_corner_trim_ratio = max(0.0, min(0.5, self.solid_fill_corner_trim_ratio))
        self.solid_fill_ring_ratio = max(0.0, self.solid_fill_ring_ratio)
        # 填充扩边
        self.fill_expand_ratio = max(0.0, min(0.5, self.fill_expand_ratio))
        # GridFill 系列
        # V1.19.3：哨兵值 1=自动检测，clamp 下限从 0 改为 1
        self.grid_fill_period = max(1, self.grid_fill_period)
        self.grid_fill_interval_ratio = max(0.1, self.grid_fill_interval_ratio)
        # OCR mask
        self.ocr_mask_dilate = max(0, min(50, self.ocr_mask_dilate))
        # V2.2.3：bbox_contain_threshold clamp 到 [0.5, 1.0]
        # 非法值回退默认 0.5（不抛错，避免项目卡死，与 V1.19.1 clamp 策略一致）
        if not (0.5 <= self.bbox_contain_threshold <= 1.0):
            self.bbox_contain_threshold = 0.5
        # V2.0.4.7：vl_expand_ratio clamp 到 [0.0, 2.0]（旧版上限 1.0，按短边计算后需更大范围）
        # 非法值回退默认 0.1（不抛错，避免项目卡死）
        if not (0.0 <= self.vl_expand_ratio <= 2.0):
            self.vl_expand_ratio = 0.1
        # LaMa 大图分块
        self.lama_large_image_threshold = max(100_000, self.lama_large_image_threshold)
        self.lama_bbox_side_threshold = max(100, self.lama_bbox_side_threshold)
        self.lama_bbox_merge_threshold = max(100, self.lama_bbox_merge_threshold)
        self.lama_bbox_sum_threshold = max(100, self.lama_bbox_sum_threshold)
        # 上下文窗口
        self.context_size = max(1024, min(65536, self.context_size))
        # V1.19.2：摘要预算参数 clamp
        # ratio 限定 [0.01, 0.20]：过低摘要无意义，过高挤占输入预算
        self.summary_budget_ratio = max(0.01, min(0.20, self.summary_budget_ratio))
        # min 限定 [100, 2000]：100 token 约 50 字中文下限，2000 已足够任何场景
        self.summary_budget_min = max(100, min(2000, self.summary_budget_min))
        # max 限定 [200, 4000]：200 必须大于等于 min 下限，4000 已足够任何场景
        self.summary_budget_max = max(200, min(4000, self.summary_budget_max))
        # 若 min > max，交换两者（不抛错，避免项目卡死，与 V1.19.1 clamp 策略一致）
        if self.summary_budget_min > self.summary_budget_max:
            self.summary_budget_min, self.summary_budget_max = (
                self.summary_budget_max,
                self.summary_budget_min,
            )
        # V1.19.2：chunk_strategy clamp 到合法值
        # 非法值回退到默认 "by_image"（不抛错，避免项目卡死）
        if self.chunk_strategy not in ("by_image", "by_block"):
            self.chunk_strategy = "by_image"
        # V1.19.4：ocr_backend clamp 到合法值
        # V2.0.4.3：恢复 paddleocr 后端（仅识别，检测由 comic-text-detector 完成）
        # V2.0.4.4：新增 qwen3_vl_4b 后端（Qwen3-VL 整图检测+识别，不走 comic-text-detector）
        # V2.0.4.5：新增 qwen3_vl_8b 后端；移除 paddleocr_vl 后端（与 paddleocr_vl_manga 重复）
        # 非法值回退到默认 "manga_ocr"（不抛错，避免项目卡死）
        # V2.0.4.5+：旧配置 paddleocr_vl 自动迁移到 paddleocr_vl_manga
        if self.ocr_backend == "paddleocr_vl":
            self.ocr_backend = "paddleocr_vl_manga"
        if self.ocr_backend not in (
            "manga_ocr", "paddleocr", "paddleocr_vl_manga",
            "qwen3_vl_4b", "qwen3_vl_8b",
            "ppocrv6",  # V2.2.0 Spec 5 新增
        ):
            self.ocr_backend = "manga_ocr"
        # V2.1.7.3：paddle_device clamp 到合法值
        # V2.2.2：倾斜角度阈值范围校验
        if not (0.0 <= self.skew_angle_threshold <= 45.0):
            self.skew_angle_threshold = 5.0
        if self.paddle_device not in ("auto", "gpu", "cpu"):
            self.paddle_device = "auto"
        # V2.3.0：校验 vl_backend 合法性
        if self.vl_backend not in ("ollama", "api"):
            self.vl_backend = "ollama"
        # V2.3.6：文字类型路由 + SD denoise 校验
        # text_type_override 非法值回退默认 "auto"（不抛错，避免项目卡死）
        if self.text_type_override not in ("auto", "dialogue", "sfx"):
            self.text_type_override = "auto"
        # sd_denoise clamp 到 [0.1, 2.0]（过低重绘不彻底；上限放宽供误配容错，推理层仍按 1.0 语义）
        self.sd_denoise = max(0.1, min(2.0, self.sd_denoise))
        # V2.3.8.6：SD 蒙版膨胀系数校验
        if self.sd_mask_dilate_mode not in ("ratio", "fixed"):
            self.sd_mask_dilate_mode = "ratio"
        self.sd_mask_dilate_ratio = max(0.001, min(0.2, self.sd_mask_dilate_ratio))
        self.sd_mask_dilate_px = max(0, min(200, self.sd_mask_dilate_px))
        # V2.3.9：SD 色块检测参数校验（clamp 到合法范围，修正而非抛错避免项目卡死）
        # guidance 上限 2.0 对齐 CFG「超过 2.0 必崩」；denoise 上限 1.0 对齐 diffusers
        # strength 语义（与 sd_denoise 的 2.0 配置上限不同，重修复直接透传推理层）
        self.sd_color_block_guidances = [
            max(1.0, min(2.0, g)) for g in self.sd_color_block_guidances
        ]
        self.sd_color_block_denoises = [
            max(0.1, min(1.0, d)) for d in self.sd_color_block_denoises
        ]
        # grad_threshold / area_ratio / min_side 范围由检测算法经验值决定：
        # 梯度阈值过低或占比过高会漏检色块，过高则误检；区域过小无统计意义
        self.sd_color_block_grad_threshold = max(
            1.0, min(50.0, self.sd_color_block_grad_threshold)
        )
        self.sd_color_block_area_ratio = max(
            0.1, min(1.0, self.sd_color_block_area_ratio)
        )
        self.sd_color_block_min_side = max(8, min(128, self.sd_color_block_min_side))

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("extra", None)
        d.update(self.extra)
        # 过滤 None 值：TOML 不支持 null，缺失字段在反序列化时使用 dataclass 默认值
        return {k: v for k, v in d.items() if v is not None}

    def to_toml(self) -> str:
        """序列化为 TOML 字符串。"""
        return tomli_w.dumps(self.to_dict())

    def effective_models_dir(self) -> Path:
        """实际使用的模型目录。"""
        return Path(self.models_dir) if self.models_dir else _default_models_dir()

    def effective_hf_home(self) -> Path:
        """Hugging Face 缓存目录。"""
        return Path(self.hf_home) if self.hf_home else self.effective_models_dir() / "hf"

    def effective_font_path(self) -> Path:
        """实际使用的字体路径：用户指定 > 内置字体。"""
        if self.font_path:
            return Path(self.font_path)
        return _builtin_font_path()

    def effective_web_root(self) -> Path:
        return Path(self.web_root) if self.web_root else _workspace_root()


def _builtin_font_path(config: AppConfig | None = None) -> Path:
    """内置字体路径：.models/fonts/NotoSansCJKsc-Regular.ttc。

    V2.0.6：字体文件从 manga_translator/fonts/ 迁移到 .models/fonts/，
    与其他大体积模型文件统一管理。
    """
    models_dir = config.effective_models_dir() if config else _default_models_dir()
    return models_dir / "fonts" / DEFAULT_FONT_NAME


# 系统常见 CJK 字体回退路径（按优先级）
_SYSTEM_FONT_CANDIDATES = [
    # Windows
    "C:/Windows/Fonts/msyh.ttc",      # 微软雅黑
    "C:/Windows/Fonts/simhei.ttf",    # 黑体
    "C:/Windows/Fonts/simsun.ttc",    # 宋体
    "C:/Windows/Fonts/msyhbd.ttc",    # 微软雅黑粗
    # macOS
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    # Linux
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/wqy-zenhei/wqy-zenhei.ttc",
]


def resolve_font_path(config: AppConfig | None = None) -> Path:
    """解析可用的字体路径。

    优先级：
        1. config 中显式指定的 font_path
        2. 内置 Noto Sans CJK SC
        3. 系统常见 CJK 字体
    返回第一个存在的路径。若都不存在抛 ConfigError。
    """
    if config is not None and config.font_path:
        p = Path(config.font_path)
        if p.exists():
            return p
        # 用户显式指定但不存在，直接报错（不静默回退）
        raise ConfigError(f"配置指定的字体不存在: {p}")

    # 内置字体
    builtin = _builtin_font_path(config)
    if builtin.exists():
        return builtin

    # 系统字体回退
    for candidate in _SYSTEM_FONT_CANDIDATES:
        if Path(candidate).exists():
            return Path(candidate)

    raise ConfigError(
        "未找到可用的 CJK 字体。请：\n"
        "  1. 下载 Noto Sans CJK SC 放到 .models/fonts/\n"
        "  2. 或在配置中指定 font_path\n"
        "  3. 或安装系统 CJK 字体（如 simhei.ttf）"
    )


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """浅合并：override 覆盖 base。"""
    out = dict(base)
    out.update(override)
    return out


def load_config(workspace_override: Path | None = None) -> AppConfig:
    """加载配置：默认值 < 用户配置 < 工作区配置。

    workspace_override 显式指定工作区配置文件路径（用于测试）。
    """
    data: dict[str, Any] = {}

    user_path = _user_config_path()
    if user_path.exists():
        try:
            with user_path.open("rb") as f:
                data = _merge(data, tomllib.load(f))
        except (OSError, tomllib.TOMLDecodeError) as e:
            raise ConfigError(f"读取用户配置失败 {user_path}: {e}") from e

    ws_path = workspace_override or _workspace_config_path()
    if ws_path.exists():
        try:
            with ws_path.open("rb") as f:
                data = _merge(data, tomllib.load(f))
        except (OSError, tomllib.TOMLDecodeError) as e:
            raise ConfigError(f"读取工作区配置失败 {ws_path}: {e}") from e

    cfg = _dict_to_config(data)
    # V1.18.1：旧版 "white" 已重命名为 "solid_fill"，检测到旧值时直接报错，
    # 引导用户修改配置文件，避免静默回退导致行为不一致
    if cfg.inpainter == "white" or cfg.inpainter_name == "white":
        raise ConfigError(
            '"white" 已在 V1.18.1 重命名为 "solid_fill"，请修改配置文件中的 '
            'inpainter / inpainter_name 字段为 "solid_fill" 或 "dominant_fill"'
        )
    # 透明迁移：旧版 TOML 仅写 web_root，加载时若 web_roots 为空则把 web_root 补到首位，
    # 避免老用户升级后 web_roots 丢失导致 Web 工作台找不到根目录
    if not cfg.web_roots and cfg.web_root:
        cfg.web_roots = [cfg.web_root]
    # V1.19.0：clamp translation_timeout 到合法值
    if cfg.translation_timeout not in (2, 8, 20):
        if cfg.translation_timeout < 5:
            cfg.translation_timeout = 2
        elif cfg.translation_timeout < 15:
            cfg.translation_timeout = 8
        else:
            cfg.translation_timeout = 20
    return cfg


def save_config(
    config: AppConfig,
    target: str = "workspace",
    workspace_override: Path | None = None,
) -> Path:
    """保存配置到指定位置。

    target: "user" | "workspace"
    返回实际写入的路径。
    """
    if target == "user":
        path = _user_config_path()
    elif target == "workspace":
        path = workspace_override or _workspace_config_path()
    else:
        raise ConfigError(f"未知配置目标: {target}")

    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("wb") as f:
            tomli_w.dump(config.to_dict(), f)
    except OSError as e:
        raise ConfigError(f"写入配置失败 {path}: {e}") from e
    return path


def _dict_to_config(data: dict[str, Any]) -> AppConfig:
    """从 dict 构造 AppConfig，未知字段塞入 extra。"""
    known = {f for f in AppConfig.__dataclass_fields__}
    known_data = {k: v for k, v in data.items() if k in known and k != "extra"}
    extra = {k: v for k, v in data.items() if k not in known}
    return AppConfig(**known_data, extra=extra)


def ensure_hf_home(config: AppConfig) -> None:
    """确保 HF_HOME 环境变量指向配置目录（在加载模型前调用）。

    同时设置 HF_ENDPOINT 指向国内镜像，避免直连 huggingface.co 超时。
    仅在未手动设置时覆盖，尊重用户已有环境变量。
    """
    hf_home = config.effective_hf_home()
    hf_home.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("HF_HOME", str(hf_home))
    # 同时设置 TRANSFORMERS_CACHE 兼容旧版
    os.environ.setdefault("TRANSFORMERS_CACHE", str(hf_home / "transformers"))
    # 国内镜像：huggingface.co 直连通常超时，hf-mirror.com 是官方推荐镜像
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
