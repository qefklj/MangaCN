# MangaCN

日文漫画本地化汉化工具：**OCR 提取 → LLM 翻译 → 嵌字回填**，支持批量处理、本地 LLM 与 OpenAI 兼容 API、Web 工作台可视化校对。

## 功能特性

### 核心流水线
- **OCR 提取**：基于内嵌的 comic-text-detector 自定义 TextDetector 实现文字检测 + manga-ocr 文字识别，支持竖排/横排自动检测；VL OCR 支持 Ollama（本地多模态模型）和 OpenAI 兼容 API（云端 VL 模型）双模式调用（V2.3.0）
- **倾斜文本检测**（V2.2.2）：CTD 检测后用 PP-OCRv6Det 检测倾斜文本（如 SFX 特效字），自动丢弃包含倾斜文本的检测框，避免倾斜文本翻译后难以嵌字
- **LLM 翻译**：Ollama 本地大模型 或 OpenAI 兼容 API（DeepSeek / Qwen / GPT / Kimi），故事级上下文 + 分块摘要保证跨页连贯
- **嵌字回填**：整图修复（合并所有 bbox 单次推理，消除逐块接缝）+ CJK 文字渲染（竖排/横排自适应、黑白双层描边）
- **断点续做**：每阶段状态写入 `project.json`，中断后从上次位置继续

### Web 工作台
- 目录树浏览 + 检索 + 批量处理（多章节并发）
- 流程模块化：3 阶段开关（提取 / 翻译 / 嵌字并导出）+ 阶段间暂停校对
- 校正分屏布局：缩略图条带 + 大图画布（bbox 可视化编辑）+ 块列表侧边栏，图块双向高亮联动
- 翻译校对 + 块级编辑 + OCR 校对模式（j/k 导航 + 单块重新 OCR/翻译/嵌字）
- 嵌字前后对比滑块 + 嵌字调整模式
- 多根目录管理（列表化切换/删除/添加漫画库）
- 导出命名自定义（prefix + 原名 + suffix）
- **SSE 实时推送**：任务状态变化实时推送（V1.17.11 起替换 2s 短轮询，延迟降至接近 0）

### 嵌字能力
- **整图修复**：合并所有文字块 bbox 为单个 mask，单次推理修复整图（V1.17.10 起）
- **大图分块修复**（V1.18.2）：原图总像素 > 1048576 时切换为 bbox 为单位的分块修复，避免整图缩放导致 97% 信息损失；小 bbox 贪心合并最近邻加速，bbox 3 档分级处理，档 3 整数比例缩放 + Topaz Gigapixel AI 超分回原像素
- **无字版项目嵌字**：选择无字版项目作为嵌字底图，按文件名对应原图嵌字，跳过背景修复
- **保留无字版中间产物**：勾选后嵌字时将修复后的无字版底图保存到导出目录 `clean/` 子目录
- **描边字体**：黑白双层描边，无背景修复也能在任何底色上清晰可读
- **块级调整**：位置/字体/描边可单块覆盖，支持同项目混排多种字体

### 修复后端
| 后端 | 体积 | 依赖 | 适用场景 |
|---|---|---|---|
| `solid_fill`（默认） | 0 | 无 | 背景色检测填充，零依赖首选；V1.18.1 起升级为「避开四角 + mean」采样，对气泡黑线鲁棒 |
| `dominant_fill` | 0 | 无 | 背景众色填充，零依赖；32³ 量化众数，适合网点/纹理背景 |
| `grid_fill` | 0 | 无 | 网格背景填充（V1.18.6）；自相关检测网格周期 + 四方向逐层拷贝原背景，完整保留 screentone 周期 |
| `lama_mpe` | 52MB | onnxruntime | LaMa fp32 ONNX，漫画文字擦除首选 |
| `lama_large` | 200MB | onnxruntime | LaMa large ONNX，复杂背景兜底 |
| `big_lama_manga` | ~100MB | torch | 漫画特化 LaMa TorchScript，线稿/网点还原优化 |
| `lama_manga` | ~200MB | onnxruntime | 漫画特化 LaMa ONNX（512×512 固定输入） |
| `lama_manga_dynamic` | ~200MB | onnxruntime | 漫画特化 LaMa ONNX（动态输入，原图分辨率推理） |
| `sd_inpainting` | ~2.7GB | diffusers + accelerate + torch | Anything V4.0 + LCM-LoRA 扩散修复，能生成更丰富背景细节；6 步 LCM 加速推理（V2.3.5）。V2.3.6 起可作游离文字（sfx）专用后端。V2.3.8.2 起放弃环带颜色预填充，改用纯 mask 精确修复/贴回，新增 use_lcm_lora 开关。V2.3.8.5 起推理蒙版与贴回蒙版分离，扩边最小 56px、分割重叠 72px。V2.3.8.6 起推理/贴回蒙版统一使用设置页「SD 蒙版膨胀系数」（长边比例 0.015 ≈ 27px 或固定像素），覆盖背景边缘给 SD 提供生成锚点消除灰色。V2.3.9 起修复后检测修复区域是否出现纯色/慢渐变色块，检测到则用 9 组参数（CFG 引导强度 × 重绘幅度）依次重修复（步数不变），通过即采用该次结果；9 组全失败回退首次结果，并在状态栏声明「含色块」 |

权重自动下载到 `.models/inpainting/` 目录，首次使用时联网拉取。非 solid_fill 后端首次加载失败时自动回退到 solid_fill 并记录 warning。

#### SD 扩散修复（V2.3.5 `sd_inpainting`）

`sd_inpainting` 后端基于 Stable Diffusion 1.5 架构（Anything V4.0 inpainting 模型），配合 LCM-LoRA 实现快速推理：

- **LCM-LoRA 加速**：4-8 步推理（推荐 6 步），相比默认 20-50 步 DDIM 快 3-5 倍
- **CFG 引导**：1.0-2.0（推荐 1.5，超过 2.0 可能崩坏）
- **修复提示词**：可配置 prompt 指导背景生成方向（如 `"anime background, clean, no text"`）
- **按文字 mask 修复**（V2.3.5.6，V2.3.8.2 覆盖单块 fill）：SD 推理 mask 与贴回仅覆盖文字区域，canvas 其余部分保留作上下文条件，不整 bbox 重绘/贴回。V2.3.8.4 移除基于 mask 外接矩形尺寸的比例膨胀（原比例膨胀会把狭长 bbox 的 mask 放大到覆盖整个 bbox，造成"bbox+上下文级"）。V2.3.8.5 起**推理蒙版与贴回蒙版分离**（蒙版仅覆盖笔画时 SD 在纯文字区域生成灰色，类似 webui 蒙版需涂大一些），扩边最小 56px、分割重叠 72px。**V2.3.8.6 起推理蒙版与贴回蒙版统一使用设置页「SD 蒙版膨胀系数」**：模式可选「按图片长边比例」（默认 0.015，1920 长边 ≈ 27px）或「固定像素」（默认 27px），膨胀后覆盖背景边缘给 SD 提供生成锚点，同时运用于推理与贴回（贴回另带 2px 羽化，严格限于文字区域不覆盖上下文）。SD 各路径（整图/Canvas 管线/单块重嵌）统一生效 |
- **适用场景**：气泡外特效字区域修复，需要生成背景细节时优于 LaMa 系列
- **模型路径**：`.models/inpainting/anything-4.0/`（Anything V4.0 模型）+ `.models/inpainting/lcm-lora-sdv1.5/`（LCM-LoRA 权重）
- **配置参数**（`config.toml` 或设置页「嵌字配置」→「SD 修复参数」分组）：
  - `sd_num_steps`：LCM 推理步数（4-8，推荐 6，再多反而变糊）
  - `sd_guidance_scale`：CFG 引导强度（1.0-2.0，推荐 1.5，超过 2.0 必崩）
  - `sd_prompt`：修复提示词（指导背景生成方向，英文效果最佳）
  - `sd_denoise`（V2.3.6，V2.3.8.2 放弃预填充）：SD 重绘强度（0.1-2.0，默认 0.6）。V2.3.8.2 起不再做环带颜色预填充（实测预填充让 SD 结果模糊：低 denoise 下保留预填充的平滑插值、无纹理细节），直接以原图为输入从噪声 latent 重绘。配置上限 2.0 供误配容错，推理层按 diffusers 语义 clamp 到 1.0（>1.0 等同完全重绘）。推理时按 `max(steps, ceil(steps/denoise))` 补偿去噪步数，保证低 denoise 时重绘质量不缩水
  - `use_lcm_lora`（V2.3.8.2）：是否加载 LCM-LoRA 加速（默认 True，4-8 步）；False 时用模型自带调度器（DDIM 系，需 20-50 步）
  - `sd_mask_dilate_mode` / `sd_mask_dilate_ratio` / `sd_mask_dilate_px`（V2.3.8.6）：SD 蒙版膨胀系数，推理蒙版与贴回蒙版统一使用。mode=`ratio` 时按图片长边比例膨胀（默认 0.015，1920 长边 ≈ 27px，范围 0.001-0.2）；mode=`fixed` 时固定像素膨胀（默认 27px，范围 0-200）。覆盖背景边缘给 SD 提供生成锚点，避免蒙版仅覆盖笔画时生成灰色。V2.3.8.7 修复 Web 端透传缺失：此前该参数未从 task_manager 透传至 run_full_pipeline/embed，Web 启动任务时因 TypeError 静默失败（日志停在创建检测器后，前端一直显示运行中）
  - `sd_color_block_detect`（V2.3.9）：是否启用修复后色块检测与重修复（默认 True）
  - `sd_color_block_guidances`：色块重修复尝试的 CFG 引导强度序列（默认 [1.1, 1.5, 1.9]，范围 1.0-2.0）
  - `sd_color_block_denoises`：色块重修复尝试的重绘幅度序列（默认 [0.6, 0.8, 1.0]，范围 0.1-1.0）
  - `sd_color_block_grad_threshold`：色块检测平滑度阈值（灰度 Laplacian 梯度，默认 10，范围 1.0-50.0）
  - `sd_color_block_area_ratio`：平滑像素占比阈值（≥ 此值判为色块，默认 0.7，范围 0.1-1.0）
  - `sd_color_block_min_side`：最小检测区域边长（px，默认 32，范围 8-128）
  - **色块检测与重修复机制**（V2.3.9）：检测区域 = 该块实际参与 SD 推理/贴回的 mask 区域（文字 mask + SD 膨胀，一般大于 bbox）；以平滑度 + 面积占比判定（纯色块/慢渐变块 → 色块；网点/线条等纹理 → 非色块）；每次修复后检测，检出则按 CFG 引导强度 × 重绘幅度 3×3 共 9 组参数依次重修复（步数不变），通过即停止并采用该次结果、丢弃原始结果，9 组全失败回退首次修复结果（不保留失败结果），并在状态栏声明「含色块」
- **设置页 UI**：修复后端下拉新增 `sd_inpainting` 选项；选中后「SD 修复参数」分组生效（其他后端忽略这些参数，工厂层吞掉）
- **依赖安装**：`pip install -e ".[sd]"`（需先安装 torch，包含 peft 用于 LCM-LoRA 加载）
- **VRAM 占用**：FP16 精度约 2.7GB（与 LaMa 系列共享模块级单例，不并发加载）

#### 文字类型路由（V2.3.6 双后端）

V2.3.6 起嵌字阶段按文字类型将块拆分为两组，各用独立修复后端：

- **判定**（提取阶段自动）：bbox 去四角（复用 `solid_fill_corner_trim_ratio`，默认 0.2）后中心采样区外扩 3 像素（V2.3.8，采到更多文字边缘外的真实背景）→ 排除文字 mask（膨胀 5×5）→ 计算背景 RGB 三通道值域差 **max-min，任一通道差 > 30 判复杂背景（sfx），否则判纯色/网格/接近纯色背景（dialogue）**（V2.3.8：由原 std 均值阈值 20 改为直接硬算通道值域差，阈值默认 30）。判定结果写入 `TextBlock.text_type`（V2.3.7 起持久化到 project.db blocks 表，此前因缺列导致嵌字阶段读回为 None、全部块被归入 sfx）。
- **路由**（嵌字阶段）：dialogue 块走 `dialogue_inpainter`（默认 `dominant_fill`，背景纯色/网格用 fill 类高效擦除）；sfx 块走 `sfx_inpainter`（默认空 = 沿用 `inpainter_name`，复杂背景建议 lama/sd 修复）。两组分别调用 `fill_many`，mask 与贴回逻辑不变。
- **强制覆盖**：`text_type_override`（auto / dialogue / sfx，默认 auto）可跳过判定强制归组，适合判定不准确或只处理单一类型的场景。
- **配置参数**（`config.toml` 或设置页「嵌字配置」→「文字类型路由」分组）：
  - `dialogue_inpainter`：气泡内文字修复后端（默认 `dominant_fill`）
  - `sfx_inpainter`：游离文字修复后端（空 = 跟随主 `inpainter_name`）
  - `text_type_override`：强制覆盖（auto / dialogue / sfx）

#### 网格背景填充（V1.18.6 `grid_fill`）

`grid_fill` 后端专为**规律网点 / 排线背景**设计（漫画 screentone 是日漫标准工艺，占绝大多数背景）：

- **自相关周期检测**：对 bbox 外围环带像素做归一化自相关，在基频周期处出现峰值（接近 1.0），不受方波谐波干扰（弃用 FFT，因方波信号频谱谐波丰富，短样本基频易被谐波盖过）
- **四方向逐层向内拷贝**：每层填充一个"回字形"环，从 bbox 外侧上/下/左/右各取一条像素带向内推进；拷贝的是**原始背景像素**（非已填充像素），保证网格周期完整保留
- **边界处理**：bbox 紧贴图像边缘时优先从对面外部取像素（翻转保持网格方向），仅当四边都无外部（覆盖整图）时退化为内部镜像
- **退化策略**：纯色背景或样本不足时（环带像素数 < 32）返回周期 0，退化为单色填充
- **手动周期覆盖**：`grid_fill_period > 0` 时跳过自相关检测，直接使用手动指定值（最小保护为 2）

适用场景：规律网点 / 排线 / 斜线网格背景；不适用于强烈渐变背景（后续版本可能引入扩散方案 A 作为备选）

#### 大图分块修复（V1.18.2）

LaMa 系列后端（`lama_mpe` / `lama_large` / `big_lama_manga`）对原图总像素 > `large_image_threshold`（默认 1048576）的图像切换为 bbox 分块修复，避免整图缩放导致信息损失。

**bbox 3 档分级处理**（基于 bbox 长 + 宽）：
- **档 1**（长宽均 ≤ 683）：从 bbox 中心扩至 1024×1024 单次推理
- **档 2**（长或宽 > 683 且长+宽 ≤ 1400）：保比扩边至接近 1048576 像素，分辨率对齐 8
- **档 3**（长+宽 > 1400）：先扩边 1/3（每方向 1/6）增加上下文 → 凑 8 倍数 → 整数比例缩放 k 倍至长+宽 ≤ 1400 → 走档 2 推理 → Topaz Gigapixel AI 超分回原尺寸

**像素保持硬约束**（避免丢像素）：
1. source 宽高整除 k（`w%k==0` 且 `h%k==0`）
2. crop 宽高整除 k
3. source 在 crop 中的位置整除 k（`(sx1-cx1)%k==0`）
4. Topaz 超分用 `--width` / `--height` 精确指定原尺寸，零像素误差

无法整除时优先向外扩 bbox 凑整；clamp 截断后向 source 内部反方向调整；极端边界情况向内缩 source 到 k 的倍数。绝不抛异常、绝不丢像素。

**小 bbox 合并**：长+宽 ≤ 720 的 bbox 按中心点欧氏距离贪心合并最近邻，合并后长+宽 ≤ 1400 进入处理流程，> 1400 放弃合并回退单 bbox（合并仅为加速，贴回仍按原 bbox）。

**Topaz Gigapixel AI 配置**：档 3 超分需要 `topaz_exe_path` 指向 `Gigapixel` 可执行文件路径，留空时档 3 会跳过超分（仅用 resize 还原，可能有像素误差）。CLI 调用 `--width` / `--height` 精确指定输出尺寸，`-q` 静默模式，超时默认 300 秒。

#### 填充扩边比例（V1.18.6 `fill_expand_ratio`）

V1.18.6 新增 `fill_expand_ratio` 配置项，**仅控制修复后填回范围**，与已移除的「修复扩边比例」（影响采样和推理）语义不同：

- 默认 `0.05`（5%），贴回时 bbox 向外扩 5%（如 100×100 → 110×110，clamp 到图像边界）
- 用于消除 bbox 边缘残留的文字点（OCR bbox 未完全包住文字时）
- 采样区域与推理区域仍按原 bbox 计算，不受此参数影响
- 所有修复后端（`solid_fill` / `dominant_fill` / `grid_fill` / LaMa 系列）均支持；`grid_fill` 后端扩边部分按网格周期延伸拷贝

#### Mask 引导 OCR（V1.19.0）

V1.19.0 引入 mask 引导 OCR 机制，提升 OCR 识别精度：

- **原理**：`comic_text_detector` 模型输出与原图同尺寸的 `mask_refined`（255=文字像素，0=背景），V1.19.0 利用该 mask 在 OCR 识别时将背景像素置白，仅保留文字区域，减少网点/气泡边缘噪声干扰
- **配置**：`ocr_use_mask=True`（默认开启），`ocr_mask_dilate=5`（默认膨胀 5 像素覆盖 bbox 边缘）
- **存储**：mask 以单通道 PNG 存储在 `.manga_translator/masks/{image_stem}/`，元数据写入 SQLite（`.manga_translator/cache.db`）
- **嵌字贴回**：所有修复后端（LaMa 系列 + `solid_fill` / `dominant_fill` 颜色填充）在贴回时使用 mask + 膨胀范围替代完整 bbox，精确覆盖文字像素（V2.0.4.4 起颜色填充后端与 LaMa 后端统一行为）
- **mask 按 bbox 分割（V2.1.0.1）**：`detector.detect()` 为每个 `TextRegion` 从整图 `mask_refined` 裁剪出 bbox 范围内的独立 mask（整图尺寸，仅 bbox 内有文字像素），不再共享整图合并 mask。修复前所有 block 共享同一张整图 mask，`save_mask` 把同一张 mask 保存为各 block 的文件，嵌字时 `mask_to_fill_bbox` 的 `getbbox()` 返回整图所有文字的外接矩形，导致所有 block 填回同一大区域、译文堆叠。修复后每个 block 的 `getbbox()` 返回自身文字在整图中的精确外接矩形
- **向后兼容**：旧项目 `mask_path=None` 时自动回退到 bbox + `fill_expand_ratio` 行为；旧项目 mask 文件为修复前的整图合并 mask，重新提取后才会生成分割 mask

#### 倾斜文本检测（V2.2.2）

V2.2.2 在 classic 流程的 CTD 检测后新增倾斜文本检测步骤，用 PP-OCRv6Det 检测倾斜文本（SFX 特效字等），自动丢弃包含倾斜文本的检测框：

- **判定逻辑**：PP-OCRv6Det 检测文本多边形（关闭 unclip 扩张，使用原始 contour），对每个多边形调用 `cv2.minAreaRect` 计算角度；角度既不接近 0°（水平）也不接近 -90°（竖排）的文本视为倾斜（默认阈值 5°，可配置）
- **bbox 丢弃**：记录所有倾斜文本的中心坐标，遍历 CTD 检测到的 bbox，若 bbox 包含任意倾斜文本中心坐标则丢弃该 bbox 及其 mask
- **配置**：`enable_skew_detection`（开关，默认开启）、`skew_angle_threshold`（角度阈值，默认 5.0°，范围 [0, 45]）
- **Web UI**：设置页「OCR 配置」分组新增「启用倾斜文本检测」开关 + 「倾斜角度阈值」输入框
- **模型位置**：`.models/detection/PP-OCRv6_medium_det/PP-OCRv6_medium_det.onnx`（60MB，ONNX Runtime GPU 推理）
- **性能开销**：每张图额外一次 PP-OCRv6Det 推理（GPU 约 0.15-0.3s，CPU 约 1-2s）

#### ONNX CTD GPU 推理（V2.2.2.2）

V2.2.2.2 将 comic-text-detector 的 ONNX 推理后端从 `cv2.dnn` 改为 `onnxruntime`，支持 GPU 加速：

- **问题背景**：pip 安装的 `opencv-python` 默认不编译 CUDA 支持，`cv2.dnn.readNetFromONNX` 只能 CPU 推理（约 0.83s/张），远慢于 PT 版本（GPU 约 0.10s/张）。PT 模型依赖 torch 版本，存在兼容性风险（"不安全"）
- **方案**：`TextDetBaseDNN` 改用 `onnxruntime.InferenceSession` + `CUDAExecutionProvider`，与项目已有的 `onnxruntime-gpu` 共用推理环境。`preprocess_img` 同步调整：CHW 转换 + /255 归一化总是执行（`to_tensor` 仅控制是否转 torch tensor）
- **输出顺序**：`cv2.dnn` 某些版本会反转 seg/det 输出（`inference.py` 中 `if self.backend == 'opencv'` 分支修正）；`onnxruntime` 按 ONNX 模型定义顺序输出 `[blk, seg(1ch), det(2ch)]`，无需顺序修正，`backend` 标记为 `'onnxruntime'`
- **性能对比**（六张测试图稳态推理）：

  | 后端 | 平均耗时 | 设备 |
  |---|---|---|
  | PT (torch) | 0.097s/张 | GPU (CUDA) |
  | ONNX (onnxruntime) | 0.096s/张 | GPU (CUDAExecutionProvider) |
  | ONNX (cv2.dnn) | 0.825s/张 | CPU |

- **检测精度**：ONNX GPU 与 PT GPU 的 bbox 数量在六张测试图上完全一致，且比 ONNX CPU（cv2.dnn）的浮点精度差异更接近 PT 版本
- **模型位置**：`.models/detection/comic-text-detector-onnx/comic-text-detector.onnx`
- **修改文件**：`infrastructure/vendored/comic_text_detector/basemodel.py`（`TextDetBaseDNN`）、`infrastructure/vendored/comic_text_detector/inference.py`（`TextDetector.__init__` + `preprocess_img`）

#### 默认 ONNX + 跨 class NMS 合并（V2.2.2.3）

V2.2.2.3 将默认检测模型从 PT 切换为 ONNX，并启用跨 class NMS 合并重叠文本框：

- **默认使用 ONNX**：`Detector._resolve_model_path` 查找顺序改为 ONNX → PT → 下载。优先加载 `.models/detection/comic-text-detector-onnx/comic-text-detector.onnx`，仅当 ONNX 不存在时回退到 PT（`.models/comictextdetector.pt`）。PT 相关代码和模型保留，但不再默认调用
- **问题背景**：YOLO 检测器对同一文本区域可能输出不同 class（如 `ja` 和 `eng`），默认 per-class NMS（`agnostic=False`）不会合并不同 class 的重叠框，导致多列文本被拆成多个框（如 078.jpg 左侧 4 列竖排文本被检测成 3 个重叠框）
- **方案**：`postprocess_yolo` 新增 `agnostic` 参数（默认 `True`），`TextDetector.__init__` 新增 `nms_agnostic` 参数（默认 `True`），传给 `non_max_suppression`。`agnostic=True` 时 NMS 跨 class 合并，IoU 超过阈值的框不论语言都会被抑制
- **参数微调说明**：调整 `nms_thresh` 或 `conf_thresh` 的 2% 数值无效（per-class NMS 对不同 class 的框不互相抑制，与阈值无关），必须改用 `agnostic=True` 才能合并跨 class 重叠框
- **效果对比**（六张测试图）：

  | 图片 | 修改前 (per-class) | 修改后 (agnostic) | 变化 |
  |---|---|---|---|
  | 005.jpg | 2 | 2 | 无变化 |
  | 019.jpg | 5 | 5 | 无变化 |
  | 035.jpg | 5 | 5 | 无变化 |
  | 065.jpg | 5 | 5 | 无变化 |
  | 078.jpg | 8 | 6 | 左侧3个重叠框合并为1个 |
  | 105.jpg | 5 | 3 | 右侧3个重叠框合并为1个 |

- **修改文件**：`core/detector.py`（`_resolve_model_path`）、`infrastructure/vendored/comic_text_detector/inference.py`（`TextDetector.__init__` + `postprocess_yolo` + `__call__`）

#### bbox 重叠合并（V2.2.3）

V2.2.3 将 V2.0.4.3 的「大框覆盖小框时删除小框」策略改为「取并集合并为大框」，避免小框文字在嵌字阶段丢失：

- **问题背景**：V2.0.4.3 的抑制策略在 `bbox_contain_threshold ≥ 0.8` 时直接删除被覆盖的小框，但小框可能包含独立文字内容（如多列竖排文本的相邻列），删除后文字在嵌字阶段完全丢失
- **合并策略**：检测完成后用并查集（Union-Find）处理连锁合并——当大框覆盖小框面积占小框面积 ≥ `bbox_contain_threshold` 时，将两框归为同一组；A 和 B 重叠 → 合并为 AB，AB 又和 C 重叠 → 合并为 ABC。最终每组取所有子框的并集 bbox（`min(x1,y1)` / `max(x2,y2)`）作为一个新框，删除原来互相覆盖的子框
- **mask 合并**：合并后的新框 mask 取所有子框 mask 的并集（`np.maximum`），确保合并后 mask 覆盖所有子框的文字区域
- **阅读顺序保持**：合并后的框放在组内首个框（最小原始索引）的位置，维持整体从上到下、从右到左的阅读顺序
- **配置**：`bbox_contain_threshold` 字段，范围 `[0.5, 1.0]`，默认 `0.5`（V2.0.4.3 默认 `0.8` 已下调）
  - `0.5`：50% 重叠即合并（默认，兼顾稳定性与文字保留）
  - `1.0`：仅完全包含才合并（最保守）
  - 非法值自动回退默认 `0.5`（不抛错，避免项目卡死）
  - 设置页「bbox 重叠合并阈值」数值输入框
  - CLI `--bbox-contain-threshold` 参数覆盖
- **改动范围**：
  - `core/detector.py`：`_suppress_overlapping` 重命名为 `_merge_overlapping`，实现并集合并策略；`Detector.__init__` 默认 `contain_threshold=0.5`；`detect()` 末尾调用 `_merge_overlapping`
  - `config.py`：`bbox_contain_threshold` 默认值 `0.8 → 0.5`；clamp 范围 `[0.5, 1.0]`，非法值回退 `0.5`
  - `pipeline/extract.py`：`extract()` / `reextract_image()` / `reextract_all_images()` 默认 `bbox_contain_threshold=0.5`
  - `pipeline/runner.py`：`run_full_pipeline()` 默认 `bbox_contain_threshold=0.5`
  - `web/schemas.py`：`PipelineConfig` / `ConfigResponse` 默认 `bbox_contain_threshold=0.5`
  - `web/task_manager.py`：`_run_pipeline` 默认值 `0.5`
  - `web/static/modules/project-tree.js`：`buildPipelineConfigFromGlobal` 默认值 `0.5`
- **测试验证**：
  - 单元测试：8 个 `_merge_overlapping` 测试（合并、不合并、连锁合并、空列表、单框、嵌套、顺序保持）
  - 六张测试图验证：均无重叠 bbox，未触发合并（正确行为，合并在需要时才触发）
  - 核心模块回归：669 个测试全通过

#### VL OCR 双模式配置（V2.3.0）

V2.3.0 为 VL OCR 后端（qwen3_vl_4b / qwen3_vl_8b）增加与 LLM 翻译一致的双模式配置页，支持通过 Ollama 调用本地 VL 模型或通过 OpenAI 兼容 API 调用云端 VL 模型：

- **双模式引擎**：`vl_backend` 可选 `ollama`（默认，调用本地 Ollama `/api/chat`）或 `api`（调用 OpenAI 兼容 `/v1/chat/completions`，如 Qwen-VL DashScope、GPT-4o、Gemini 等）
- **独立 base_url**：`vl_ollama_url` 完全独立于全局 `ollama_url`，VL OCR 不再复用 LLM 翻译的 Ollama 地址，互不影响
- **API 模式配置**：`vl_api_key`（API Key）、`vl_api_base_url`（OpenAI 兼容地址）、`vl_api_model`（模型名）
- **模型下拉选择器**：Ollama 模式下点击 ▼ 按钮拉取 `vl_ollama_url` 的可用模型列表
- **测试连接**：Ollama 模式返回模型列表，API 模式验证连通性（GET /v1/models）
- **采样参数映射**：`vl_num_predict` 在 API 模式映射为 `max_tokens`，`vl_repeat_penalty` 仅 Ollama 模式生效
- **图片传输**：API 模式使用 data URL（`data:image/jpeg;base64,...`）传输图片，所有 OpenAI 兼容 API 均支持
- **配置位置**：设置页「OCR 配置」区域，仅当 OCR 后端选择 qwen3_vl_4b / qwen3_vl_8b 时显示
- **破坏性变更**：V2.3.0 之前 VL OCR 复用 `cfg.ollama_url`，升级后改用 `cfg.vl_ollama_url`（默认值与全局相同）。若曾自定义 `ollama_url` 期望 VL 复用，需在 `vl_ollama_url` 中单独配置

#### 翻译 JSON 解析诊断与正则错位修复（V2.1.0.2）

V2.1.0.2 修复翻译结果解析的两个问题并增加诊断能力：

- **正则错位匹配修复**：`_extract_items_by_regex` 的 `.*?` 改为 `(?:(?!"id"\s*:\s*").)*?`（负向先行断言），确保 id 与 translation 之间不跨越下一个 `"id"` 字段。修复前当某 block 译文含未转义 ASCII 双引号（如 `"translation": "他说"你好"吗"`）时，`.*?` 会回溯跨越到下一个 block 的 translation 字段，导致 id 与译文错位（张冠李戴），比丢失更严重。修复后该 block 整体匹配失败（丢失而非错位），配合诊断日志可精准定位
- **诊断日志增强**：正则提取不完整时记录：
  - 未匹配的 block id 列表（排序，便于对照 project.json）
  - LLM 原始输出前后 500 字符片段（排查 LLM 漏输出 / 输出截断 / 格式错误）
  - 空译文 id（LLM 返回了空字符串译文）
  - 未知 id（LLM 编造了 expected_ids 中不存在的 id）
  - 「id 在文本中存在但 translation 字段匹配失败」警告（典型原因：译文含未转义 ASCII 双引号）
- **排查流程**：日志出现 `JSON 解析失败，正则逐项提取 N/M 项` 时，查看同批次 warning 日志：
  - 若有「translation 字段匹配失败」→ LLM 译文含未转义引号，可考虑在 prompt 中强化引号转义要求
  - 若未匹配 id 不在 LLM 输出中 → LLM 漏输出，检查 num_predict 是否截断或重试
  - 若有空译文 id → LLM 返回了空译文，该 block 标记为 failed 可单块重翻

#### LaMa 后端工厂参数过滤修复（V2.1.0.3）

V2.1.0.3 修复选择 LaMa 系列后端（`lama_mpe` / `lama_large` / `big_lama_manga`）时嵌字阶段报 `TypeError: ...__init__() got an unexpected keyword argument 'corner_trim_ratio'` 的问题：

- **根因**：`embed.py` 调用 `create_inpainter` 时统一传入所有后端的参数（`corner_trim_ratio` / `ring_ratio` / `manual_period` / `interval_ratio` / `large_image_threshold` 等），`_create_solid_fill` / `_create_dominant_fill` / `_create_grid_fill` 用 `**kwargs` 吞掉了无关参数，但 `_create_lama_mpe` / `_create_lama_large` / `_create_big_lama_manga` 直接 `**kwargs` 透传给构造函数，LaMa 构造函数不认识颜色填充/grid_fill 专属参数导致 `TypeError`
- **修复**：`factory.py` 的三个 LaMa 系列 `_create_*` 函数改为显式声明 LaMa 支持的参数（`models_dir` / `device` / `large_image_threshold` / `bbox_side_threshold` / `bbox_merge_threshold` / `bbox_sum_threshold` / `topaz_exe_path`），用 `**kwargs` 吞掉其余参数，与颜色填充后端的 `_create_*` 函数保持一致风格

#### mask 形状填充修复（V2.1.0.4）

V2.1.0.4 修复嵌字填回阶段直接矩形填充、未使用 mask 形状与膨胀参数的问题：

- **根因**：`embed.py` 的 `embed()` / `_embed_image()` 未将 `mask_dilate_px` 参数传递给 `inpainter.fill_many()`，所有后端（SolidFill / DominantFill / GridFill / LaMa 系列）的 `mask_dilate_px` 恒为默认值 0，`compute_total_dilate_px` 仅计算 `fill_expand_ratio` 转换的像素，mask 膨胀不生效；同时 `_InpainterWithFallback.fill_many` 缺少 `mask_dilate_px` 参数，LaMa 系列后端经包装器调用时该参数被丢弃
- **三阶段填充逻辑**（V2.1.0.4 完整实现）：
  1. **mask 形状**：`load_and_dilate_mask` 加载 mask 文件，按非零像素形状决定填回区域（非矩形）
  2. **mask_dilate_px 膨胀**：`compute_total_dilate_px(mask_dilate_px, fill_expand_ratio, bbox)` 将 `mask_dilate_px` 与 `fill_expand_ratio` 转换的像素相加，作为 mask 形态学膨胀核大小
  3. **fill_expand_ratio 扩边**：mask 缺失时回退 bbox + `fill_expand_ratio` 矩形填充
- **修复点**：
  - `embed.py`：`embed()` 和 `_embed_image()` 新增 `mask_dilate_px` 参数，调用 `fill_many` 时传入
  - `runner.py`：`embed()` 调用传 `mask_dilate_px=ocr_mask_dilate`（默认 5）
  - `task_manager.py`：`_run_embed` 从 cfg 读取 `ocr_mask_dilate` 传给 `embed()`
  - `factory.py`：`_InpainterWithFallback.fill_many` 新增 `mask_dilate_px` 参数并透传给被包装后端
  - `base.py`：新增 `compute_total_dilate_px` 和 `load_and_dilate_mask` 辅助函数
  - `_color_base.py` / `grid_fill.py` / `_large_image_mixin.py`：`fill_many` 使用 `load_and_dilate_mask` 按 mask 形状填充
- **向后兼容**：`mask_dilate_px=0` 时不膨胀 mask，行为与修复前一致；mask 缺失时回退矩形填充

#### 无字版预提取应用 + 嵌字跳过修复 + 文字块保存按钮（V2.1.1）

V2.1.1 修复无字版项目使用的三个问题：

- **未提取即可选择无字版并应用**：`PUT /api/projects/{leaf}/reference-project` 接口在当前项目无 `project.json` 时不再返回 404，改为创建最小 `Project`（`root_path` + `reference_project_path` + `stage=""`）持久化，使用户可在提取前配置无字版关联，提取+翻译完成后嵌字时自动生效
- **提取阶段保留预配置关联**：`extract()` 新建 `Project` 时 `load_project` 读取已有 `reference_project_path` 并继承，避免提取覆盖丢失预配置的关联
- **无字版项目未提取时正常嵌字**：`_load_reference_project` 在无字版目录无 `project.json` 时不再返回 None 回退原图，改为构造最小 `Project`（`root_path`=无字版目录）返回，使 `embed()` 的 `effective_skip_inpaint=True` 跳过 inpaint，按目录图片 stem 匹配底图嵌字（无字版项目没有字，不需要 OCR/修复）
- **文字块列表栏保存按钮**：校对侧栏 `#review-blocks-list` 每行操作区新增「保存」按钮，点击后调用 `patchBlock` 保存该行 `text` 和 `translation` 字段，成功后按钮短暂显示「已保存」反馈（1.5 秒），失败提示错误信息；保留现有失焦自动保存机制

#### 设置页 UI 重构与导出后缀修复（V2.1.2）

V2.1.2 重构设置页布局，新增字体白边开关、字体选择下拉、网格填充选项，统一命名规范：

- **设置页分区重命名**：「嵌字 · 基础」→「嵌字配置」，「嵌字 · OCR 与填充参数」→「OCR 配置」
- **参数归属调整**：填充后端参数（SolidFill / DominantFill / GridFill）和 LaMa 大图分块参数从「OCR 配置」移至「嵌字配置」，OCR 参数保留在「OCR 配置」
- **字体白边开关**：嵌字配置新增「字体白边」勾选框，开启后 `embed_stroke_width=2`，文字添加 2px 白色描边
- **字体选择下拉**：嵌字配置新增字体下拉选择器，从 `.models/fonts/` 扫描内置字体并显示中文名称（思源黑体/思源宋体/霞鹜文楷等），选中后自动填充 `.models/fonts/` 相对路径
- **网格填充选项**：修复后端下拉新增 `grid_fill` 选项
- **字段前缀**：摘要预算下限备注标注「200tokens 约 100 字中文下限...」，摘要预算上限备注标注「800tokens 约 400 字中文上限...」
- **导出后缀默认值**：`config.py` 和 `schemas.py` 统一默认值为 ` [klj机翻]`（带前导空格 + 方括号）

#### 批量执行阶段串行重构 + 状态栏 + inpainter 单例（V2.1.4）

V2.1.4 重构批量执行模型为「阶段串行 + 项目并发」，新增项目列表页持久化状态栏，inpainter 改为模块级单例：

- **批量勾选框生效 + 按钮改名**：项目列表页顶部按钮由「执行批量」改名为「批量执行」，三个阶段勾选框（提取/翻译/嵌字导出）在批量执行时强制覆盖项目内部 `stage_switches`，避免受详情页开关影响
- **阶段串行 + 项目并发模型**：
  - 执行顺序固定为 `extract → translate → embed`，按勾选阶段依次执行
  - 同一阶段内多项目并发（并发度由 `task_max_workers` 控制，默认 1 可调 1-3）
  - 每阶段全部项目完成后才进入下一阶段，便于阶段级统计聚合
  - VRAM 优势：同一时刻只跑一个阶段，模型类型单一，避免跨阶段 VRAM 叠加
- **项目并发度配置**：`config.toml` 新增 `task_max_workers`（默认 1，范围 1-3）；设置页「批量执行」分区新增「项目并发数」输入框。4070s 12GB 轻量配置支持 2-3 并发，调高会增加 VRAM 占用。**修改后需重启 Web 服务生效**
- **inpainter 模块级单例**：`infrastructure/inpainter/factory.py` 新增 `get_inpainter()` 函数，按后端名缓存实例。多项目共享同一 LaMa/solid_fill 实例，避免并发嵌字时 VRAM 线性增长。`onnxruntime.InferenceSession.run()` 线程安全，多项目可并发推理
- **线程安全懒加载**：`_lama_base.py` 的 `_get_session()` 和 `big_lama_manga.py` 的 Torch 模型加载均加 `threading.Lock` 双重检查锁，防止并发首次加载重复创建会话
- **embed.py 改用单例**：`pipeline/embed.py` 移除 `owns_inpainter` 标志和单项目 `close()` 调用，改为调用 `get_inpainter()`；单例生命周期由进程管理，不随单个项目结束
- **runner.py 诊断日志**：在 extract/translate/embed 三阶段的 `_stage_enabled()` 判断点和续做跳过点增加诊断日志，区分「阶段已禁用（stage_switches.X.enabled=False）」与「续做跳过（项目已提取，stage=...）」，便于排查「勾选框没生效」误判
- **项目列表页状态栏**：在 `#batch-progress-container` 下方新增 `#batch-result-panel` 持久化状态栏，按 extract → translate → embed 顺序展示最近一次批量执行结果，格式：
  ```
  ├ 提取阶段：8个成功，"测试本"回退3张，"测试本2"回退1张、失败1张
  ├ 翻译阶段：10个成功
  └ 嵌字导出阶段：9个成功，"测试本"失败2张
  ```
- **阶段级增量持久化**：批量状态存于 `~/.manga_translator/batch_status.json`，用户分 3 次批量执行（先提取、再翻译、再嵌字）时状态栏累积显示三阶段最新结果。新批量执行只覆盖其包含的阶段，未包含的阶段保留。支持「清空」按钮一键清除
- **新增 API 端点**：
  - `GET /api/projects/batch/status`：返回最近一次批量执行的阶段级聚合状态
  - `DELETE /api/projects/batch/status`：清空持久化批量状态
- **SSE 终态判断修复**：阶段串行模型下 `done/failed` 在每阶段开始时重置，SSE 事件流改为检查 `BatchStatus.finished` 字段判断终态，不再依赖 `done+failed>=total`
- **向后兼容**：旧 `batch_status.json` 不存在时返回空结构，状态栏自动隐藏

#### token_stats SQLite 迁移 + 并发写安全（V2.1.5）

V2.1.5 将 token_stats 从 JSON 文件迁移到 SQLite，解决 V2.1.4 阶段串行+项目并发模型下的并发写风险：

- **SQLite 持久化层**：新增 `storage/token_stats_store.py`，提供 `get_connection()`（每调用创建新连接，非单例）、`select_token_stats()`、`upsert_token_stats()`，支持 WAL 模式 + `BEGIN IMMEDIATE` 事务 + `busy_timeout` 保证写串行化
- **旧 JSON 自动迁移**：`token_stats.json` 在首次连接时自动迁移到 SQLite，成功后重命名为 `.json.bak`（保留回滚凭证）；迁移失败记录到 `schema_meta` 表，避免重复尝试
- **原子滑动平均更新**：`update_token_stats()` 的 load → compute → save 三步在 `BEGIN IMMEDIATE` 事务内原子执行，保证并发下不丢失数据
- **连接管理**：每次调用 `get_connection()` 创建新连接（`check_same_thread=False`），支持多线程并发事务；表结构创建（`CREATE TABLE IF NOT EXISTS`）每次连接都执行（幂等），旧 JSON 迁移仅执行一次
- **测试覆盖**：14 个测试覆盖 SQLite 读写、滑动平均、并发无数据丢失、旧 JSON 迁移、mock API 调用等场景
- **回滚说明**：回退到 V2.1.4 及之前的版本将失去 V2.1.5 的学习数据（SQLite → JSON 不反向转换）。如需保留数据，可在回滚前从 `token_stats.db` 手动导出

#### blocks+images SQLite 迁移 + 块级查询性能优化（V2.1.6）

V2.1.6 将 blocks 和 images 数据从 `project.json` 迁移到 SQLite，解决块级查询性能瓶颈和 JSON 全量写并发风险：

- **SQLite 持久化层**：新增 `storage/blocks_store.py`，提供 `get_connection()`（每调用创建新连接）、`load_all_images_with_blocks()`（按图片排序加载含 block 的完整数据）、`_replace_all_images_and_blocks()`（事务内全量替换 images+blocks）。支持 WAL 模式 + `BEGIN IMMEDIATE` 事务 + `busy_timeout` 保证写串行化
- **路径函数提取**：新增 `storage/paths.py`，从 `project_store.py` 提取 `project_dir()` / `project_json_path()` / `log_path()` / `ensure_project_dirs()` 四个函数，消除 `blocks_store` 与 `project_store` 之间的循环依赖
- **JSON 元信息 + SQLite 数据分离**：`save_project()` 先写 SQLite（事务内原子替换），再写 `project.json`（仅存元信息，`images` 字段替换为 `[]`，新增 `image_count` / `block_count` 缓存字段）。`load_project()` 从 `project.json` 加载元信息，从 SQLite 加载 `images` + `blocks`
- **旧 JSON 自动迁移**：`load_project()` 检测到 `project.json` 含 `images` 数据且 SQLite 不存在时，在事务内执行全量迁移（`INSERT` 所有 blocks 和 images），迁移成功后 `project.json` 的 `images` 替换为 `[]`。`to_dict()` 输出实际数据，`save_project` 写入 JSON 时替换为 `[]`，保持域模型完整性
- **域模型不变**：`Project.to_dict()` 仍输出实际 `images` 数据（含 blocks），`save_project` 写入 JSON 时替换为 `[]`。`Project.images` 在内存中始终完整，不改变任何业务代码对 `project.images` 的访问行为
- **测试覆盖**：15 个单元测试（`tests/storage/test_blocks_store.py`）覆盖 CRUD 操作、迁移、并发、边角情况；33 个集成测试（`tests/storage/test_project_store.py`）覆盖迁移流程、缓存字段、JSON 无 images 验证
- **回滚说明**：回退到 V2.1.5 及之前版本时，旧代码无法读取 SQLite 数据。可在回滚前执行 `GET /api/projects/{leaf}` 触发 `load_project` 重建 `project.json`（`to_dict()` 输出实际数据，`save_project` 写入时替换为 `[]`，但内存中 `project.images` 始终完整用于回滚导出）。简单方案：先备份 `.manga_translator/` 目录，回滚后手动将备份的 `project.json` 复制回去（SQLite 直接被忽略，JSON 中 `images` 为 `[]` 时需用旧版 JSON 覆盖）

#### 批量结果显示逻辑修正（V2.1.7.4）

V2.1.7.4 修复批量执行结果状态栏的回退计数逻辑。

- **批量结果回退计数修正**：`_collect_stage_result` 中提取阶段 success 条件从 `task_ok and failed_count == 0` 改为 `task_ok and failed_count == 0 and fallback_count == 0`。回退（OCR 回退到 manga-ocr）不再算作成功，全部回退时 success=false，避免"提取阶段：2个成功"里包含其实全部回退的项目
- **前端 success 为 0 时省略**：`renderBatchResultPanel` 中当 `stage.success == 0` 时不显示 "0个成功"，直接输出阶段名 + 回退/失败详情。例如 "提取阶段："[2021.09]..."回退10张，"测试本"回退2张" 而非 "提取阶段：0个成功，..."

#### 批量执行路径修复 + 日志事件驱动 + EXE 版本信息（V2.1.7.3）

V2.1.7.3 修复批量执行致命 bug、日志 SSE 轮询改为事件驱动、为 EXE 添加版本信息。

- **批量执行路径修复**：`start_batch` 端点此前直接将前端传入的相对路径（如 "测试本"）传给 batch_task_manager，未拼接 root 解析为绝对路径，导致 `scan_images(Path("测试本"))` 在工作目录下找不到文件夹，报 "叶子文件夹无图片" 错误。现在在路由层用 `root / leaf` 解析为绝对路径，与 `validate_leaf` 保持一致的防路径穿越校验（拒绝 `..` / 绝对路径 / 盘符冒号）+ 存在性检查
- **日志 SSE 事件驱动**：新增 `LogSSEHandler`（`logging.Handler` 子类），挂载到 `manga_translator` logger，每条日志记录格式化后通过 `TaskManager._notify_logs` 推送给 SSE 订阅者。替代 V2.1.7.2 的每秒轮询 `run.log` 文件方式，日志产生即推送（延迟 0）。`TaskManager` 新增 `_log_subscribers` / `subscribe_logs` / `unsubscribe_logs` / `_notify_logs` 方法，复用现有 `loop.call_soon_threadsafe` 跨线程投递机制
- **SSE 端点改造**：`/logs/stream` 端点连接时先推最近 200 行历史日志（从 `run.log` 读取），然后订阅 TaskManager 日志队列，`asyncio.wait_for(queue.get(), timeout=15.0)` 阻塞等待新日志，超时发心跳防代理超时。任务未运行时队列无数据，靠 15s 心跳保持连接
- **handler 生命周期**：`_run_pipeline` / `_run_embed` 的 try/finally 中挂载/移除 `LogSSEHandler`，与 `FileHandler` 并行工作。`clear_status` 同步清理日志订阅者并投递哨兵让 SSE 端点退出
- **EXE 图标 + 版本信息**：用 `go-winres` 工具重新生成 `.syso` 资源文件，包含 32x32 图标和版本信息（FileDescription: MangaCN Web Launcher, ProductName: MangaCN, ProductVersion: 2.1.7.3）。`launcher/` 目录新增 `go.mod`（module launcher）和 `winres/` 资源目录（`winres.json` 配置 + `favicon.png` 图标源）。编译命令从 `go build main.go` 改为 `go build .`（包模式），确保 `.syso` 自动链接
- **PaddleOCR 推理设备配置**：此前 `PaddleOCREngine()` 三处调用均未传 device 参数，始终用默认 cpu，用户即使有 GPU 也在跑 CPU。新增 `AppConfig.paddle_device` 字段（auto / gpu / cpu），前端设置页 OCR 区域加「PaddleOCR 推理设备」下拉选择。`get_paddle_engine()` 从配置读取后透传：auto → None（PaddleOCR 3.x 自动检测，优先 GPU 0 无则 CPU）；gpu → "gpu"（强制 GPU，环境不支持时 PaddleOCR 加载抛 OCRError 中止任务，不回退）；cpu → "cpu"（强制 CPU）。用户显式选 GPU 时必须用 GPU，不静默回退，避免"以为在用 GPU 实际跑 CPU"的错觉

#### 实时日志流 + 后台进程彻底关闭（V2.1.7.2）

V2.1.7.2 修复两个用户痛点：日志弹窗不显示实时日志、关闭启动器窗口后服务仍在后台运行。

- **SSE 实时日志端点**：新增 `GET /api/projects/{leaf}/logs/stream`（`projects_lifecycle.py`），返回 `text/event-stream`。连接时先推送最近 200 行历史日志，随后每秒轮询 `run.log` 新增内容增量推送；文件被重建（`current_size < last_pos`）时从头读取；15s 心跳注释防代理超时
- **前端 EventSource 订阅**：`modals.js` 的 `openLogsModal` 改用 `EventSource` 订阅 `/logs/stream`，实时追加日志到 `logs-content`，自动滚动到底；`closeLogsModal` 与重新打开弹窗时关闭旧连接避免泄漏。日志弹窗标题从「运行日志（最近 200 行）」改为「运行日志（实时）」
- **静态资源缓存绕过**：`base.html` 给 `app.js` 引用加 `?v=2.1.7.2` 版本号，确保浏览器加载新版 JS（配合 `NoCacheStaticFiles` 的 `Cache-Control: no-cache, must-revalidate`）
- **后台进程关闭链路**：`TaskManager.shutdown` 先 `cancel(leaf)` 所有 running 任务（设置 `cancel_event` + `future.cancel()` + 标记 `cancelled`），再 `executor.shutdown(wait=True, cancel_futures=True)` 等待工作线程自然退出；`BatchTaskManager.shutdown` 同理先取消所有运行中批量任务
- **应用关闭顺序**：`_lifespan` 先关 `BatchTaskManager`（取消批量调度线程）再关 `TaskManager`（取消 leaf 级任务），避免批量调度器在 TaskManager 已关闭后仍尝试提交任务
- **Launcher SIGKILL 兜底**：`launcher/main.go` 收到关闭信号后先 `pkill -f 'manga[-_]translator web'`（SIGTERM），等 5 秒未退出则 `pkill -9 -f 'manga[-_]translator web'`（SIGKILL）强制终止 WSL 内的 manga-translator 进程；再等 3 秒后才 `cmd.Process.Kill()` 杀掉 `wsl.exe` 本身。WSL 实例保持运行，Ollama 不受影响
- **pkill 正则修复**：pkill 命令用正则 `manga[-_]translator` 同时匹配两种启动方式 — `manga-translator web`（pip 入口，连字符）与 `python -m manga_translator web`（模块入口，下划线）。之前只匹配连字符，用户用 `python -m` 启动时进程无法被 launcher 杀掉，导致关闭窗口后服务仍在后台运行

#### PaddleOCR-VL GPU 诊断 + 进程关闭修复（V2.1.7.1）

V2.1.7.1 修复两个运行时问题：

- **PaddleOCR-VL GPU 诊断**：`PaddleOCRVLEngine._ensure_loaded` 新增 GPU 可用性预检，`device='gpu:0'` 时检查 `paddle.is_compiled_with_cuda()` 和 `device_count`，不可用时抛出包含 paddle 版本 / CUDA 编译状态 / GPU 设备数的明确 `OCRError`，避免 `is_bfloat16_supported` 底层 pybind11 错误透传给用户。`recognize` 方法新增 `is_bfloat16_supported` 错误的专门诊断分支，输出 `paddle.amp._current_expected_place()` 的值和类型，帮助定位 CUDA 上下文未正确初始化的根因
- **进程关闭修复**：`TaskManager.shutdown` 从 `wait=False` 改为先取消所有 running 任务（`cancel(leaf)` + `cancel_event.set()`）再 `shutdown(wait=True, cancel_futures=True)`，确保工作线程收到取消信号后自然退出。`BatchTaskManager.shutdown` 同理，先取消所有运行中的批量任务再关闭线程池
- **关闭顺序**：`_lifespan` 的 shutdown 顺序改为先 `BatchTaskManager` 后 `TaskManager`，确保批量调度线程先停止再取消 leaf 级任务
- **uvicorn 超时**：`uvicorn.run` 新增 `timeout_graceful_shutdown=5`，收到 SIGTERM 后最多等待 5 秒就强制关闭
- **Launcher SIGKILL 兜底**：Go 启动器在 SIGTERM（`pkill`）后 5 秒未退出时，新增 `pkill -9`（SIGKILL）强制终止 WSL 内的 manga-translator 进程，再等 3 秒后才 kill `wsl.exe` 本身

#### 跨项目元信息索引（V2.1.7）

V2.1.7 建立全局元信息索引，解决项目列表页加载时需全盘扫描 + 逐个打开 `project.json` / SQLite 导致的跨项目查询性能瓶颈：

- **全局索引数据库**：新增 `storage/project_index_store.py`，在 `~/.manga_translator/index.db` 中维护 `project_index` 表（root_path + leaf_path 联合主键），存储 stage / image_count / block_count / has_errors / updated_at 等摘要字段。使用 WAL 模式 + `BEGIN IMMEDIATE` 事务保证写串行化
- **轻量摘要加载**：新增 `load_project_summary()`（位于 `storage/paths.py`），仅读取 `project.json` 中的缓存字段（<1KB），不打开 SQLite，不反序列化 images/blocks。配合 `ProjectSummaryData` dataclass 提供类型安全的摘要数据
- **统一叶子目录定义**：`TOOL_DIRS = frozenset({"output", ".manga_translator"})` 统一在 `pipeline/utils.py` 定义，`discover_leaf_folders` 与 `build_project_tree` 共用同一过滤逻辑，避免目录发现与树构建不一致
- **索引优先查询**：`list_projects` 端点优先查索引（1 次 SQLite 查询获取全部项目摘要），索引有数据时跳过 `discover_leaf_folders` + JSON 读取。索引为空时回退到磁盘扫描 + `load_project_summary`（向后兼容）
- **写入时同步索引**：`save_project()` 新增 `root_path` 参数，传入时同步 UPSERT 索引。索引更新失败不阻塞 save（索引可由冷启动修复）。`runner.py` / `blocks.py` / `projects_reference.py` 等调用方均已传入 `root_path`
- **删除时清理索引**：`delete_project_record` 端点删除项目时同步从索引中移除对应行
- **冷启动索引重建**：Web 服务启动时（`app.py` lifespan）自动扫描 root 下所有叶子目录，重建索引确保一致性。已删除的 leaf 从索引中清除
- **循环依赖解决**：
  - V2.1.7：`load_project_summary` 放在 `paths.py` 而非 `project_store.py`
  - V2.1.12：`TOOL_DIRS` 从 `pipeline/utils.py` 迁至 `config.py`，`storage/project_store.py` 改为模块级导入；
    `MaskResolver` 的 `save_mask` / `save_mask_to_db` 改为参数注入，消除 `core → storage` 反向依赖
- **Web 图像优化器配置（V2.1.13）**：Web 工作台设置页 → 嵌字配置 新增「图像优化（外置工具）」分组，支持在线配置外部图片压缩工具（jpegoptim/pngquant/oxipng/cwebp），与 CLI `--optimizer` 参数对齐。5 个配置字段（optimizer / optimizer_tools_dir / jpeg_quality / webp_quality / png_lossy_quality）通过 GET/PATCH `/api/config` 透传，`_run_pipeline` / `_run_embed` 执行时构造 `ImageOptimizer` 实例并传递给 `run_full_pipeline` / `embed`。新增 8 个单元测试覆盖透传与校验
- **测试覆盖**：11 个索引存储单元测试（`tests/storage/test_project_index_store.py`）、4 个摘要加载测试（`tests/storage/test_paths.py`）、4 个索引同步集成测试（`tests/storage/test_project_store.py`）、3 个叶子目录发现测试（`tests/pipeline/test_utils.py`）、4 个索引优先查询 + 删除清理测试（`tests/web/test_routes_projects.py`）
- **Bug 修复**：修复 `test_sse.py` 中两个 batch SSE 测试因未设 `finished=True` 导致 SSE 端点无限循环、全量测试卡死的遗留问题（V2.1.4 更新终态判断时遗漏测试同步）

#### 翻译思考模式（V1.19.0）

V1.19.0 新增翻译思考模式开关，支持 qwen3 系列模型的 thinking 模式：

- **全局配置**：`translation_think_mode=False`（默认关闭），`translation_timeout=2`（分钟，可选 2/8/20）
- **per-call 覆盖**：`translate_batch(think_mode=True)` 可覆盖实例默认值
- **单块重翻译**：恒定关闭思考（`think_mode=False`），使用 2 分钟超时
- **Ollama 后端**：`think_mode=True` 时 body 添加 `"think": True`，prompt 追加 `/think`
- **OpenAI 兼容后端**：`think_mode=True` 时 body 添加 `"reasoning_effort": "medium"`
- **/no_think 无害**：对非 qwen3 模型被当作普通文本忽略

#### UI/UX 优化与 Bug 修复（V1.19.1）

V1.19.1 修复 V1.19.0 上线后暴露的 5 个 Bug 与 2 个 UI 问题：

- **无字版项目候选**：候选列表 `image_count` 改为统计目录实际图片文件数（不再依赖 `proj.images`），设置后存储绝对路径，避免相对路径解析错误导致未生效
- **报错弹窗 ESC 关闭**：全局 ESC 键处理器补全 `closeErrorModal()`，错误弹窗可用 ESC 关闭
- **配置数值保护**：`AppConfig.__post_init__` 对 9 个数值字段（`solid_fill_*`、`fill_expand_ratio`、`grid_fill_*`、`ocr_mask_dilate`、LaMa 阈值、`context_size`）自动 `clamp` 到合法范围，避免填入过高值导致项目无法启动；Web 配置保存时再次触发 clamp
- **查看完整日志**：未选定项目时点击「查看完整日志」提前拦截并提示，不再因 404 导致弹窗闪退
- **部分嵌字失败提示**：`embed` 部分块失败时追加 `project.errors`，前端任务完成时检查 `errors` 弹 `warning` toast 而非 `success` toast
- **设置页布局加宽**：`.settings-form` 最大宽度从 700px 放宽到 960px，`body` 从 1200px 放宽到 1400px，窄屏自动回退 100%
- **修复后端参数分组**：设置页嵌字 fieldset 内拆分为「填充后端参数」（SolidFill/DominantFill/GridFill）与「LaMa 大图分块参数」两个独立区域，LaMa 参数（阈值、Topaz 路径）在 UI 中可直接配置

#### 摘要预算可调（V1.19.2）

V1.19.2 将固定 `SUMMARY_BUDGET = 400` 改为带上下限的线性公式，适配不同 `context_size` 与漫画类型：

- **公式**：`summary_budget = clamp(floor(context_size × ratio), min, max)`
- **默认参数**：`ratio=0.05`，`min=200`，`max=800`（context_size=8192 时 ≈ 409 token，与旧版 400 接近）
- **配置项**：
  - `summary_budget_ratio`：占 context_size 的比例，范围 [0.01, 0.20]
  - `summary_budget_min`：摘要预算下限（tokens），范围 [100, 2000]
  - `summary_budget_max`：摘要预算上限（tokens），范围 [200, 4000]，必须 ≥ 下限
- **保护机制**：`__post_init__` 自动 clamp 到合法范围，min > max 时自动交换（不抛错，避免项目卡死）
- **Web 设置页**：新增 3 个输入框，前端软校验 + 后端 400 校验双重保障
- **适用场景**：对话密集型漫画可降低 ratio 减少摘要 token 浪费；场景复杂漫画可提高 min 保证摘要完整性

#### RoughEstimate 加 base_overhead（V1.19.2）

V1.19.2 为 `RoughEstimateCounter` 增加 `base_overhead` 参数，覆盖模型 chat template 的固定 token 开销：

- **背景**：实测 qwen3.5 系列模型的 chat template 固定开销约 9-11 token，短文本场景下旧版 RoughEstimate 严重高估（+120%~+450%），`base_overhead=10` 将偏差降至约 +50%
- **`count()` 含 base_overhead**：单次调用场景（如 translator 日志统计）覆盖模型固定开销
- **`count_incremental()` 不含 base_overhead**：专供 chunker 累加场景使用，避免每个 block 重复累加固定开销导致整块 token 膨胀
- **默认向后兼容**：`RoughEstimateCounter()` 默认 `base_overhead=0`，行为与旧版完全一致
- **OllamaTranslator 默认 10**：`OllamaTranslator()` 默认创建 `RoughEstimateCounter(base_overhead=10)`，覆盖 qwen3.5 实测固定开销
- **`TokenCounterProtocol` 新增 `count_incremental`**：所有计数器实现必须提供此方法
- **`cjk_ratio` / `ascii_ratio` 预留**：B4 自适应学习用，本批次不启用

#### 按图切分策略（V1.19.2）

V1.19.2 新增 `by_image` 分块策略，将同一张图片的文字块尽量放在同一个翻译分块中，提升翻译的场景连贯性：

- **策略选择**：`chunk_strategy` 配置项，可选 `"by_image"`（按图切分，推荐）或 `"by_block"`（按 token 贪心切分，旧行为）
- **默认值**：`"by_image"`，新项目自动启用按图切分
- **`by_image` 算法**：
  1. 按 `image_path` 分组，保持图片出现顺序
  2. 累加图的 token，加下一张图后超预算则在下一张图前切分
  3. 单张图超预算时，内部按 block 贪心切分（退化机制，保持行为一致）
- **`chunk_label` 显示格式**：日志和 UI 中使用 `"1a"` / `"2b"` 等格式标识分块
  - `image_index`：图片序号（从 1 开始）
  - `sub_index`：同图内的 sub_chunk 序号（"a", "b", "c", ...）
  - `by_block` 模式下沿用旧式 `"0"` / `"1"` 索引
- **向后兼容**：`block.chunk_id` 仍存 int 全局递增，`chunk_label` 仅用于日志和 UI 显示，不入 project.json
- **Web 设置页**：新增下拉选择器，可选「按图切分」「按块切分」
- **适用场景**：对话密集型漫画推荐 `by_image`，保持同图指代与语气衔接；低上下文环境可切回 `by_block`

#### 自适应 token 计数（V1.19.2）

V1.19.2 新增自适应 token 计数功能，通过实测 Ollama 模型的真实 token 数，自动学习 `cjk_ratio` / `ascii_ratio` / `base_overhead` 系数，提升分块精度：

- **触发条件**：`enable_adaptive_token_counting=True` 且翻译后端为 `ollama` 时，翻译完成后自动学习
- **测量方式**：调用 Ollama `POST /api/generate` 接口，设置 `num_predict=1` 最小化耗时，读取 `prompt_eval_count` 获取真实 token 数
- **拟合算法**：最小二乘法拟合线性模型 `real_tokens = base_overhead + cjk_count × cjk_ratio + ascii_count × ascii_ratio`
- **滑动平均**：`new = old × 0.7 + sample × 0.3`，平滑新旧系数过渡
- **安全系数**：学习后的 `cjk_ratio` / `ascii_ratio` 乘以 1.1，确保保守分块不超上下文
- **持久化**：学习结果按 model 分桶存入 `~/.manga_translator/token_stats.json`，跨项目共享
- **最小样本数**：至少 10 个样本才执行拟合，样本不足时跳过更新
- **降级保障**：学习失败（网络异常 / 系数为负 / 样本不足）不影响翻译结果，仅记日志
- **Web 设置页**：新增「自适应 token 计数」勾选框，仅 ollama 后端生效
- **默认关闭**：`enable_adaptive_token_counting=False`，需手动开启

#### chunk 摘要持久化（V1.19.2）

V1.19.2 新增 chunk 摘要持久化功能，将翻译流程中每个 chunk 的摘要持久化到独立 JSON 文件，供整图重翻（B6）与重写摘要（B7）恢复上下文：

- **存储位置**：`{project_dir}/.manga_translator/chunk_summaries.json`，独立于 project.json
- **原子写入**：先写 `.tmp` 再 `os.replace`，避免崩溃时损坏文件
- **记录字段**：`chunk_index` / `chunk_label` / `image_paths` / `block_ids` / `summary` / `generated_at`
- **持久化时机**：每个 chunk 翻译完 + 摘要生成后立即全量写入，中断时自动清除
- **中断清除**：`PipelineCancelled` 时删除摘要文件，避免残留半成品
- **查询接口**：`get_summary_before_image`（根据图片路径查前一个 chunk 摘要） / `get_summary_by_chunk_index`（按 chunk 序号查摘要） / `update_summary`（更新单条摘要）
- **`TranslationMeta.last_chunk_strategy`**：记录上次翻译使用的分块策略，供前端显示与 B6 判断
- **降级保障**：文件不存在或损坏时返回空列表，翻译失败不影响已保存的摘要

#### 整图重翻上下文恢复（V1.19.2）

V1.19.2 为整图重翻端点 `POST /api/projects/{leaf}/retranslate` 增加上下文恢复机制，使重翻也能利用前文摘要保持翻译一致性：

- **前文摘要读取**：调用 `translate_batch` 前从 `ChunkSummaryStore.get_summary_before_image` 读取目标图所在 chunk 的前一个 chunk 的摘要，作为 `previous_summary` 传入翻译后端
- **摘要自动更新**：重翻成功后调用 `translator.summarize` 重新生成该 chunk 的摘要，并通过 `update_summary` 持久化，避免下次相邻图重翻拿到过时上下文
- **摘要失败不阻塞**：`summarize` 抛 `TranslationError` 时仅记 warning 日志，不阻塞翻译结果回填
- **无摘要向后兼容**：无历史 `chunk_summaries.json` 时 `previous_summary` 为空字符串，行为与旧版一致
- **返回体新增字段**：`previous_summary_used: bool`（是否使用了前文摘要）与 `chunk_index: int | null`（目标图所在 chunk 序号）
- **前端 loading 保护**：重翻调用前禁用按钮 + 改文案"重翻中..."，调用后根据 `previous_summary_used` 显示"（使用前文摘要）"或"（无前文摘要）"

#### 重写摘要按钮（V1.19.2）

V1.19.2 在 ReviewLayout 侧边栏新增"重写摘要"按钮（与"全部重新 OCR / 全部重新翻译"同组），允许用户主动刷新指定图片所在 chunk 的摘要：

- **端点**：`POST /api/projects/{leaf}/rewrite-summary`，请求体 `{image_path: str}`
- **工作流程**：加载项目 → 查找目标图 → 收集有译文的 block → 查找目标图所在 chunk_index → 调用 `translator.summarize(chunk, translations, summary_budget)` 重新生成摘要 → 通过 `ChunkSummaryStore.update_summary` 更新持久化记录
- **无历史摘要记录返回 400**：目标图不在任何历史 chunk 时返回 400 + "请先执行完整翻译生成摘要"，路由层不构造新记录（遵守 B5 决策 8）
- **无译文返回 400**：目标图所有 block 都无 `translation` 时返回 400 + "当前图片无译文，无法生成摘要"
- **摘要生成失败返回 500**：`translator.summarize` 抛 `TranslationError` 时返回 500，不更新持久化摘要
- **不改变项目状态**：重写摘要只更新 `chunk_summaries.json`，不修改 block.translation / status，不调用 `save_project`
- **返回体**：`{image_path, chunk_index, summary_length, summary}` 四字段，`summary` 供前端调试或未来展示
- **前端 loading 保护**：调用前禁用按钮 + 改文案"重写中..."，成功 toast `已重写摘要（N 字）`，`finally` 块恢复按钮状态

#### 翻译中断与崩溃检测（V1.19.2）

V1.19.2 新增翻译流程中断与崩溃检测机制，确保进程崩溃或用户手动中止后，下次打开项目时自动恢复一致状态：

- **检测机制**：翻译开始时在 `.manga_translator/` 下创建 marker 文件（`translate_in_progress`）和 snapshot 文件（`translate_snapshot.json`），保存 pending 块的原始状态（status / translation / error / chunk_id）
- **正常结束**：翻译成功完成时删除 marker + snapshot；用户中止时清除 marker + snapshot + 摘要
- **崩溃检测**：进程崩溃时 marker 残留，Web 详情页加载时（`GET /api/projects/{leaf}`）检测到 marker 残留（排除 `task_status=running` 场景），自动回滚 block 状态 + 清除 chunk summaries + 记录 `interrupted_at` 时间戳
- **前端通知**：`refreshProject` 检测到 `interrupted_at` 非空时 toast 提示"上次翻译中断，已自动回滚待翻译块"
- **回滚范围**：仅回滚 pending 块的 status / translation / error / chunk_id 到翻译前状态，不动已完成的块；清除半成品 chunk summaries
- **幂等**：`clear()` 是幂等操作，重复删除 marker 不报错；第二次请求时 marker 已清除，不会重复回滚
- **相关文件**：`manga_translator/storage/translate_state_store.py`（`TranslateStateStore` 类）

#### GridFill 网格周期哨兵值修复（V1.19.3）

V1.19.3 修复设置页 `grid_fill_period` 填 `0` 后重进被清空、保存报错的 bug：

- **根因**：`settings.js` 的 `||` 短路把合法的 `0` 当 falsy 清空；即使改用 `??`，已持久化的 `null` 值仍会清空
- **修复方案**：将哨兵值从 `0` 改为 `1`（1 是 truthy，不会被任何 falsy 检查清空；且网格周期最小为 2，1 作为哨兵值安全无歧义）
- **语义变更**：`1=自动检测`（自相关法），`>1=手动指定网格周期`（像素）；旧版 `0=自动检测` 不再使用
- **改动范围**：
  - 后端默认值 `0→1`（`config.py` / `schemas.py` / `runner.py` / `embed.py` / `factory.py` / `grid_fill.py` / `_grid_detector.py` / `task_manager.py`）
  - `_grid_detector.py` 判断条件 `>0` → `>1`，移除冗余的 `max(2, ...)`（`>1` 即 ≥2）
  - `config.py` clamp 下限 `max(0, ...)` → `max(1, ...)`
  - 前端 `settings.html` `min="0" value="0"` → `min="1" value="1"`，提示更新为 `1=自动检测，>1=手动指定`
  - `project-tree.js` 默认值 `?? 0` → `?? 1`
- **附带修复**：`settings.js` 的 `loadSettings` / `saveSettings` 仍统一用 `??` 替代 `||`，保护其他 number 字段

#### 翻译空 content 修复（V1.19.3）

V1.19.3 修复未开思考模式时翻译返回空 content、`eval_count` 命中 `num_predict` 上限的 bug：

- **根因**：Qwen3.5-abliterated 等模型即使 prompt 含 `/no_think` 指令，仍可能把生成内容输出到 `message.thinking` 字段，导致 `message.content` 为空；代码只读 `content` 字段，完全忽略 `thinking`
- **症状**：日志显示 `done_reason=length, eval_count=8192, content=""`（8192 = `floor(context_size × 0.5)`，全部被 thinking 耗尽）
- **修复**：`_call_ollama` 在 `think_mode=False` 时请求体显式传 `think: false`，强制关闭 thinking（依赖 ollama 0.17.6+ 支持）

#### OCR 后端选择（V1.19.4）

V1.19.4 新增 PaddleOCR-VL 视觉语言模型后端，解决无文字泡彩色背景竖排日文的提取效果极差问题。V2.0.4.2 重构为「恒定 comic-text-detector 检测 + 可选识别引擎」混合模式：

- **问题背景**：原 `manga_ocr` 后端依赖 `comic-text-detector` 检测文字区域，对无文字泡的彩色背景竖排文字检测漏检严重，导致 OCR 识别结果与原文完全无关
- **V2.0.4.2 核心变更**：所有后端恒定使用 `comic-text-detector` 做文字区域检测（bbox + mask），区别仅在识别引擎。VL 模型不再做版面分析/检测，只对裁剪后的文字区域做识别，彻底解决 VL 检测漏检问题
- **可用后端**：
  - `manga_ocr`：comic-text-detector 检测 + manga-ocr 识别（适合有文字泡场景，输出 mask 支持 mask 引导 OCR）
  - `paddleocr`：comic-text-detector 检测 + PaddleOCR PP-OCRv4 识别（CPU 可用，轻量；V2.0.4.2 曾移除，V2.0.4.3 恢复为「仅识别」模式，检测统一由 comic-text-detector 完成）
  - `paddleocr_vl_manga`：comic-text-detector 检测 + PaddleOCR-VL 漫画特化识别（V2.0.3，jzhang533/PaddleOCR-VL-For-Manga，全句准确率 70% vs 原版 27%）
  - `qwen3_vl_4b`：Qwen3-VL 4B 整图检测+识别（不走 comic-text-detector，无 mask，需 Ollama）
  - `qwen3_vl_8b`：Qwen3-VL 8B 整图检测+识别（V2.0.4.5，官方 `huihui_ai/qwen3-vl-abliterated:8b`，显存充裕时用，需 Ollama）
  - **V2.0.4.5 移除 `paddleocr_vl`**：与 `paddleocr_vl_manga` 功能重复（仅 variant 不同），旧配置自动迁移到 `paddleocr_vl_manga`
- **配置**：`ocr_backend` 字段（`manga_ocr` / `paddleocr` / `paddleocr_vl_manga` / `qwen3_vl_4b` / `qwen3_vl_8b`），默认 `manga_ocr` 保持向后兼容
  - 设置页「OCR 后端」下拉选择
  - CLI `--ocr-backend` 参数覆盖
  - 非法值自动回退到 `manga_ocr`（不抛错，避免项目卡死）
  - 旧配置 `paddleocr_vl` 自动迁移到 `paddleocr_vl_manga`（V2.0.4.5）
- **行为差异**：
  - `manga_ocr`：comic-text-detector 检测 → manga-ocr 识别（输出 mask，支持 mask 引导 OCR）；reocr 不扩边
  - `paddleocr` / `paddleocr_vl_manga`：comic-text-detector 检测 → 裁剪 bbox（按 `vl_expand_ratio` 扩边）→ VL/PP-OCRv4 `recognize()` 识别 → 空识别回退 manga-ocr（输出 mask 来自 comic-text-detector，嵌字阶段可用）
  - `qwen3_vl_4b` / `qwen3_vl_8b`：Qwen3-VL 整图检测+识别（不走 comic-text-detector，无 mask，填回时用 bbox + `fill_expand_ratio`）；reocr 单块回退 manga-ocr
- **阅读顺序**：所有后端结果按 `(y1 升序, -x1 降序)` 排序（从上到下、从右到左，日文漫画阅读顺序）
- **import 顺序约束**：`paddle_ocr_vl.py` 顶部显式 `import torch` 后再 `import paddle`，避免 paddle `__init__` 的 DLL/库加载干扰 torch
- **模型路径**：PaddleOCR-VL 默认从 `.models/PaddleOCR-VL/` 加载（含 `PP-DocLayoutV2` 子目录），可通过 `vl_model_dir` / `layout_model_dir` 覆盖
- **V2.0.3 manga 变体**：`paddleocr_vl_manga` 后端从 `.models/PaddleOCR-VL-For-Manga/` 加载微调权重。引擎通过 `variant="manga"` 参数选择路径，`_ensure_inference_yml()` 自动补齐 HF 仓库遗漏的 `inference.yml`
- **V2.0.3 修复：OCR 后端选择不生效**：
  - **根因**：`PipelineConfig` schema 缺少 `ocr_backend` 字段，首次 extract 时前端无法传递选择的后端，回退到 `manga_ocr`；`task_manager.py` 中 `run_full_pipeline()` 参数列表内嵌赋值语句导致语法错误，web 服务无法正常加载
  - **修复**：`schemas.py` 的 `PipelineConfig` 新增 `ocr_backend: str | None = None` 字段；`task_manager.py` 在调用 `run_full_pipeline()` 前解析后端值（请求体未传时从 `AppConfig.ocr_backend` 读取）
  - **诊断日志**：以下关键路径添加 `logger.info` / `logger.error` 日志，便于排查后端不生效问题：
    - `task_manager.py`：记录 OCR 后端选择值 + VL 引擎创建（含 variant 切换）
    - `projects_rework.py`：reextract 路由记录 leaf / ocr_backend / all / image_path
    - `extract.py`：`extract()` 和 `reextract_image()` 记录实际使用的后端
    - `paddle_ocr_vl.py`：引擎加载/推理失败时记录 variant / device / vl_dir + 完整 traceback
- **V2.0.4 修复：PaddleOCR 3.x API 适配 + VL 漏检**：
  - **PaddleOCR 3.x 重构**：WSL 环境安装的 paddleocr 3.7.0 完全重构 API，旧代码报 `Unknown argument: use_gpu` 和 `predict() got an unexpected keyword argument 'cls'`
    - `__init__`：`use_gpu=True/False` → `device='gpu:0'/'cpu'`；移除 `use_angle_cls`（3.x 自动启用文字行方向分类）
    - 推理：`ocr(img, cls=True)` → `predict(img)`
    - 结果结构：`result[0]` 从 `[[bbox, (text, score)], ...]` 改为 `OCRResult` 对象，文字在 `result[0].json['res']['rec_texts'/'rec_polys'/'rec_scores'/'rec_boxes']`
    - `paddle_ocr.py` 重写：版本检测（`paddleocr.__version__.startswith('3.')`）分流 v2/v3 解析逻辑，保留 2.x 向后兼容
  - **VL 漏检根因**：PP-DocLayoutV2 版面分析把漫画文字误分类为 `paragraph_title` / `figure_title` / `footer` 等非 `text` 标签，旧代码只保留 `label == "text"` 导致漏检
    - 日志证据：005.jpg 的 `paragraph_title` block 有完整内容但被过滤；065.jpg 的 `figure_title` 同理；078.jpg 的两个 `footer` block 同理
    - V2.0.4 初步修复：放宽过滤策略（黑名单排除 image/table/figure/chart），但 VL 版面分析本身仍有漏检
    - **V2.0.4.2 彻底修复**：VL 不再做版面分析/检测，改为 comic-text-detector 恒定检测 + VL 仅识别裁剪区域
- **V2.0.4.2 重构：恒定 comic-text-detector 检测 + VL 仅识别**：
  - **动机**：VL 版面分析（PP-DocLayoutV2）检测效果有限，即使放宽 label 过滤仍存在多列文字漏检（如五列文字只检出左右各两列，漏掉中间列）；`paddleocr`（PP-OCRv4 一体化）检测效果更差，检出大量背景噪声
  - **方案**：所有后端恒定使用 comic-text-detector 做检测（专为漫画训练，检测稳定），VL 模型只对裁剪后的文字区域做识别（`PaddleOCRVLEngine.recognize(crop)`），发挥 VL 识别质量高的优势
  - **移除**：`_extract_image_paddle` / `_extract_image_paddle_vl` / `_extract_image_vl_hybrid` / `_bbox_iou` / `_VL_MISSED_IOU_THRESHOLD` 等死代码、`paddle_engine` 参数、`get_paddle_engine()` 单例（注：`paddleocr` 后端在 V2.0.4.3 恢复为「仅识别」模式，`get_paddle_engine()` 单例同步恢复）
  - **新增**：`PaddleOCRVLEngine.recognize(image)` 方法（仅识别裁剪图，不做版面分析）、`_extract_image_vl()` 函数（comic-text-detector 检测 + VL 识别）
- **依赖安装**（WSL/Linux GPU 环境）：
  ```bash
  # 1. 安装 PyTorch（cu124）
  uv pip install torch --index-url https://download.pytorch.org/whl/cu124
  # 2. 安装 PaddlePaddle GPU（cu126）+ PaddleOCR
  uv pip install paddlepaddle-gpu==3.0.0 -f https://www.paddlepaddle.org.cn/whl/linux/linux-gpu-cuda12.6.html
  uv pip install paddleocr>=2.7.0
  # 3. PaddleOCR-VL 后端额外需要 ~1.8GB 模型，首次调用时自动下载到 .models/PaddleOCR-VL/
  ```
  Windows CPU 环境可安装 `paddlepaddle==2.6.2` + `paddleocr`（避免 Paddle 3.x 的 PIR/oneDNN bug；PaddleOCR-VL 后端不建议在 CPU 环境使用）
- **改动范围**：
  - 新增 `core/paddle_ocr_vl.py`：`PaddleOCRVLEngine`（含 `detect_and_recognize` + `recognize`）+ `PaddleVLTextRegion`
  - `config.py`：`ocr_backend` 字段 + clamp 校验（合法值 `manga_ocr` / `paddleocr` / `paddleocr_vl_manga` / `qwen3_vl_4b` / `qwen3_vl_8b`；V2.0.4.5 移除 `paddleocr_vl`，旧配置自动迁移）
  - `pipeline/extract.py`：`extract()` / `reextract_image()` / `reextract_all_images()` 支持 `ocr_backend` + `paddle_vl_engine` 参数，新增 `_extract_image_vl()`（comic-text-detector 检测 + VL 识别）
  - `pipeline/runner.py`：`run_full_pipeline()` 透传 `ocr_backend` + `paddle_vl_engine`
  - `web/schemas.py`：`ConfigResponse` / `ConfigUpdate` 新增 `ocr_backend`
  - `web/routes/config.py`：`_config_to_response()` 输出 `ocr_backend`
  - `web/task_manager.py`：`get_paddle_vl_engine()` 单例 + `run_full_pipeline()` 调用透传 `ocr_backend` + `paddle_vl_engine`
  - `web/tasks.py`：re-export `get_paddle_vl_engine`
  - `web/routes/projects_rework.py`：`reextract` 端点 VL 分支复用进程级 `get_paddle_vl_engine()` + `get_detector_and_ocr()` 单例
  - `web/templates/settings.html`：「OCR 后端」下拉选项
  - `cli/main.py`：`extract` 命令 `--ocr-backend` 选项

#### bbox 重叠抑制（V2.0.4.3）

> **注意**：V2.2.3 已将本节的「删除小框」策略改为「取并集合并为大框」，默认阈值也从 `0.8` 下调到 `0.5`。详见上方 [bbox 重叠合并（V2.2.3）](#bbox-重叠合并v223) 章节。本节保留作为历史背景说明。

V2.0.4.3 在文字检测后增加 bbox 重叠抑制步骤，解决「一个大框重叠多个小框」导致的重复 OCR 与嵌字错位问题：

- **问题背景**：`comic-text-detector` 偶发输出嵌套 bbox（大框完全包含小框），导致同一文字被 OCR 两次，嵌字时也因 mask 重叠出现叠字
- **抑制策略**：检测完成后按面积降序遍历，计算每对小框被大框包含的面积占比（小框与大框交集面积 / 小框面积），占比 ≥ `bbox_contain_threshold` 时删除小框保留大框
- **配置**：`bbox_contain_threshold` 字段，范围 `[0.5, 1.0]`，默认 `0.8`
  - `0.8`：小框 80% 被包含即删除（默认，兼顾稳定性）
  - `1.0`：仅完全包含才删除（最保守）
  - `0.5`：50% 即删除（最激进，可能误删相邻文本框）
  - 非法值自动回退默认 `0.8`（不抛错，避免项目卡死）
  - 设置页「bbox 重叠抑制阈值」数值输入框
  - CLI `--bbox-contain-threshold` 参数覆盖
- **改动范围**：
  - `core/detector.py`：新增 `_area` / `_contain_ratio` / `_suppress_overlapping` 函数；`Detector.__init__` 接收 `contain_threshold` 参数；`detect()` 在返回前应用抑制
  - `config.py`：`bbox_contain_threshold` 字段 + `__post_init__` clamp 到 `[0.5, 1.0]`
  - `pipeline/extract.py`：`extract()` / `reextract_image()` / `reextract_all_images()` 新增 `bbox_contain_threshold` 参数，透传给 `Detector`
  - `pipeline/runner.py`：`run_full_pipeline()` 透传 `bbox_contain_threshold`
  - `web/schemas.py`：`PipelineConfig` / `ConfigResponse` / `ConfigUpdate` 新增 `bbox_contain_threshold`
  - `web/task_manager.py`：`_run_pipeline` 从配置读取并透传 `bbox_contain_threshold`
  - `web/templates/settings.html`：「bbox 重叠抑制阈值」输入框
  - `web/static/modules/project-tree.js`：`buildPipelineConfigFromGlobal` 默认值 `0.8`
  - `cli/main.py`：`extract` 命令 `--bbox-contain-threshold` 选项

#### reocr 路由修复 + 回退标记 + 扩边配置（V2.0.4.3）

V2.0.4.2 重构 VL 后端时遗漏了 reocr 路由适配，导致用户选择 VL/PaddleOCR 后端后，在 ReviewLayout 点击单块「OCR」或「全部重新OCR」仍恒定使用 manga-ocr，与首次提取的后端不一致。V2.0.4.3 修复此问题并新增扩边配置与回退标记：

- **问题背景**：
  - `reocr_block`（单块重OCR）恒定调用 `get_detector_and_ocr()` 的 manga-ocr，不读 `ocr_backend` 配置
  - `reocr`（整图重OCR）同样恒定用 manga-ocr
  - 用户选 VL 后端后，重OCR 结果与首次提取不一致，且无法利用 VL 识别质量高的优势
- **修复方案**：reocr 路由按 `ocr_backend` 配置选择识别引擎，与首次提取行为对齐
  - `manga_ocr` 后端：直接用 manga-ocr 识别原 bbox 裁剪图（不扩边），保留原有 mask 引导路径
  - `paddleocr` / `paddleocr_vl_manga` 后端：扩边裁剪 → VL/PP-OCRv4 识别 → 空识别回退 manga-ocr
  - 回退用原始 bbox 裁剪（不扩边），与首次提取回退行为一致
- **扩边配置 `vl_expand_ratio`**：
  - 仅影响 VL/PaddleOCR 后端的识别裁剪范围，不影响 `TextBlock.bbox` 和 mask 贴回
  - `0` = 不扩边，`0.1` = 每边扩 10% 边长（推荐默认值）
  - 范围 `[0.0, 0.5]`，非法值自动回退 `0.1`（不抛错，避免项目卡死）
  - 设置页「VL/PaddleOCR 扩边比例」数值输入框
- **回退标记 `ocr_fallback`**：
  - VL/PaddleOCR 空识别回退 manga-ocr 时，`TextBlock.ocr_fallback = True`
  - 前端 ReviewLayout 渲染回退块时添加黄色「回退」角标（`.fallback-badge` CSS 类）
  - 回退块背景轻微黄色高亮（`.block-fallback` CSS 类）
  - 持久化到 `project.json`，重启后仍可见
- **paddleocr 后端恢复**：V2.0.4.2 曾移除 `paddleocr` 后端（PP-OCRv4 一体化检测效果差），V2.0.4.3 恢复为「仅识别」模式（检测统一由 comic-text-detector 完成），`get_paddle_engine()` 单例同步恢复
- **辅助函数 `_get_recognize_fn`**：集中 backend → recognize_fn 映射逻辑，reocr 路由与首次提取复用同一函数，避免行为分叉
- **改动范围**：
  - `config.py`：恢复 `paddleocr` 合法值；新增 `vl_expand_ratio` 字段 + clamp 到 `[0.0, 0.5]`
  - `web/routes/projects_rework.py`：新增 `_get_recognize_fn()`；`reocr` 路由按 backend 选择引擎 + 扩边 + 回退标记
  - `web/routes/blocks.py`：`reocr_block` 路由按 backend 选择引擎 + 扩边 + 回退标记；`_to_response` 透传 `ocr_fallback`
  - `web/schemas.py`：`PipelineConfig` / `ConfigResponse` / `ConfigUpdate` 新增 `vl_expand_ratio`；`BlockResponse` 新增 `ocr_fallback`
  - `web/routes/config.py`：`_config_to_response` 输出 `vl_expand_ratio`
  - `web/templates/settings.html`：恢复 paddleocr 选项；新增「VL/PaddleOCR 扩边比例」输入框
  - `web/static/modules/settings.js`：读写 `vl_expand_ratio`
  - `web/static/modules/project-tree.js`：`vl_expand_ratio` 默认值处理
  - `web/static/modules/review-layout.js`：渲染 `ocr_fallback` 角标
  - `web/static/css/components.css`：`.block-fallback` / `.fallback-badge` 样式
  - `cli/main.py`：`--ocr-backend` help 恢复 paddleocr

#### mask 统一填回 + mask_dirty 一次性标签（V2.0.4.4）

V2.0.4.4 统一所有修复后端的 mask 填回行为，并新增 `mask_dirty` 一次性标签机制，解决「调整 bbox/嵌字 bbox 后 mask 未同步更新导致擦除范围错位」问题：

- **统一 mask 填回**：SolidFill / DominantFill / GridFill 不再忽略 `mask_paths`，与 LaMa 后端统一行为
  - mask 有效 → 用 mask 非零像素外接矩形 + `fill_expand_ratio` 膨胀决定填回范围
  - mask 缺失 → 回退到 bbox + `fill_expand_ratio`（与旧行为一致，向后兼容）
  - 公共函数 `mask_to_fill_bbox`（`infrastructure/inpainter/base.py`）集中实现，消除各后端重复逻辑
- **mask_dirty 一次性标签**：`TextBlock.mask_dirty: bool` 字段标记 mask 是否需重生成
  - **触发**（置为 `True`）：
    - 创建新块（`create_block` 路由）
    - 修改 `bbox`（`update_block` 路由的 `_build_changes`）
    - 修改 `embed_bbox`（`update_block` 路由的 `_build_changes` 与 `reembed_block` 路由）
  - **消耗**（重生成 mask 并置为 `False`）：
    - re-OCR：`reocr_block` 路由检测到 `mask_dirty=True` 时重跑 comic-text-detector，按 IoU 匹配新区域，持久化 mask 后清除标签
    - 嵌字：`MaskResolver`（`core/mask_resolver.py`）在嵌字前按图缓存检测，为 `mask_dirty=True` 或 mask 文件缺失的块重生成 mask，同图多块只跑一次检测
  - **reextract 清除**：`reextract_image` / `reextract_all_images` 替换为新 blocks，新 blocks 的 `mask_dirty` 默认 `False`（标签自动清除）
- **IoU 匹配阈值**：`0.3`（低于此值视为无匹配，保留标签并记录 warning）
- **配置**：无需新增配置参数，行为自动启用
- **改动范围**：
  - `models/text_block.py`：新增 `mask_dirty` 字段 + 序列化
  - `infrastructure/inpainter/base.py`：新增 `mask_to_fill_bbox` / `_expand_or_return` 公共函数
  - `infrastructure/inpainter/_color_base.py`：`fill_many` 改用 `mask_to_fill_bbox`
  - `infrastructure/inpainter/grid_fill.py`：`fill_many` 改用 `mask_to_fill_bbox`
  - `infrastructure/inpainter/_large_image_mixin.py`：`_mask_path_to_paste_bbox` 委托公共函数
  - `core/mask_resolver.py`：新增 `MaskResolver` 类（按图缓存检测 + IoU 匹配 + 持久化）
  - `pipeline/embed.py`：嵌字前调 `MaskResolver`；mask_path 转绝对路径传给 inpainter
  - `pipeline/runner.py`：`embed()` 调用透传 `detector`
  - `pipeline/extract.py`：`reextract_image` 注释说明 mask_dirty 自动清除
  - `web/routes/blocks.py`：`reocr_block` 消耗标签；`_build_changes` 打标签；`create_block` 新块打标签；`reembed_block` embed_bbox 变更打标签

#### Qwen3-VL OCR 后端 + 扩边上限 + 回退黄标（V2.0.4.4）

V2.0.4.4 新增 `qwen3_vl_4b` OCR 后端，让 Qwen3-VL 视觉语言模型独立完成检测+识别（不走 comic-text-detector），用于对比 VLM 与传统检测器的效果差异。同时优化 `vl_expand_ratio` 上限并新增 OCR 回退黄色标记：

- **VL/PaddleOCR 扩边比例上限提升**：`vl_expand_ratio` 范围从 `[0.0, 0.5]` 扩大到 `[0.0, 1.0]`
  - 非法值（<0 或 >1）仍回退默认 `0.1`，不抛错避免项目卡死
  - 前端设置页 input 的 `max` 同步从 `0.5` 改为 `1.0`
- **OCR 回退黄色标记**：当 VL/PaddleOCR 识别为空回退 manga-ocr 时，文字块列表显示黄色「退回manga」徽章
  - `TextBlock.ocr_fallback: bool` 字段（V2.0.4.3 新增）控制显示
  - 前端 `project.html` 新增 `<span class="review-block-fallback badge badge-warn">` 元素
  - `review-layout.js` 根据 `block.ocr_fallback` 显示/隐藏徽章
  - `components.css` 新增 `.badge-warn` 黄色样式（`#ffc107` 背景 + `#856404` 文字）
- **qwen3_vl_4b 后端**：Qwen3-VL 整图检测+识别一体化，不走 comic-text-detector，无 mask 输出
  - **工作流程**：整张漫画图 base64 编码 → Ollama `/api/chat` 调用 Qwen3-VL → 解析 JSON 数组 `[{"bbox": [x1,y1,x2,y2], "text": "..."}]` → 构造 TextBlock
  - **无 mask**：填回时用 bbox + `fill_expand_ratio` 作为范围（与 comic-text-detector 后端不同）
  - **方向判断**：由 VLM bbox 长宽比启发式决定（h > w*1.2 → vertical），可用 `orientation_override` 覆盖
  - **prompt 优化**：要求合并同一气泡内的多行文字为单条结果，避免 VLM 把同一 bbox 拆成多条
  - **Ollama 模型注册**：需在 Ollama 中已注册 vision 模型（`ollama pull` 或 `ollama create`）
    - 默认模型：`feadxus/Huihui-Qwen3-VL-4B-Instruct-abliterated:Q6_K`（4B 参数，含 CLIP 视觉投影器 415.35M，原生 vision 能力）
    - 可选 8B 模型：`qwen3-vl-8b-abliterated`（复用 4B 的 CLIP 投影器，7.6GB）
  - **单块 reocr 回退**：qwen3_vl_4b 后端不适用于逐块重 OCR（整图检测+识别），单块 reocr 时回退到 manga-ocr 并标记 `ocr_fallback=True`，用户如需用 Qwen3-VL 重新识别应使用 reextract 路由（整图重检测）
- **配置参数**：
  - `qwen_vl_model`：Qwen3-VL OCR 后端使用的 Ollama 模型名（仅 `qwen3_vl_4b` 后端生效）
  - `vl_expand_ratio`：范围扩大到 `[0.0, 1.0]`
- **改动范围**：
  - `config.py`：新增 `qwen_vl_model` 字段（默认 `feadxus/Huihui-Qwen3-VL-4B-Instruct-abliterated:Q6_K`）；`vl_expand_ratio` clamp 范围扩大到 `[0.0, 1.0]`；`ocr_backend` 合法值新增 `qwen3_vl_4b`
  - `core/qwen_vl_ocr.py`：新增 `QwenVLOCR` 类（Ollama `/api/chat` 调用 + JSON 响应解析 + bbox clamp + 方向启发式）+ `QwenVLResult` dataclass
  - `pipeline/extract.py`：新增 `_extract_image_qwen_vl()` 函数；`extract()` / `reextract_image()` / `reextract_all_images()` 支持 `qwen_vl_ocr` 参数
  - `pipeline/runner.py`：`run_full_pipeline()` 透传 `qwen_vl_ocr`
  - `web/task_manager.py`：新增 `get_qwen_vl_engine()` 进程级单例（模型名变更时重建实例）
  - `web/routes/projects_rework.py`：reextract 路由处理 `qwen3_vl_4b` 后端
  - `web/routes/blocks.py`：reocr 路由处理 `qwen3_vl_4b` 后端（回退 manga-ocr + 标记 `ocr_fallback`）
  - `web/schemas.py`：`ConfigResponse` / `ConfigUpdate` 新增 `qwen_vl_model`
  - `web/routes/config.py`：`_config_to_response` 输出 `qwen_vl_model`
  - `web/templates/settings.html`：OCR 后端下拉新增 `qwen3_vl_4b` 选项；新增 `qwen_vl_model` 输入框；`vl_expand_ratio` 的 `max` 从 `0.5` 改为 `1.0`
  - `web/templates/project.html`：新增 `<span class="review-block-fallback badge badge-warn">` 黄色回退徽章
  - `web/static/modules/review-layout.js`：根据 `block.ocr_fallback` 显示/隐藏回退徽章
  - `web/static/css/components.css`：新增 `.badge-warn` 黄色徽章样式

#### Qwen3-VL 8B 后端 + 模型选择简化（V2.0.4.5）

V2.0.4.5 简化 Qwen3-VL 后端的模型配置：移除 UI 上独立的"Qwen3-VL 模型名"输入框，改为后端选项直接绑定默认模型；新增 `qwen3_vl_8b` 后端与 4B 同逻辑；移除与 `paddleocr_vl_manga` 重复的 `paddleocr_vl` 后端。

- **新增 `qwen3_vl_8b` 后端**：Qwen3-VL 8B 整图检测+识别，与 4B 同逻辑
  - 默认模型：`huihui_ai/qwen3-vl-abliterated:8b`（官方 8B 模型，含匹配的视觉投影器，避免自建 8B 复用 4B 投影器导致的 `n_embd` 维度不匹配错误）
  - 适用场景：显存充裕时使用 8B 提升识别质量
- **移除 `paddleocr_vl` 后端**：与 `paddleocr_vl_manga` 功能重复（仅 variant 不同），旧配置自动迁移到 `paddleocr_vl_manga`
- **模型选择简化**：移除 UI 上的"Qwen3-VL 模型名"输入框
  - 选 `qwen3_vl_4b` 后端 → 自动用 `feadxus/Huihui-Qwen3-VL-4B-Instruct-abliterated:Q6_K`
  - 选 `qwen3_vl_8b` 后端 → 自动用 `huihui_ai/qwen3-vl-abliterated:8b`
  - 高级用户如需自定义模型，可在 `config.toml` 设置 `qwen_vl_model` 覆盖（留空=用后端默认模型）
- **模型名解析优先级**（`get_qwen_vl_engine`）：
  1. 显式传入的 `model` 参数（最高，供高级场景使用）
  2. `AppConfig.qwen_vl_model` 非空（`config.toml` 自定义覆盖）
  3. `get_default_model_for_backend(ocr_backend)`（后端默认模型）
- **单例重建**：切换 4B/8B 后端时，`get_qwen_vl_engine` 检测到模型名变化自动重建 QwenVLOCR 实例
- **改动范围**：
  - `config.py`：`qwen_vl_model` 默认改为空字符串；`ocr_backend` 合法值新增 `qwen3_vl_8b`；移除 `paddleocr_vl`，旧配置自动迁移到 `paddleocr_vl_manga`
  - `core/qwen_vl_ocr.py`：新增 `get_default_model_for_backend()` 函数 + `_QWEN_VL_DEFAULT_MODELS` 映射表（8B 指向官方 `huihui_ai/qwen3-vl-abliterated:8b`）
  - `pipeline/extract.py`：`use_qwen_vl` 判断包含 `qwen3_vl_8b`；`use_hybrid` 移除 `paddleocr_vl`
  - `web/task_manager.py`：`get_qwen_vl_engine` 接收 `ocr_backend` 参数，按优先级解析模型名；`_run_pipeline` 透传 `ocr_backend`
  - `web/routes/projects_rework.py`：reextract / reocr 路由处理 `qwen3_vl_8b` 后端；移除 `paddleocr_vl` 分支
  - `web/routes/blocks.py`：单块 reocr 路由处理 `qwen3_vl_8b` 后端（回退 manga-ocr + 标记 `ocr_fallback`）
  - `web/schemas.py`：`ConfigResponse.qwen_vl_model` 默认改为空字符串
  - `web/templates/settings.html`：OCR 后端下拉新增 `qwen3_vl_8b` 选项；移除"Qwen3-VL 模型名"输入框（改为注释说明）；移除 `paddleocr_vl` 选项

#### Qwen-VL bbox 精度优化 + 模型名配置恢复（V2.0.4.6）

V2.0.4.6 针对 Qwen3-VL 后端 bbox 坐标严重不准的问题进行优化，并恢复 UI 上的模型名输入框。

- **问题背景**：qwen3_vl_4b 文字识别率高（最完整准确），但输出的 bbox 坐标"完全是乱的"，甚至无法匹配 manga-ocr 的实际文字块位置。根因：旧版 prompt 未告知模型图片尺寸，模型可能输出归一化坐标（0-1）或位置完全错乱
- **Prompt 优化**（`core/qwen_vl_ocr.py`）：
  - 静态 `_PROMPT` 类属性 → 动态 `_build_prompt(img_w, img_h)` 方法，注入实际图片尺寸
  - 明确告知"图片尺寸：宽 W × 高 H 像素"，坐标范围 `x∈[0,W]`、`y∈[0,H]`
  - 强调"不是 0-1 归一化小数，必须是整数像素值"
  - 要求"先观察每个文字区域的四条边界（上下左右各到哪个像素位置），再输出坐标"
  - 强调"bbox 必须紧贴文字边界，刚好包围所有文字像素，不要包含过多空白或气泡边框"
- **API 硬设置**（`detect_and_recognize` 请求体）：
  - `temperature` 0.1 → 0：提升坐标输出的确定性（bbox 精度优先于多样性）
  - 新增 `format: "json"`：强制 Ollama 返回合法 JSON，避免模型输出说明文字干扰解析
- **后处理增强**（`_parse_response`）：
  - bbox 过滤条件从 `宽高 <= 0` 升级为 `宽高 < 3 像素`，过滤 VLM 误报的噪声小框
- **恢复"Qwen-VL 模型名"输入框**（`web/templates/settings.html`）：
  - V2.0.4.5 曾移除该输入框，V2.0.4.6 恢复并改名为"Qwen-VL 模型名"
  - 留空时由 OCR 后端选项自动绑定默认模型（`qwen3_vl_4b`/`qwen3_vl_8b` 各自映射）
  - 填写后覆盖所有 `qwen3_vl_*` 后端的模型（高级用户可填任意 Ollama vision 模型名）
  - 不限于 Qwen 系列，任何 Ollama 已注册的多模态 vision 模型均可（如 `minicpm-v` / `llama3.2-vision`）
- **改动范围**：
  - `core/qwen_vl_ocr.py`：`_PROMPT` → `_build_prompt()`；`detect_and_recognize` body 加 `format="json"` + `temperature=0`；`_parse_response` 过滤条件升级
  - `web/templates/settings.html`：恢复"Qwen-VL 模型名"输入框（`data-field="qwen_vl_model"`）

#### Qwen3-VL 混合模式 + 扩边按短边计算（V2.0.4.7）

V2.0.4.7 将 qwen3_vl_* 后端改为混合模式（与 paddleocr_vl_manga 同逻辑），并将扩边算法改为按短边计算。

- **问题背景**：V2.0.4.6 的 prompt + API 优化后，qwen3_vl_4b 的 bbox 坐标精准度仍然不足（VLM 坐标能力有限），无法匹配 manga-ocr 的实际文字块位置。但 qwen3_vl_4b 的文字识别率最高（最完整准确）
- **解决方案**：放弃整图检测+识别（`detect_and_recognize`），改为混合模式：
  - comic-text-detector 检测 bbox + mask（专业检测模型，bbox 准确）
  - Qwen3-VL 对每个裁剪 bbox 逐块识别文字（高识别率）
  - 空识别回退 manga-ocr（与其他 VL 后端一致）
- **QwenVLOCR 新增 `recognize(crop)` 方法**（`core/qwen_vl_ocr.py`）：
  - 输入：裁剪的文字区域图（可能带扩边上下文）
  - 输出：纯文字字符串
  - 与 paddleocr_vl_manga 的 `recognize` 方法签名一致，供 `_extract_image_hybrid` 调用
  - `_clean_recognize_text` 清理模型偶尔输出的 ```json``` / 引号包裹
  - `detect_and_recognize`（整图模式）保留为备选方案，主流程不再调用
- **扩边算法改为按短边计算**（`pipeline/extract.py` `expand_bbox`）：
  - 旧版：`dx=int(w*ratio)`、`dy=int(h*ratio)`（按各自边长，窄框扩边不足）
  - 新版：`short=min(w,h)`、`pad=int(short*ratio)`（按短边，四边统一扩边量）
  - 示例：50×200 bbox，ratio=1.0 → short=50，pad=50 → 150×300
  - 优势：竖排窄框（如 50×200）也能获得足够的上下文宽度
- **vl_expand_ratio 上限提高**：1.0 → 2.0（按短边计算后需更大范围）
  - `config.py` clamp 范围 `[0.0, 2.0]`
  - `settings.html` 输入框 `max="2.0"`，提示文案更新为"按短边计算扩边量"
- **改动范围**：
  - `core/qwen_vl_ocr.py`：新增 `recognize` + `_clean_recognize_text` + `_RECOGNIZE_PROMPT`
  - `pipeline/extract.py`：`expand_bbox` 按短边计算；`use_hybrid` 包含 qwen3_vl_*；移除 `use_qwen_vl` 分支，qwen3_vl_* 走 `_extract_image_hybrid`
  - `web/routes/projects_rework.py`：reextract 路由 qwen3_vl_* 改为混合模式；reocr 路由 qwen3_vl_* 走 VL 扩边识别路径；`_get_recognize_fn` 新增 qwen3_vl_* 支持
  - `web/routes/blocks.py`：单块 reocr 路由 qwen3_vl_* 走 VL 扩边识别路径（不再回退 manga-ocr）
  - `config.py`：`vl_expand_ratio` clamp 上限 1.0 → 2.0
  - `web/templates/settings.html`：扩边比例输入框 `max="2.0"`，提示文案更新

#### Qwen3-VL OCR 抽风抑制（V2.0.4.8）

V2.0.4.8 修复 Qwen3-VL `recognize` 模式下模型抽风输出大量重复字符（如"あぁぁぁ..."几百字，原文实际仅 20 字）的问题，三重保险递进抑制：

- **问题根因**：
  - prompt 过于啰嗦（4 条要求），模型易困惑
  - `num_predict=2048` 给了模型过大生成空间，陷入 self-reinforcing loop
  - 无重复抑制机制，模型选最高概率 token 时易陷入死循环
  - 连锁反应：OCR 输出垃圾 → 翻译输入垃圾 → 翻译也输出重复字符被 `num_predict` 截断
- **三重保险**：
  1. **prompt 极简化**（`core/qwen_vl_ocr.py` `_RECOGNIZE_PROMPT`）：
     - 旧版 4 条要求 → 新版一句话："识别图中文字，保持原文不翻译。仅输出文字，多行用换行分隔，无文字输出空行。"
  2. **生成参数抑制**（`recognize` 方法 `options`）：
     - `num_predict` 2048 → 512（漫画单框文字 < 256 字，512 token 足够）
     - 新增 `repeat_penalty=1.3`（Ollama 默认 1.1，提高到 1.3 遏制重复 token 循环）
  3. **后处理兜底**（`_clean_recognize_text` + `_truncate_repeated_chars`）：
     - 检测同一字符连续重复 > 15 次的模式，截断到 15 次
     - 正则 `(.)\1{15,}`（`re.DOTALL` 含换行符），替换为该字符 × 15
     - 只截断不丢弃：保留前 15 个重复字符（够识别，不触发 manga-ocr 回退）
     - 正常短重复（如"ハハハ"笑声 3 次）不受影响
- **改动范围**：
  - `core/qwen_vl_ocr.py`：`_RECOGNIZE_PROMPT` 简化；`recognize` options 调参；`_clean_recognize_text` 加重复截断；新增 `_truncate_repeated_chars` 静态方法
  - `tests/core/test_qwen_vl_ocr.py`：新增 10 个测试覆盖重复截断与清理流程

#### OCR 回退标记修复 + 横幅提示（V2.0.4.9）

V2.0.4.9 修复 OCR 回退标记（`ocr_fallback`）在 Web 文字块列表中不显示的问题，并将原有内联小徽章升级为文字块上方的黄色横幅：

- **根因**：`_build_images_data`（`web/routes/projects_lifecycle.py`）构造 `BlockResponse` 时遗漏 `ocr_fallback` 字段，导致 `GET /api/projects/{leaf}` 始终返回 `ocr_fallback: false`（默认值），前端徽章永远不显示
- **修复**：`BlockResponse` 构造补充 `ocr_fallback=b.ocr_fallback`，项目详情 API + reextract 端点均受益（共用 `_build_images_data`）
- **UI 升级**：
  - **ReviewLayout 侧边栏**：从 header 行内联小徽章「退回manga」改为文字块上方的全宽黄色横幅「退回至manga ocr识别」（`.review-block-fallback-banner` CSS 类）
  - **Polling 块表格**：回退文案从「回退」改为「退回至manga ocr识别」，与 ReviewLayout 保持一致
- **改动范围**：
  - `web/routes/projects_lifecycle.py`：`_build_images_data` 补充 `ocr_fallback` 字段
  - `web/templates/project.html`：`review-block-row-template` 移除 header 内联徽章，新增块上方横幅 div
  - `web/static/modules/review-layout.js`：选择器从 `.review-block-fallback` 改为 `.review-block-fallback-banner`
  - `web/static/modules/polling.js`：回退文案改为「退回至manga ocr识别」
  - `web/static/css/components.css`：新增 `.review-block-fallback-banner` 样式（黄底 #ffc107 + 棕字 #856404 + 居中）
  - `tests/web/test_routes_projects.py`：新增 `test_get_project_returns_ocr_fallback_field` 验证 API 返回 `ocr_fallback`

#### PaddleOCR 后端修复（V2.0.4.9）

V2.0.4.9 修复 `paddleocr` 与 `paddleocr_vl_manga` 两个后端在 PaddleOCR 3.7.0 下的报错：

- **paddleocr 后端**：`PaddleOCR.predict()` 不接受 `np_image` 关键字参数
  - **根因**：PaddleOCR 3.x 的 `predict()` 第一个参数名是 `input`，非 `np_image`
  - **修复**：`paddle_ocr.py` 的 `predict(np_image=...)` → `predict(input=...)`
- **paddleocr_vl_manga 后端**：`.models/PaddleOCR-VL/PP-DocLayoutV2/inference.yml` 不存在
  - **根因**：`_DEFAULT_LAYOUT_DIR` 硬编码指向原版目录 `.models/PaddleOCR-VL/PP-DocLayoutV2`，但用户只下载了 manga 仓库（`.models/PaddleOCR-VL-For-Manga/`），原版目录不存在
  - **修复**：`paddle_ocr_vl.py` `__init__` 中，当 `variant="manga"` 且未显式指定 `layout_model_dir` 时，layout 目录指向 `.models/PaddleOCR-VL-For-Manga/PP-DocLayoutV2`（manga 仓库自带的 layout 模型）
- **改动范围**：
  - `core/paddle_ocr.py`：`predict(np_image=...)` → `predict(input=...)`
  - `core/paddle_ocr_vl.py`：`__init__` 的 layout 目录选择逻辑增加 manga variant 分支

#### Ollama num_ctx 同步 + 翻译解析优化（V2.0.5）

V2.0.5 修复翻译阶段「后面几页没翻译」和「强行提取的译文保留 `""` 符号」两个问题：

- **num_ctx 未传给 Ollama（后面几页没翻译的根因）**
  - **根因**：`_call_ollama` / `_call_ollama_generate`（`core/translator.py`）的 `options` 只传 `temperature` 和 `num_predict`，未传 `num_ctx`。Ollama 使用 Modelfile 默认值（通常 4096），但分块预算按 `context_size`（如 16384）计算，导致 chunk prompt 超 4096 时输入被截断 → JSON 不完整 → 解析失败 → 后续 chunk 持续超限失败
  - **修复**：两个端点的 options 新增 `"num_ctx": self._context_size`，设置页的 context_size 自动同步到 Ollama，分块预算与实际窗口一致
- **正则提取不还原 JSON 转义（"" 残留根因）**
  - **根因**：`_extract_items_by_regex` 的正则 `(.*?)"` 非贪婪匹配译文值，不处理 `\"` 转义。译文内含 ASCII `"` 时回溯后 group(2) 保留 `"` 字符
  - **修复**：正则改为 `((?:[^"\\]|\\.)*)` 正确匹配 JSON 转义序列；匹配后用 `json.loads(f'"{raw_value}"')` 安全还原转义（`\"`→`"`, `\\`→`\`），失败时原样返回
- **单块容错不过滤首尾引号**
  - **根因**：单块容错（尝试 5）只过滤「译文：」前缀，不过滤 LLM 可能包裹的首尾引号（如 `"你好"` 或 `「你好」`）
  - **修复**：新增 `_strip_paired_quotes()` 函数，仅当首尾恰好是配对引号时去除（ASCII `"`、中文 `""`、日式 `「」『』`），中间引号保留
- **改动范围**：
  - `core/translator.py`：
    - `_call_ollama` / `_call_ollama_generate`：options 新增 `num_ctx`
    - `_extract_items_by_regex`：正则改进 + `json.loads` 还原转义
    - 新增 `_QUOTE_PAIRS` 常量 + `_strip_paired_quotes()` 函数
    - 单块容错（尝试 5）调用 `_strip_paired_quotes`
  - `tests/core/test_translator.py`：新增 18 个测试（num_ctx 同步 3 个 + 正则提取 5 个 + 单块容错引号清理 10 个）
- **不涉及**：分块参数（`CHUNK_INPUT_BUDGET_RATIO` / `NUM_PREDICT_RATIO`）保持不变；prompt 模板不变；`api_translator.py` 共用解析逻辑自动受益

#### WSL 打开目录 + 字体文件迁移（V2.0.6）

V2.0.6 修复 WSL 环境下无法打开项目目录的问题，并将大体积字体文件迁移至 `.models/fonts/` 统一管理：

- **WSL 打开目录失败**
  - **根因**：`open_project_folder`（`web/routes/projects_lifecycle.py`）在 Linux 分支用 `xdg-open`，但 WSL 环境无 `xdg-open`，报错 `[Errno 2] No such file or directory: 'xdg-open'`
  - **修复**：Linux 分支新增 WSL 检测（`which wslpath`），WSL 环境用 `wslpath -w` 将 `/mnt/e/xxx` 转为 `E:\xxx`，再调用 `explorer.exe` 打开 Windows 资源管理器；普通 Linux 仍用 `xdg-open`
- **字体文件迁移至 `.models/fonts/`**
  - **原因**：`manga_translator/fonts/` 下 5 个字体文件共 ~108MB，属于大体积模型类文件，应与其他模型统一存放在 `.models/` 下
  - **迁移**：`manga_translator/fonts/*.ttc *.ttf` → `.models/fonts/`
  - **代码**：`_builtin_font_path()` 从 `Path(__file__).parent / "fonts"` 改为 `config.effective_models_dir() / "fonts"`，通过配置的 models_dir 获取路径
  - **打包**：`pyproject.toml` 的 `package-data` 移除 `fonts/*.otf`、`fonts/*.ttf`
  - **文档**：`fonts/README.md` 更新为迁移说明，指向 `.models/fonts/`
- **AGENTS.md 新增规则**：所有体积较大的模型类文件（字体、模型权重、ONNX 等）统一存放在 `.models/` 下，不得放在 `manga_translator/` 包目录内

#### 静态文件协商缓存（V2.0.6.1）

V2.0.6.1 修复前端 JS/CSS 修改后浏览器仍使用旧缓存的问题（V2.0.4.9 `ocr_fallback` 黄标不显示的根因）：

- **根因**：`web/app.py` 用原生 `StaticFiles` 挂载 `/static`，未设置 `Cache-Control` 头，浏览器对 ESM 模块（`<script type="module">`）采用启发式缓存（基于 `Last-Modified`），可能长时间不验证。导致 `review-layout.js` / `polling.js` 的最新渲染逻辑未加载。
- **修复**：新增 `NoCacheStaticFiles(StaticFiles)` 子类，重写 `get_response` 给所有静态响应加 `Cache-Control: no-cache, must-revalidate`。浏览器每次使用前必须发条件请求验证 `ETag`/`Last-Modified`，文件未变返回 304（无 body），变了返回 200。
- **生效条件**：用户首次硬刷新一次（Ctrl+Shift+R）清掉旧缓存后，后续静态资源修改可即时生效。
- **改动范围**：`web/app.py` 新增 `NoCacheStaticFiles` 类 + 替换 `app.mount("/static", ...)` 调用

#### 流水线阶段统计状态框（V2.0.7）

V2.0.7 在项目详情页 stepper 下方新增**阶段运行结果状态框**，累计显示所有已完成阶段的统计摘要：

- **需求背景**：用户运行全流程后，前端没有直观的阶段运行结果汇总。日志显示"块 blk_167_003 回退 manga-ocr 成功""提取 [169/172] 179.jpg"等，但用户想一眼看到各阶段的成功/回退/失败统计。
- **数据模型**：`ImageRecord` 新增 `failed: bool` 字段（标记整图提取/嵌字失败的图片，与"无文字"图片区分）；`Project` 新增 `stage_stats: dict` 字段（持久化各阶段统计快照）
- **统计计算**：新增 `compute_extract_stats`、`compute_translate_stats`、`compute_embed_stats` 三个辅助函数，在每个 pipeline 阶段完成时调用并写入 `project.stage_stats`
- **API 返回**：`ProgressResponse` 新增 `stage_stats` 字段，通过 SSE 推送和 `/progress` 轮询返回；`GET /api/projects/{leaf}` 项目详情也返回 `stage_stats`
- **前端渲染**：`polling.js` 新增 `renderStageStats` 和 `shortenBlockId` 函数，在 `handleProgressData` 和 `refreshProject` 中调用，实时渲染状态框
- **状态框格式**：
  - 提取：`提取：共 172 张图片，成功 170 张，回退 2 张（16_001,19_003），失败 2 张（17,23）`
  - 翻译：`翻译：共 680 块，成功 678 块，失败 2 块（006_001,008_003）`
  - 嵌字：`嵌字：共 170 张图片，成功 168 张，失败 2 张（17,23）`
  - 嵌字（V2.3.9 起）：SD 修复检出色块且 9 组参数重修复全部失败、回退首次结果时追加声明，格式 `嵌字并导出：共 170 张图片，成功 170 张，002_004 含色块`（块编号用原始格式如 `002_004`，多个用「、」分隔）
- **改动范围**：`models/project.py`、`pipeline/extract.py`、`pipeline/translate.py`、`pipeline/embed.py`、`web/schemas.py`、`web/task_manager.py`、`web/routes/projects_lifecycle.py`、`web/templates/project.html`、`web/static/modules/polling.js`、`web/static/css/components.css`

#### 设置页布局优化（V2.0.8）

V2.0.8 优化设置页（`/settings`）表单布局，解决矮 fieldset 下方留白、操作按钮位置不便、长提示文字挤压选项框三个问题：

- **瀑布流自动补位**：`.settings-form` 从 `grid` 双列改为 `column-count: 2` 多列瀑布流，fieldset 加 `break-inside: avoid` 防拆断。矮框后自动补下一个框，消除原行布局下矮框下方的空白；底部保存/重置按钮用 `column-span: all` 跨两列。窄屏（≤1400px）回退单列。排列顺序由「左右成对」变为「先填满左列再溢出右列」
- **顶部保存/重置按钮**：标题「流水线参数设置」改为 flex 行，右侧新增一组「保存」「重置」按钮（复用已挂载的 `window.saveSettings / loadSettings`），底部按钮组保留，方便上下滚动时随时保存
- **选项框优先 + 提示截断**：`.form-hint` 改为单行 `ellipsis` 截断（`max-width: 240px`），完整内容由 JS 注入 `title` 属性，悬停即可查看全文。select / number 控件因此拿到更多空间，选项内容（如分块策略、摘要预算比例）完整可见
- **改动范围**：`web/templates/settings.html`、`web/static/css/layout.css`

### 图像输出优化
集成外部工具压缩输出图片，保留画质同时减小体积：
- **优化策略**：`off` / `lossless` / `lossy` / `auto`（默认无损优先）
- **工具发现顺序**：配置 `optimizer_tools_dir` → 系统 PATH → `{tools_dir}/{name}.exe` → `{cwd}/tools/{name}` → 全部失败跳过优化
- **质量保障**：ICC 色彩配置保留、JPEG 4:4:4 色度采样（`subsampling=0`）、alpha 通道预检、JPEG quality=100、WebP quality=95、PNG 无损 optimize
- **工具失败容忍**：任何工具失败/超时返回原路径，不阻塞流程

## 安装

### 环境要求
- Python 3.10+
- [Ollama](https://ollama.ai/) 本地服务（用于本地翻译）或任意 OpenAI 兼容 API 服务商
- 可选：CUDA GPU（加速 OCR 与 LaMa 修复）

### 安装步骤

```bash
# 克隆仓库
git clone <repo-url>
cd MangaCN

# 1. 核心依赖（Pillow / numpy / typer / httpx / pydantic / tomli-w）
pip install -e .

# 2. Web 工作台依赖（启动 Web 服务必需）
pip install -e ".[web]"

# 3. OCR 与文字检测依赖（执行提取阶段必需；仅浏览 Web 工作台可不装）
#    comic-text-detector 内嵌于 manga_translator.core，无需单独安装
pip install -e ".[ocr]"

# 4. 开发与测试依赖
pip install -e ".[dev]"

# 5. 修复后端（按需选一）
pip install -e ".[onnx]"   # LaMa 系列修复后端（CPU 推理）
pip install -e ".[gpu]"    # LaMa 系列 + GPU 加速（与 onnx 二选一，互斥）
pip install -e ".[manga]"  # big_lama_manga 后端（需 PyTorch）
# V2.3.5：sd_inpainting 后端（Anything V4.0 + LCM-LoRA 扩散修复）
pip install -e ".[sd]"  # 需先安装 torch

# 6. PyTorch（big_lama_manga 后端 + manga-ocr safetensors 强制需要）
#    torch >= 2.6 用于规避 CVE-2025-32434（torch.load 漏洞）
#    CUDA 12.4 示例（其他版本见下表）：
pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu124
```

> **V1.18.1 BREAKING**：`white` 修复后端已重命名为 `solid_fill`（行为升级：避开 bbox 四角黑线，改用算术平均）。旧配置 `inpainter = "white"` 加载时会报 `ConfigError`，请改为 `inpainter = "solid_fill"`（等价升级）或 `inpainter = "dominant_fill"`（对网点/纹理背景更鲁棒）。

### 项目位置迁移

config.toml 默认不写死项目路径，模型与缓存目录会自动跟随 editable install 位置。移动项目到新位置后，只需重新执行 editable install 更新包查找路径，无需改任何配置。

**迁移步骤：**

```bash
# 1. 移动项目目录到新位置
Move-Item "E:\work\MangaCN" "E:\new_path\MangaCN"

# 2. cd 到新目录，重装 editable install（--no-deps 跳过依赖，只更新 .pth/.py 路径指向）
cd E:\new_path\MangaCN
python -m pip install -e . --no-deps
```

耗时约 5 秒，依赖包不重装。

**自动跟随项目移动的配置（无需修改）：**

| 字段 | 默认值 | 解析路径 |
|---|---|---|
| `models_dir` | `""`（空） | 自动用 `<包安装目录>/.models/` |
| `hf_home` | `""`（空） | 自动用 `<包安装目录>/.models/hf/` |
| `inpainter` / `inpainter_name` | `"solid_fill"` | 与路径无关 |
| `optimizer_tools_dir` | 外部工具路径 | 与项目位置无关，不随项目移动 |

**模型目录会跟着项目走**：`.models/` 目录如果在项目根内（默认位置），会随项目一起移动，自动生效，无需重新下载模型权重。

> **关键**：不要把 `models_dir` 写死为项目绝对路径（如 `models_dir = "E:\work\MangaCN"`），否则迁移后会找不到模型，且路径中的反斜杠在 TOML 字符串中需转义（`\w` `\M` 是非法转义，会触发 `TOMLDecodeError`）。留空使用默认值即可。

> **onnx 与 gpu 互斥**：onnxruntime（CPU）与 onnxruntime-gpu 安装的模块名均为 `onnxruntime`，同时安装会导致后装者覆盖前者文件。安装 `[gpu]` 后若再装依赖 onnxruntime 的包，需手动确认 onnxruntime-gpu 未被覆盖。Web 设置页「检测 CUDA 环境」可诊断。

> **onnxruntime-gpu 版本与 CUDA 对应**：onnxruntime-gpu 1.20+ 需要 CUDA 13，onnxruntime-gpu 1.19.x 兼容 CUDA 12.x。若系统是 CUDA 12.4（torch cu124），应安装 `uv pip install onnxruntime-gpu==1.19.2`，误装 1.20+ 会因 `libcudart.so.13` 缺失导致 import 失败。

> **CUDA 版本对应表**：CUDA 11.8 → `cu118`；CUDA 12.1 → `cu121`（torch 最高 2.5.1，**不满足 CVE 修复要求**）；CUDA 12.4 → `cu124`（torch 2.6.0+，推荐）；CUDA 12.6 → `cu126`。显卡驱动较新建议直接用 cu124。

> **V2.0.3 GPU 检测增强**：`/api/config/cuda-check` 新增 paddlepaddle-gpu 检测（`paddle_version` / `paddle_cuda_available` / `paddle_device_count` 字段），独立于 onnxruntime。paddleocr / paddleocr_vl_manga 后端依赖 paddlepaddle-gpu，LaMa inpainting 依赖 onnxruntime-gpu，两者互不影响。设置页「检测 CUDA 环境」面板新增 paddle 行，绿色表示 GPU 可用，红色表示仅 CPU。

### 准备翻译后端

**Ollama（本地）：**
```bash
ollama serve
ollama pull qwen2.5:7b
```

**OpenAI 兼容 API（云端）：** 在 Web 设置页或配置文件填入 `translator_backend`（`deepseek` / `qwen` / `gpt` / `kimi`）+ `api_key` + `api_base_url`（留空使用服务商默认）+ `api_model`。

### 准备字体

工具按以下顺序查找 CJK 字体：
1. 配置文件 `font_path` 指定的路径
2. 内置 `.models/fonts/NotoSansCJKsc-Regular.ttc`（需自行下载放置）
3. 系统 CJK 字体（Windows: 微软雅黑/simhei；macOS: PingFang；Linux: Noto CJK）

如需使用 Noto Sans CJK SC，从 [GitHub Releases](https://github.com/notofonts/noto-cjk/releases) 下载 `NotoSansCJKsc-Regular.ttc` 放到 `.models/fonts/`。

## 快速开始

### 一键全流程

```bash
# 单个叶子文件夹
manga-translator run /path/to/manga_folder

# 递归处理所有叶子文件夹（多章节批处理）
manga-translator run /path/to/manga_root --recursive
```

输出位于 `{叶子文件夹}/output/`，与原图同名。

### 分阶段执行

```bash
# 1. 提取（检测 + OCR）
manga-translator extract /path/to/manga_folder

# 2. 翻译（调用 Ollama 或 OpenAI 兼容 API）
manga-translator translate /path/to/manga_folder \
    --model qwen2.5:7b \
    --context-size 4096

# 3. 嵌字（修复 + 渲染）
manga-translator embed /path/to/manga_folder --inpainter lama_mpe
```

分阶段执行便于在翻译后人工校对 `project.json` 中的译文，再执行嵌字。

### 校对检查点

```bash
# 翻译完成后暂停在 awaiting_review，等待 Web 端校对通过再嵌字
manga-translator run /path/to/manga_folder --review-checkpoint
```

`--review-checkpoint` 用于「翻译 → 人工校对 → 嵌字」的人工介入工作流。仅单叶子模式生效；批处理模式下请通过 Web 工作台逐叶子触发。

### CLI 命令参考

| 命令 | 说明 |
|---|---|
| `extract FOLDER` | 阶段1：提取文字（检测 + OCR） |
| `translate FOLDER` | 阶段2：翻译（调用 LLM） |
| `embed FOLDER` | 阶段3：嵌字（修复 + 渲染） |
| `run FOLDER` | 全流程：提取→翻译→嵌字 |
| `web` | 启动 Web 工作台 |
| `config show` | 显示当前配置 |
| `config set KEY VALUE [--target user\|workspace]` | 设置配置项 |
| `version` | 显示版本号 |

### 常用选项

| 选项 | 说明 |
|---|---|
| `--orientation {auto,vertical,horizontal}` | 强制排版方向（默认 auto） |
| `--ollama-url URL` | Ollama 服务地址（默认 http://localhost:11434） |
| `--model NAME` | LLM 模型名称（默认 qwen2.5:7b） |
| `--context-size N` | 上下文窗口大小 tokens（默认 4096） |
| `--inpainter {solid_fill,dominant_fill,grid_fill,lama_mpe,lama_large,big_lama_manga,lama_manga,lama_manga_dynamic,sd_inpainting}` | 修复后端（默认 solid_fill） |
| `--device {auto,cuda,cpu}` | 修复后端推理设备（默认 auto） |
| `--output-format {keep,png,jpeg,webp}` | 输出图片格式（默认 keep 保留原格式） |
| `--optimizer {auto,off,lossless,lossy}` | 图像优化策略（默认 auto 无损优先） |
| `--optimizer-tools-dir PATH` | 外部优化工具目录（留空跳过优化） |
| `--webp-quality INT` | WebP 输出质量 1-100（默认 95） |
| `--font PATH` | 字体文件路径 |
| `--recursive / -r` | 递归处理所有叶子文件夹 |
| `--no-resume` | 忽略已有 project.json，从头开始 |
| `--review-checkpoint` | 翻译完成后暂停在校对检查点（仅单叶子模式） |
| `--verbose / -v` | 详细日志输出 |

> 注：`embed_stroke_width` / `embed_stroke_color` / `keep_clean_image` 等 V1.16/17 字段无 CLI flag，通过 `config set` 命令、Web 设置页或编辑配置文件设置。

### Web 命令选项

```bash
manga-translator web [--root PATH] [--host HOST] [--port PORT] [--reload]
```

未指定 `--root` / `--host` / `--port` 时从配置文件读取（默认 127.0.0.1:8000）。不指定 `--root` 时首页显示「选择漫画目录」按钮，浏览器内通过目录浏览器选择并持久化。

## 工作流

```
┌─────────────┐    ┌──────────────┐    ┌─────────────┐
│  1. EXTRACT │ -> │ 2. TRANSLATE │ -> │  3. EMBED   │
│ 检测+OCR    │    │ 分块+LLM翻译 │    │ 修复+嵌字   │
└─────────────┘    └──────────────┘    └─────────────┘
       ↓                  ↓                   ↓
   写 project.json   更新 translation     输出 output/
```

### 叶子文件夹结构

工具以「叶子文件夹」为单位处理。叶子定义：**不含子文件夹且至少有 1 张图片**的目录。

```
my_manga/
├── vol1/
│   ├── ch1/          ← 叶子文件夹
│   │   ├── page_001.jpg
│   │   ├── page_002.jpg
│   │   └── ...
│   └── ch2/          ← 叶子文件夹
│       └── ...
└── vol2/
    └── ch3/          ← 叶子文件夹
        └── ...
```

对 `my_manga/` 执行 `--recursive` 会自动发现 ch1、ch2、ch3 并独立处理。

### 项目状态文件

每个叶子文件夹下生成 `.manga_translator/project.json`（V2.1.6 起仅存元信息，图片与文字块数据存于 SQLite）：

```json
{
  "root_path": "/path/to/ch1",
  "stage": "embedded",
  "images": [],              // V2.1.6 起 images 在 SQLite 中，JSON 中始终为空数组
  "image_count": 10,         // V2.1.6 缓存字段：图片总数
  "block_count": 85,         // V2.1.6 缓存字段：文字块总数
  "image_hashes": [...]      // 兼容旧版
}
```

V2.1.6 之前旧项目的 `project.json` 首次加载时自动迁移至 SQLite，迁移后 `images` 字段替换为 `[]`。如需手动编辑译文，可通过 Web 工作台校对页操作，或停止服务后直接编辑 SQLite（`.manga_translator/project.db`）中的 `blocks` 表。

V2.1.7 在用户目录 `~/.manga_translator/index.db` 中维护全局跨项目索引，缓存所有项目的 stage / image_count / block_count 等摘要字段。项目列表页优先查索引（1 次 SQLite 查询），避免全盘扫描 + 逐个读取 `project.json`。索引在 `save_project` 时自动同步，Web 服务启动时自动重建。

### 翻译分块策略

漫画可能数百页，文字量超出 LLM 上下文窗口。处理策略：
1. 用户通过 `--context-size` 指定上下文窗口大小
2. 若所有文字 ≤ 上下文的 80% → 单次翻译
3. 否则按图片顺序分块，每块 ≤ 上下文的 60%
4. 每块翻译完成后，LLM 生成约 200 字前文摘要，作为下一块的上下文

这保证了跨页对白、角色语气、术语的连贯性。Token 预算一次性全局计算，无外部 tokenizer 依赖。

## Web 工作台

> **新手请先阅读 [小白指南](docs/web-workbench-guide.md)**：从安装到使用的完整图文教程。

FastAPI Web 工作台支持在浏览器中查看项目、启动流水线、人工校对 OCR 与译文、触发嵌字。

### 启动

#### 方式一：原生启动（WSL/Linux/macOS）

```bash
manga-translator web
```

浏览器访问 `http://localhost:8000/`。首次进入会看到「选择漫画目录」引导卡片，点击后弹出目录浏览器 modal 浏览文件系统选定漫画库根目录，持久化到 `~/.manga_translator/config.toml` 的 `web_roots` 字段。

#### 方式二：Windows 开发 + WSL 运行（推荐）

项目采用「Windows 开发，WSL 运行」模式：在 Windows 端编辑代码，在 WSL 端运行服务（GPU 加速可用）。为简化操作，提供以下启动方式：

- **`MangaCN-Launcher.exe`**（双击启动，V2.0.10）
  - 2.1MB 单文件，无需任何运行时依赖
  - 双击后弹出控制台窗口，显示 WSL 端服务日志
  - 关闭窗口 → 自动停止服务（**禁止后台运行**）
  - 可选端口：`MangaCN-Launcher.exe -port 8001`
  - 源码位于 [launcher/main.go](file:///e:/work/MangaCN/launcher/main.go)
  - 也可通过 [start-MangaCN-web.ps1](file:///e:/work/MangaCN/start-MangaCN-web.ps1) 启动，该脚本会先清理旧后台进程再委托给 EXE

- **[start-web.bat](file:///e:/work/MangaCN/start-web.bat)**：双击启动
  1. 停止 WSL 内旧服务
  2. 同步 Windows 代码到 WSL（`/mnt/e/work/MangaCN/manga_translator/*` → `/home/dio/MangaCN/manga_translator/`）
  3. 在 WSL 内后台启动 `manga-translator web`（nohup，关终端不退出）
  4. 自动获取 WSL IP 并设置 `netsh portproxy` 转发（需管理员权限）
  5. 验证服务并打开浏览器访问 `http://localhost:8000`

- **[stop-web.bat](file:///e:/work/MangaCN/stop-web.bat)**：双击停止
  1. 停止 WSL 内 web 服务
  2. 清理 portproxy 转发规则

> **注意**：`start-web.bat` 需要管理员权限（portproxy 规则要求）。右键 → 以管理员身份运行。
> WSL 重启后 IP 会变，重新运行 `start-web.bat` 会自动更新 portproxy 规则。
> **MangaCN-Launcher.exe** 不需要管理员权限，但也不处理 portproxy 转发（直接访问 WSL IP 而非 localhost）。

### 路径自动转换（V2.0.1）

Windows 开发 + WSL 运行模式下，前端目录浏览器传入的 Windows 路径（如 `e:\work\MangaCN\某漫画`）会被后端自动转换为 WSL 路径（`/mnt/e/work/MangaCN/某漫画`），转换逻辑位于 `manga_translator/web/routes/fs.py:_normalize_path_for_wsl`：

- 仅在 `sys.platform == "linux"`（WSL 环境）时转换
- Windows 原生运行时原样返回
- 支持 `e:\...` / `E:\...` / `e:/...` / `E:/...` 四种格式
- 反斜杠统一转为正斜杠

应用端点：
- `GET /api/fs/list`：目录浏览
- `POST /api/root`：切换项目根目录
- `POST /api/roots`：新增根目录

### 首次使用流程

1. 安装 web extras：`pip install -e ".[web]"`
2. 启动服务：`manga-translator web`（或双击 `start-web.bat`）
3. 浏览器访问 `http://localhost:8000/`，选择漫画目录（支持直接粘贴 Windows 路径）
4. 点击顶部「设置」链接配置 Ollama / 翻译后端 / 字体 / 修复后端 / 输出格式等参数
5. 在列表页选择项目，进入详情页
6. 点击「开始」按钮启动流水线
7. 翻译完成后页面自动暂停在校对点
8. 校对 OCR 文字与译文（点击缩略图查看 bbox 预览）
9. 点击「校正继续」按钮触发嵌字
10. 嵌字完成后状态徽章变为 `embedded`

> **提示**：未安装 web extras 时执行 `manga-translator web` 会友好报错，请先 `pip install -e ".[web]"`。

### 实时状态推送（SSE）

任务状态变化通过 SSE（Server-Sent Events）实时推送，替代传统的 2s 短轮询：
- **单项目详情页**：`GET /api/projects/{leaf}/events` 推送任务全量快照
- **批量任务**：`GET /api/projects/batch/{id}/events` 推送聚合状态
- 状态变化延迟从 2s 降至接近 0，前端进度条平滑更新
- 15s 心跳保活 + clear_status 哨兵退出双保险
- visibilitychange 隐藏时关闭 SSE 节省连接
- 保留 `GET /progress` 一次性查询（页面加载/SSE 连接前补刷）与首页 5s 轻量轮询

### 校对流程

#### 流程阶段指示器
项目详情页顶部 4 步 Stepper（提取→翻译→校对→嵌字），当前阶段高亮脉冲动画，已完成阶段显示绿色对勾，未到达阶段显示灰色细圈；空状态下统一显示 pending 避免误判。

#### 按钮状态机
- 空闲：「开始」「刷新」「删除记录」
- 运行中：「运行中...」「中止」「刷新」
- 暂停在校对点：「重新开始」「校正继续」「刷新」
- 完成/失败/中止：「重新开始」「刷新」「删除记录」

「校正继续」按钮自动读取 `stage` 选择对应端点（`awaiting_*_review` → `/resume`；`extracted` → `/translate`；`translated/approved` → `/embed`），无需用户判断当前所处的暂停阶段。

「删除记录」按钮调用 `DELETE /api/projects/{leaf}` 删除 `.manga_translator/` 元数据目录（保留原图与 `output/`），用于「重新开始流程」场景。任务运行中禁用删除以避免与后台线程竞争。

#### bbox 可视化编辑
通过校正与校对界面的缩略图条带选择图片后，可在左侧大图上操作 bbox 编辑器，Canvas 2D 渲染文字区域矩形框：
- 拖拽四角手柄调整区域大小
- 拖拽矩形内部整体移动
- 释放鼠标自动 PATCH 保存新 bbox
- 空白处拖拽可画框创建新块（弹出确认 modal）

#### 校正分屏布局
- **上半区（缩略图条带）**：横向滚动展示所有图片缩略图，支持单页数量调节与翻页
- **下半区左侧（大图画布）**：渲染当前选中图片，可叠加 bbox 框
- **下半区右侧（块列表侧边栏）**：渲染当前图片的所有文字块，每块含 OCR / 译文 textarea + 状态徽章 + 单块「OCR」「翻译」按钮 + 删除按钮
- **图块双向高亮联动**：点击 canvas 块 ↔ 侧边栏行高亮同步 + 平滑滚动

#### 键盘快捷键
- **Tab**：跳转下一个块编辑区
- **Ctrl+S**：强制保存当前编辑区
- **Esc** / 点击 modal 外侧背景：关闭 modal
- OCR 校对模式：**J/↓** 下一块，**K/↑** 上一块，**R** 重新 OCR 当前块

#### 仅提取阶段
取消勾选「翻译」与「嵌字并导出」阶段开关，勾选「提取后暂停校对」开关，点击「开始」即只执行 OCR 检测与识别，跳过翻译和嵌字，提取完成后自动暂停供人工校正。

#### 嵌字前后对比
嵌字完成后，可通过单块「重新嵌字」触发重新嵌字，拖拽分界线对比原图与嵌字后效果。

### 多根目录管理

首页顶部「切换目录」按钮打开根目录管理 modal，列表化展示所有挂载根目录：
- **active 高亮**：当前根目录绿色边框 + 浅绿背景
- **失效路径标注**：不存在的路径红色显示并附 tooltip
- **切换**：非 active 项显示「切换」按钮
- **删除**：每项「删除」按钮，二选一：清缓存删除 / 仅从列表移除
- **添加**：modal 内「+ 添加新根目录」按钮打开目录浏览器

`AppConfig.web_roots` 支持多根目录挂载（限长 20 项）。旧配置只写 `web_root` 时，`load_config` 透明迁移到 `web_roots` 首位，无需手动改写。

## 配置

配置文件位于（按优先级，高到低）：
1. CLI / Web 显式参数
2. 工作区 `./.manga_translator.toml`
3. 用户目录 `~/.manga_translator/config.toml`
4. 内置默认值

### 示例配置

```toml
# 翻译后端
translator_backend = "ollama"           # ollama / deepseek / qwen / gpt / kimi
ollama_url = "http://localhost:11434"
ollama_model = "qwen2.5:7b"
context_size = 4096
api_key = ""                            # OpenAI 兼容 API 用
api_base_url = ""                       # 留空使用服务商默认
api_model = ""                          # OpenAI 兼容 API 模型名

# OCR / 检测
orientation = "auto"
manga_ocr_model = "kha-white/manga-ocr-base"
ocr_backend = "manga_ocr"                 # manga_ocr / paddleocr / paddleocr_vl_manga / qwen3_vl_4b / qwen3_vl_8b（默认 manga_ocr）
# V2.0.4.3：VL/PaddleOCR 后端 bbox 扩边比例（仅影响识别裁剪，不影响 bbox/mask 贴回）
# V2.0.4.4：范围从 [0.0, 0.5] 扩大到 [0.0, 1.0]，支持更激进的扩边
vl_expand_ratio = 0.1                     # 0=不扩边，0.1=每边扩 10% [0.0, 1.0]，默认 0.1
# V2.0.4.4：Qwen3-VL OCR 后端使用的 Ollama 模型名（仅 qwen3_vl_4b 后端生效）
qwen_vl_model = "feadxus/Huihui-Qwen3-VL-4B-Instruct-abliterated:Q6_K"
# V2.3.0：VL OCR 后端双模式配置（Ollama + 通用 API）
vl_backend = "ollama"                     # ollama / api，默认 ollama
vl_ollama_url = "http://localhost:11434"  # VL 独立 Ollama 地址，与全局 ollama_url 解耦
vl_api_key = ""                           # VL API 模式 API Key
vl_api_base_url = ""                      # VL API 模式基础地址（如 https://dashscope.aliyuncs.com/compatible-mode/v1）
vl_api_model = ""                         # VL API 模式模型名（如 qwen-vl-max / gpt-4o）

# 嵌字
inpainter = "solid_fill"                # solid_fill / dominant_fill / grid_fill / lama_mpe / lama_large / big_lama_manga / lama_manga / lama_manga_dynamic / sd_inpainting
inpainter_device = "auto"               # auto / cuda / cpu
# V1.18.5：inpainter_expand_ratio 已移除，推理扩边改由 V1.18.2 档位算法自动决定
# V1.18.1：SolidFill/DominantFill 共享的避角采样参数
solid_fill_corner_trim_ratio = 0.2      # bbox 长宽方向中心采样区比例（0~0.5），避开四角黑线
solid_fill_ring_ratio = 0.05            # 采样环带向外扩展系数 (w+h)*ratio
# V1.18.2：大图分块修复参数（仅 LaMa 系列后端生效）
large_image_threshold = 1048576         # 原图总像素超过此值切换分块修复（0=禁用，强制整图）
bbox_side_threshold = 683               # bbox 档 1/2 分界（长宽均 ≤ 此值 → 档 1）
bbox_merge_threshold = 720              # 长+宽 ≤ 此值的 bbox 触发合并判定
bbox_sum_threshold = 1400               # bbox 档 2/3 分界 + 合并后上限
topaz_exe_path = ""                     # Topaz Gigapixel AI 路径（档 3 超分必需，留空跳过）
# V1.18.6：填充扩边比例 + grid_fill 后端配置
fill_expand_ratio = 0.05                # 仅影响贴回（0=不扩边，0.05=扩 5%），消除 bbox 边缘残留文字点
grid_fill_period = 0                    # GridFill 网格周期（0=自动检测自相关，>0=手动指定像素）
grid_fill_interval_ratio = 1.0          # GridFill 带宽倍数（带宽 = 周期 × 此倍数）
# V2.3.5：SD inpainting 后端参数（仅 sd_inpainting 后端生效，其他后端在工厂吞掉）
sd_num_steps = 6                        # LCM 推理步数（4-8，推荐 6，再多反而变糊）
sd_guidance_scale = 1.5                 # CFG 引导强度（1.0-2.0，推荐 1.5，超过 2.0 必崩）
sd_prompt = "anime background, clean, no text, seamless texture"  # 修复提示词（英文效果最佳）
sd_denoise = 0.6                        # V2.3.7：SD 重绘强度（0.1-2.0，默认 0.6）+ mask 环带颜色预填充，消除 CG 彩漫渐变灰块
# V2.3.9：SD 修复色块检测与重修复（检测修复区域是否出现纯色/慢渐变色块，有则 9 组参数重修复）
sd_color_block_detect = true               # 启用色块检测重修复（默认 true）
# sd_color_block_guidances = [1.1, 1.5, 1.9]   # CFG 引导强度序列（默认）
# sd_color_block_denoises = [0.6, 0.8, 1.0]    # 重绘幅度序列（默认）
sd_color_block_grad_threshold = 10.0       # 色块平滑度阈值（灰度 Laplacian 梯度，1.0-50.0）
sd_color_block_area_ratio = 0.7            # 平滑像素占比阈值（0.1-1.0）
sd_color_block_min_side = 32               # 最小检测区域边长 px（8-128）
# V2.3.6：文字类型双后端路由（提取阶段自动判定 dialogue/sfx，嵌字阶段分组路由）
dialogue_inpainter = "dominant_fill"    # 气泡内文字修复后端（背景纯色，fill 类高效）
sfx_inpainter = ""                      # 游离文字修复后端（空 = 沿用 inpainter_name）
text_type_override = "auto"             # 强制覆盖：auto / dialogue / sfx（跳过判定）
keep_clean_image = false                # 保留无字版到 clean/ 子目录
embed_stroke_width = 0                  # 描边宽度（0=不描边）
embed_stroke_color = "255,255,255"      # 描边颜色 "R,G,B"
# V1.19.0：OCR mask 引导
ocr_use_mask = true                     # 启用 mask 引导 OCR（默认 true）
ocr_mask_dilate = 5                     # mask 膨胀像素（0-50，默认 5）
# V2.2.3：bbox 重叠合并（检测后处理）
bbox_contain_threshold = 0.5            # 大框覆盖小框面积占比 ≥ 此值时取并集合并为大框 [0.5, 1.0]，默认 0.5
# V1.19.0：翻译思考模式
translation_think_mode = false          # 启用思考模式（默认 false）
translation_timeout = 2                 # 翻译超时分钟（2/8/20，默认 2）
# V1.19.2：摘要预算可调参数（带上下限线性公式）
# summary_budget = clamp(floor(context_size × ratio), min, max)
summary_budget_ratio = 0.05             # 占 context_size 比例 [0.01, 0.20]，默认 0.05
summary_budget_min = 200                # 下限 tokens [100, 2000]，默认 200（约 100 字中文）
summary_budget_max = 800                # 上限 tokens [200, 4000]，默认 800（约 400 字中文）
# V1.19.2：分块策略（by_image / by_block，默认按图切分）
chunk_strategy = "by_image"
# V1.19.2：自适应 token 计数（仅 ollama 后端生效）
enable_adaptive_token_counting = false   # 开启后翻译结束自动学习系数（默认 false）

# 图像输出
output_format = "keep"                  # keep / png / jpeg / webp
jpeg_quality = 100
webp_quality = 100                    # 与 embed._save_with_pillow 的 WebP quality=100 对齐
png_lossy_quality = "90-99"
optimizer = "lossless"                  # off / lossless / lossy / auto
optimizer_tools_dir = ""                # 留空跳过优化

# 导出命名
export_prefix = ""
export_suffix = " [klj机翻]"

# Web
web_host = "127.0.0.1"
web_port = 8000
web_root = ""
web_roots = []
task_max_workers = 1                  # V2.1.4：阶段串行+项目并发，默认 1（串行），可调 1-3
batch_poll_interval = 0.5
max_web_roots = 20
http_timeout = 5.0

# 路径
models_dir = ""                         # 空表示用包安装目录 .models/
hf_home = ""                            # 空表示用 models_dir/hf
font_path = ""                          # 空表示用内置/系统字体
```

### 通过 CLI 管理

```bash
manga-translator config show
manga-translator config set ollama_model qwen2.5:14b
manga-translator config set keep_clean_image true --target user
```

### 翻译后端配置

支持两类翻译后端实现：

| 后端 | 配置项 | 说明 |
|---|---|---|
| `ollama`（默认） | `ollama_url` + `ollama_model` | 本地 Ollama `/api/chat`，chat template 失败时自动回退 `/api/generate` |
| `deepseek` / `qwen` / `gpt` / `kimi` | `api_key` + `api_base_url`（留空用默认）+ `api_model` | 统一的 OpenAI 兼容 API 实现，仅 base_url 默认值不同 |

共享特性：
- 翻译 prompt 含 `/no_think` 关闭 qwen3 thinking 模式，避免空输出
- `num_predict=floor(context_size × 0.5)`（NUM_PREDICT_RATIO=0.5，默认 context_size=4096 时为 2048）确保多块翻译输出充足
- JSON 解析 5 级容错（直接解析 → 中文引号归一化 → 提取 JSON 数组 → 正则逐项 → 单块容错）
- 指数退避重试（MAX_RETRIES=3，INITIAL_BACKOFF=2s）

## Web API 参考

### 项目生命周期（`/api/projects`）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/projects` | 列出所有项目（支持 `?q=` 检索、`?status=` 过滤） |
| GET | `/{leaf}/events` | **SSE** 任务状态实时推送 |
| GET | `/{leaf}/progress` | 一次性查询任务进度 |
| POST | `/{leaf}/start` | 启动 extract→translate 流水线 |
| POST | `/{leaf}/abort` | 中止运行中任务 |
| POST | `/{leaf}/extract` | 仅执行提取阶段 |
| POST | `/{leaf}/translate` | 仅执行翻译阶段 |
| POST | `/{leaf}/embed` | 仅执行嵌字阶段 |
| POST | `/{leaf}/resume` | 从当前阶段恢复下一阶段 |
| PATCH | `/{leaf}/stage-switches` | 更新阶段开关 |
| POST | `/{leaf}/open-folder` | 在文件管理器中打开项目目录 |
| GET | `/{leaf}/logs` | 获取项目运行日志 |
| GET | `/{leaf}` | 获取项目详情 |
| DELETE | `/{leaf}` | 删除项目元数据（保留原图与嵌字图） |

### 批量任务（`/api/projects/batch`）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/batch/start` | 批量启动多个叶子文件夹（V2.1.4 起阶段串行+项目并发） |
| GET | `/batch/{id}/events` | **SSE** 批量任务状态推送（V2.1.4 起终态判断使用 `finished` 字段） |
| GET | `/batch/{id}/progress` | 查询批量任务进度 |
| POST | `/batch/{id}/cancel` | 取消批量任务 |
| GET | `/batch/status` | V2.1.4：返回最近一次批量执行的阶段级聚合状态 |
| DELETE | `/batch/status` | V2.1.4：清空持久化批量状态 |

### 重做操作（`/api/projects`）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/{leaf}/reextract` | 重提取单张或全部图片 |
| POST | `/{leaf}/reocr` | 对指定图片所有块重新 OCR |
| POST | `/{leaf}/retranslate` | 对指定图片有 text 的块重新翻译 |

### 无字版项目（`/api/projects`）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/{leaf}/reference-candidates` | 列出可作为无字版项目源的其他叶子 |
| PUT | `/{leaf}/reference-project` | 设置/清除无字版项目关联 |

### 文字块（`/api/projects`）

| 方法 | 路径 | 说明 |
|---|---|---|
| PATCH | `/{leaf}/blocks/{id}` | 更新单个块（text/translation/status/bbox） |
| PATCH | `/{leaf}/blocks` | 批量更新块 |
| POST | `/{leaf}/blocks/{id}/reocr` | 单块重新 OCR |
| POST | `/{leaf}/blocks/{id}/retranslate` | 单块重新翻译 |
| POST | `/{leaf}/blocks/{id}/reembed` | 单块重新嵌字 |
| POST | `/{leaf}/blocks` | 创建新文字块 |
| DELETE | `/{leaf}/blocks/{id}` | 删除文字块 |

### 配置（`/api`）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET / PATCH | `/api/config` | 读取 / 增量更新应用配置 |
| POST | `/api/config/test-ollama` | 测试 Ollama 连通性 |
| GET | `/api/config/ollama-models` | 获取 Ollama 可用模型列表 |
| GET / POST | `/api/config/translation-backend` | 读取 / 保存翻译后端配置 |
| POST | `/api/config/translation-backend/test` | 测试翻译后端连通性 |
| POST | `/api/config/test-font` | 测试字体可加载性 |
| GET | `/api/config/cuda-check` | 检测 CUDA 支持状态 |
| GET / PUT | `/api/config/export` | 读取 / 更新导出命名配置 |
| GET / POST | `/api/root` | 查询 / 切换当前根目录 |
| GET / POST | `/api/roots` | 列出 / 新增根目录 |
| DELETE | `/api/roots/{path}` | 移除根目录（`?clear_cache=true` 清缓存） |
| POST | `/api/roots/{path}/activate` | 激活根目录 |

### 文件系统（`/api/fs`）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/fs/list?path=` | 列出指定目录子项 |
| GET | `/api/fs/roots` | 列出系统可用根（Windows 盘符 / POSIX `/`） |

### 图片（`/api/projects`）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/{leaf}/images/{img}/preview?show_bbox=` | 图片预览（可选叠加 bbox 框） |
| GET | `/{leaf}/images/{img}/embedded` | 返回嵌字后图片（原图同目录 `_cn` 后缀） |

### HTML 页面

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/` | 项目列表页 |
| GET | `/settings` | 流水线参数设置页 |
| GET | `/projects/{leaf}` | 项目详情页 |

## 项目结构

```
manga_translator/
├── cli/                            # CLI 入口（Typer 命令）
│   └── main.py                     # extract/translate/embed/run/web/config/version
├── core/                           # 核心业务：OCR、翻译、图像优化、文字渲染
│   ├── detector.py                 # comic-text-detector 封装
│   ├── ocr.py                      # manga-ocr 封装
│   ├── translator.py               # Ollama 翻译 + 工厂 + JSON 解析容错
│   ├── api_translator.py           # OpenAI 兼容 API 翻译后端
│   ├── chunker.py                  # 翻译分块 + 前文摘要策略
│   ├── budget.py                   # token 预算
│   ├── text_renderer.py            # CJK 文字渲染（竖排/横排自适应 + 描边）
│   ├── image_optimizer.py          # 图像输出优化器
├── infrastructure/             # 外部适配器 + vendored 代码
│   ├── vendored/
│   │   └── comic_text_detector/  # 内嵌的 comic-text-detector（自定义 TextDetector）
│   └── inpainter/               # 修复后端
│       ├── base.py                 # InpainterBackend 协议（fill / fill_many）
│       ├── solid_fill.py           # 背景色检测填充（避开四角 + mean）
│       ├── dominant_fill.py        # 背景众色填充（32³ 量化众数）
│       ├── grid_fill.py            # V1.18.6 网格背景填充（自相关周期检测 + 四方向逐层拷贝）
│       ├── _grid_detector.py       # V1.18.6 自相关网格周期检测（FFT 弃用，方波谐波干扰）
│       ├── _color_base.py          # SolidFill/DominantFill 共享避角采样基类
│       ├── _lama_base.py           # LaMa 共享基类（继承 LargeImageMixin）
│       ├── lama_mpe.py             # LaMa fp32 ONNX
│       ├── lama_large.py           # LaMa large ONNX
│       ├── big_lama_manga.py       # 漫画特化 LaMa TorchScript（继承 LargeImageMixin）
│       ├── manga.py                # manga_inpaintor（保留兼容）
│       ├── _large_image.py         # V1.18.2 大图分块：bbox 合并 + 3 档分级 + 整数缩放
│       ├── _large_image_mixin.py   # V1.18.2 大图分块 Mixin：fill_many/_fill_tiled 调度
│       ├── _topaz_upscale.py       # V1.18.2 Topaz Gigapixel AI 超分封装
│       ├── _onnx_utils.py          # ONNX 共享工具 + CUDA DLL 自动发现
│       └── factory.py              # 后端工厂（函数注册表 + 懒导入 + solid_fill 回退）
├── models/                         # 数据模型
│   ├── project.py                  # Project / ImageRecord / TranslationMeta
│   ├── text_block.py               # TextBlock + STAGE_* / STATUS_* 常量
│   ├── stage.py                    # StageSwitch dataclass
│   └── tree.py                     # TreeNode
├── pipeline/                       # 流水线编排
│   ├── extract.py                  # 阶段1：提取
│   ├── translate.py                # 阶段2：翻译
│   ├── embed.py                    # 阶段3：嵌字（整图修复 + 批量渲染）
│   ├── runner.py                   # 全流程 + 叶子文件夹发现
│   └── utils.py                    # ProgressTracker / discover_leaf_folders
├── storage/                        # 持久化
│   ├── paths.py                    # V2.1.6 路径函数 + V2.1.7 load_project_summary / ProjectSummaryData
│   ├── project_store.py            # project.json 读写 + build_project_tree（V2.1.6 images 存于 SQLite，V2.1.7 索引同步）
│   ├── blocks_store.py             # V2.1.6 blocks+images SQLite 存储层
│   ├── project_index_store.py      # V2.1.7 跨项目元信息索引 SQLite 存储层
│   ├── mask_store.py               # V1.19.0 Mask PNG + SQLite 存储
│   └── token_stats_store.py        # V2.1.5 token_stats SQLite 存储层
├── web/                            # Web 工作台
│   ├── app.py                      # FastAPI 工厂 + 异常 handler + middleware
│   ├── deps.py                     # 依赖注入（root / task_manager / validate_leaf）
│   ├── schemas.py                  # Pydantic 模型（PipelineConfig / ProgressResponse 等）
│   ├── task_manager.py             # 单项目后台任务 + 发布订阅（SSE）
│   ├── batch_task_manager.py       # 批量任务编排 + 事件订阅
│   ├── tasks.py                    # 字体/描边参数解析 + 检测器/OCR 单例
│   ├── routes/                     # 路由子模块
│   │   ├── pages.py                # HTML 页面
│   │   ├── projects_lifecycle.py   # 单项目 start/abort/progress/events/resume 等
│   │   ├── projects_batch.py       # 批量 start/progress/events/cancel
│   │   ├── projects_rework.py      # reextract/reocr/retranslate
│   │   ├── projects_reference.py   # 无字版项目关联
│   │   ├── blocks.py               # 块 CRUD + 单块 reocr/retranslate/reembed
│   │   ├── config.py               # 配置管理 + 测试 + CUDA 检测
│   │   ├── fs.py                   # 文件系统浏览
│   │   └── images.py               # bbox 预览 + embedded 图片
│   ├── templates/                  # Jinja2 模板
│   └── static/                     # CSS + ESM 模块化 JS
│       ├── css/                    # base / components / layout / modals 4 文件
│       ├── modules/                # utils / polling / project-tree / review-layout / settings / modals / error-modal
│       └── app.js                  # 入口
├── fonts/                          # 字体说明文档（字体文件已迁移至 .models/fonts/）
├── config.py                       # AppConfig dataclass + TOML 加载/保存 + HF 镜像
├── exceptions.py                   # 异常层次（MangaTranslatorError 基类）
├── __main__.py                     # python -m manga_translator 入口
└── __init__.py
```

**分层依赖方向**：web → pipeline → core → models；storage 独立读写 project.json，不反向依赖 web。infrastructure 当前为预留占位层。

## 测试

### 推荐分层执行（减少临时文件与等待时间）

```bash
# 1. 快速冒烟（约 300 个测试，秒级）— 仅核心模块
pytest -q --tb=line tests/core tests/pipeline tests/storage tests/test_config.py

# 2. 完整覆盖（约 700 个测试，含 web / 集成测试）
pytest -q --tb=line

# 3. 覆盖率报告（按需运行，不用于日常快速验证）
pytest -v --cov=manga_translator --cov-report=term
```

### 测试策略
- **日常修改**：仅运行与本次改动相关的单元测试（如 `pytest -q --tb=line tests/相关模块`）
- **核心流程/发布前**：运行全量测试验证端到端业务流程
- **覆盖率目标**：核心模块长期保持 ≥80% 覆盖率，作为 CI/发布前门槛
- **临时文件管理**：`pyproject.toml` 配置 `tmp_path_retention_policy = "none"`，测试会话后立即清理；应用代码用 `tempfile.TemporaryDirectory` 等上下文管理器确保自动清理
- **单元测试**：mock 外部依赖（manga-ocr、comic-text-detector、Ollama HTTP）
- **集成测试**：完整流水线（mock ML 依赖，真实文件 IO）
- **前端 E2E 测试**：pytest-playwright 驱动真实 Chromium 验证 vanilla JS 行为

### 前端 E2E 测试（pytest-playwright）

项目前端为 FastAPI + Jinja2 + vanilla JavaScript 架构（无 node_modules / 无 JS 测试框架），采用 `pytest-playwright` 复用 pytest 作为统一测试入口。

**首次使用前需安装浏览器内核**（仅一次）：
```bash
python -m playwright install chromium
```

未安装 playwright 时整模块跳过（`pytest.importorskip`），不影响纯 Python 测试套件。

### 代码检查

```bash
ruff check manga_translator tests
black manga_translator tests
mypy manga_translator
```

## 技术选型

| 领域 | 选型 | 理由 |
|---|---|---|
| OCR | [manga-ocr](https://github.com/kha-white/manga-ocr) | 日文漫画专用，准确率高 |
| 文字检测 | [comic-text-detector](https://github.com/dtankdung/comic-text-detector) | 专为漫画设计，输出 bbox（自定义 TextDetector，内嵌于 core） |
| 翻译（本地） | [Ollama](https://ollama.ai/) REST API | 本地部署，用户可控 |
| 翻译（云端） | OpenAI 兼容 API | 统一协议支持 DeepSeek / Qwen / GPT / Kimi |
| 修复 | LaMa ONNX / LaMa TorchScript / 背景色填充 | 多后端可选，零依赖起步 |
| 图像处理 | Pillow + NumPy | 文字渲染、修复、优化 |
| CLI | Typer + Rich | 类型注解 + 美化输出 |
| Web | FastAPI + Jinja2 + vanilla JS | SSE 实时推送、无前端构建链 |
| 字体 | Noto Sans CJK SC | 开源、字形完整 |

## 关键约束

- **OCR 模型**：必须使用自定义 TextDetector 实现（来自 dmMaze/comic-text-detector），不可用 ultralytics.YOLO
- **模型权重**：存储在 `.models/` 目录（工作区内），可通过 `models_dir` 配置
- **Hugging Face 下载**：使用 `hf-mirror.com` 镜像端点避免国内连接超时
- **safetensors 强制**：manga-ocr 同时存在 `model.safetensors` 与 `pytorch_model.bin` 时，后者重命名为 `.disabled` 强制用 safetensors（规避 CVE-2025-32434）
- **PyTorch 版本同步**：torch / torchvision / torchaudio 版本必须一致（如 2.6.0+cu124）
- **Ollama num_predict**：按 `context_size × 50%` 动态计算输出 token 上限（NUM_PREDICT_RATIO=0.5，默认 context_size=4096 时 num_predict=2048），确保多块翻译输出充足
- **翻译 prompt**：JSON 输出必须使用 ASCII 双引号，禁止中文引号；qwen3 系列需含 `/no_think` 关闭 thinking 模式
- **图像导出质量**：JPEG quality=100 + subsampling=0（4:4:4）+ progressive + optimize + ICC；PNG 无损 optimize；WebP quality=95 + method=6
- **导出目录名**：prefix 与 suffix 首尾空格必须 strip，防止 Windows FileNotFoundError
- **任务状态清理**：删除项目记录时同步清理 task_manager 内存任务表，确保 UI 按钮状态一致
- **工作流重启**：完成后重启（stage=embedded/failed/cancelled）时，`force_rerun` 由 `project.stage`（持久化）决定，不由 `task_status`（易失）决定
- **整图修复**：嵌字时合并所有 bbox 为单个 mask 单次推理，禁止逐块修复
- **大图分块修复**（V1.18.2）：原图总像素 > `large_image_threshold` 时切换 bbox 分块修复；档 3 整数比例缩放 + Topaz 超分保证像素零误差；clamp 截断时反方向调整保持 k 倍数对齐，绝不丢像素
- **避角采样**：SolidFill/DominantFill 采样时跳过 bbox 四角（避开气泡黑线），仅从中心区域外围环带取样；corner_trim_ratio=0.5 时退化为不裁剪
- **网格周期检测**（V1.18.6）：grid_fill 后端使用自相关法（非 FFT）检测网格周期；方波信号 FFT 频谱谐波丰富，短样本基频易被谐波盖过；归一化自相关在基频周期处峰值接近 1.0，半周期处约 0.5-0.7，阈值取 0.5 + 局部峰值策略可覆盖更细网格场景
- **填充扩边比例**（V1.18.6）：`fill_expand_ratio` 仅控制贴回范围，不影响采样和推理；与已移除的「修复扩边比例」语义不同；所有修复后端均支持
- **日志幂等**：`setup_logging()` 重复调用时先移除同路径 FileHandler 再添加，避免文件句柄泄漏

## 许可证

MIT
