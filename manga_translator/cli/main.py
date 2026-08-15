"""Typer CLI 入口：extract / translate / embed / run / config / web 命令。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.logging import RichHandler
from rich.table import Table

from .. import __version__
from ..config import (
    INPAINTER_OPTIONS,
    INPAINTER_SOLID_FILL,
    OPTIMIZER_OPTIONS,
    OUTPUT_FORMAT_KEEP,
    OUTPUT_FORMAT_OPTIONS,
    AppConfig,
    ensure_hf_home,
    load_config,
    resolve_font_path,
    save_config,
)
from ..core.image_optimizer import build_optimizer
from ..exceptions import MangaTranslatorError
from ..models.options import PipelineOptions
from ..models.text_block import ORIENTATION_AUTO
from ..pipeline.embed import embed as embed_stage
from ..pipeline.extract import extract as extract_stage
from ..pipeline.runner import run_batch, run_full_pipeline
from ..pipeline.translate import translate as translate_stage
from ..pipeline.utils import ProgressTracker, discover_leaf_folders
from ..storage.project_store import load_project

app = typer.Typer(
    name="manga-translator",
    help="日文漫画汉化工具：OCR 提取 + Ollama 翻译 + 嵌字回填",
    no_args_is_help=True,
)
config_app = typer.Typer(name="config", help="配置管理")
app.add_typer(config_app, name="config")

console = Console()


def _setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(message)s",
        datefmt="[%X]",
        handlers=[RichHandler(console=console, rich_tracebacks=True, show_path=False)],
    )


def _make_progress() -> ProgressTracker:
    """构造打印进度的追踪器。"""

    def printer(current: int, total: int, message: str) -> None:
        if total > 0:
            pct = current / total * 100
            console.print(f"  [{current}/{total}] {pct:.0f}% - {message}")

    return ProgressTracker(callback=printer)


def _orientation_callback(value: str) -> Optional[str]:
    if value == ORIENTATION_AUTO:
        return None
    return value


def _validate_phase2_options(output_format: str, optimizer: str) -> None:
    """校验 Phase 2 新增选项，失败时直接退出。

    集中校验避免 embed 与 run 命令重复实现同样的判断逻辑。
    """
    if output_format not in OUTPUT_FORMAT_OPTIONS:
        console.print(
            f"[red]无效输出格式: {output_format}。可选: {OUTPUT_FORMAT_OPTIONS}[/red]"
        )
        raise typer.Exit(1)
    if optimizer not in OPTIMIZER_OPTIONS:
        console.print(
            f"[red]无效优化策略: {optimizer}。可选: {OPTIMIZER_OPTIONS}[/red]"
        )
        raise typer.Exit(1)


def _for_each_target(
    path: Path,
    recursive: bool,
    stage_fn,
    *,
    needs_project: bool = False,
    skip_msg: str = "",
    error_msg: str = "",
    **kwargs,
) -> None:
    """对单个目录或递归发现的叶子文件夹逐个执行阶段函数。

    收敛 extract/translate/embed 三个命令中重复的
    discover_leaf_folders → load_project 判空 → 调阶段函数的模式。

    Args:
        path: 目标文件夹路径。
        recursive: 是否递归处理所有叶子文件夹。
        stage_fn: 阶段函数。needs_project=True 时接收 (project, **kwargs)，
                  否则接收 (path, **kwargs)。
        needs_project: 是否需要先 load_project 再传给 stage_fn。
        skip_msg: 递归模式下 project 为 None 时的跳过信息。
        error_msg: 非递归模式下 project 为 None 时的错误信息。
    """
    if recursive:
        leaves = discover_leaf_folders(path)
        console.print(f"发现 {len(leaves)} 个叶子文件夹")
        for leaf in leaves:
            console.print(f"\n[bold]处理 {leaf}[/bold]")
            if needs_project:
                project = load_project(leaf)
                if project is None:
                    console.print(f"[yellow]跳过 {leaf}（{skip_msg}）[/yellow]")
                    continue
                stage_fn(project, **kwargs)
            else:
                stage_fn(leaf, **kwargs)
    else:
        if needs_project:
            project = load_project(path)
            if project is None:
                console.print(f"[red]错误：{path}（{error_msg}）[/red]")
                raise typer.Exit(1)
            stage_fn(project, **kwargs)
        else:
            stage_fn(path, **kwargs)


@app.callback()
def main_callback(
    ctx: typer.Context,
    verbose: bool = typer.Option(False, "--verbose", "-v", help="详细日志输出"),
) -> None:
    """漫画汉化工具。"""
    _setup_logging(verbose=verbose)
    if ctx.invoked_subcommand != "config":
        ensure_hf_home(load_config())


# ---- extract ----


@app.command()
def extract(
    folder: Path = typer.Argument(..., help="叶子文件夹路径"),
    orientation: str = typer.Option(
        ORIENTATION_AUTO,
        "--orientation",
        "-o",
        help="排版方向：auto/vertical/horizontal",
    ),
    recursive: bool = typer.Option(
        False, "--recursive", "-r", help="递归处理所有叶子文件夹"
    ),
    ocr_backend: Optional[str] = typer.Option(
        None,
        "--ocr-backend",
        help="OCR 后端：manga_ocr/paddleocr/paddleocr_vl_manga/qwen3_vl_4b/qwen3_vl_8b（默认从配置读取）",
    ),
    bbox_contain_threshold: Optional[float] = typer.Option(
        None,
        "--bbox-contain-threshold",
        help="bbox 重叠抑制包含阈值（0.5-1.0，默认从配置读取，0.8=包含80%即删除小框）",
    ),
    bbox_min_side_ratio: Optional[float] = typer.Option(
        None,
        "--bbox-min-side-ratio",
        help="微小 bbox 过滤比例（0-0.1，0=禁用，默认从配置读取，0.005=图片短边的 0.5%）",
    ),
) -> None:
    """阶段1：提取文字（检测 + OCR）。"""
    orientation_override = _orientation_callback(orientation)
    progress = _make_progress()
    # V1.19.4：OCR 后端，CLI 参数优先，否则从配置读取
    cfg = load_config()
    backend = ocr_backend or cfg.ocr_backend
    # V2.0.4.3：bbox 重叠抑制阈值，CLI 参数优先，否则从配置读取
    threshold = (
        bbox_contain_threshold
        if bbox_contain_threshold is not None
        else cfg.bbox_contain_threshold
    )
    # V2.4.7：微小 bbox 过滤比例，CLI 参数优先，否则从配置读取
    min_side_ratio = (
        bbox_min_side_ratio
        if bbox_min_side_ratio is not None
        else cfg.bbox_min_side_ratio
    )

    _for_each_target(
        folder,
        recursive,
        extract_stage,
        orientation_override=orientation_override,
        progress=progress,
        ocr_backend=backend,
        bbox_contain_threshold=threshold,
        bbox_min_side_ratio=min_side_ratio,
    )

    console.print("[green]提取完成[/green]")


# ---- translate ----


@app.command()
def translate(
    folder: Path = typer.Argument(..., help="叶子文件夹路径"),
    ollama_url: Optional[str] = typer.Option(
        None, "--ollama-url", help="Ollama 服务地址"
    ),
    model: Optional[str] = typer.Option(None, "--model", "-m", help="LLM 模型名称"),
    context_size: Optional[int] = typer.Option(
        None, "--context-size", "-c", help="上下文窗口大小(tokens)"
    ),
    recursive: bool = typer.Option(
        False, "--recursive", "-r", help="递归处理所有叶子文件夹"
    ),
) -> None:
    """阶段2：翻译（调用 Ollama）。"""
    cfg = load_config()
    ollama_url = ollama_url or cfg.ollama_url
    model = model or cfg.ollama_model
    context_size = context_size or cfg.context_size

    progress = _make_progress()

    _for_each_target(
        folder,
        recursive,
        translate_stage,
        needs_project=True,
        skip_msg="未提取",
        error_msg="未提取，请先运行 extract",
        ollama_url=ollama_url,
        model=model,
        context_size=context_size,
        progress=progress,
    )

    console.print("[green]翻译完成[/green]")


# ---- embed ----


@app.command()
def embed(
    folder: Path = typer.Argument(..., help="叶子文件夹路径"),
    inpainter: str = typer.Option(
        INPAINTER_SOLID_FILL, "--inpainter", help=f"修复后端: {INPAINTER_OPTIONS}"
    ),
    font: Optional[str] = typer.Option(None, "--font", help="字体文件路径"),
    device: str = typer.Option(
        "auto", "--device", help="修复后端推理设备: auto/cuda/cpu"
    ),
    output_format: str = typer.Option(
        OUTPUT_FORMAT_KEEP,
        "--output-format",
        help=f"输出图片格式: {OUTPUT_FORMAT_OPTIONS}",
    ),
    optimizer: str = typer.Option(
        "auto", "--optimizer", help=f"图像优化策略: {OPTIMIZER_OPTIONS}"
    ),
    optimizer_tools_dir: Optional[str] = typer.Option(
        None, "--optimizer-tools-dir", help="外部优化工具目录"
    ),
    webp_quality: Optional[int] = typer.Option(
        None, "--webp-quality", help="WebP 输出质量 1-100"
    ),
    recursive: bool = typer.Option(
        False, "--recursive", "-r", help="递归处理所有叶子文件夹"
    ),
) -> None:
    """阶段3：嵌字（修复 + 渲染）。"""
    if inpainter not in INPAINTER_OPTIONS:
        console.print(
            f"[red]无效修复后端: {inpainter}。可选: {INPAINTER_OPTIONS}[/red]"
        )
        raise typer.Exit(1)
    # Phase 2：移除回退 white 的旧逻辑，未实现的后端由工厂层显式报错
    _validate_phase2_options(output_format, optimizer)

    cfg = load_config()
    if font:
        font_path = Path(font)
    else:
        try:
            font_path = resolve_font_path(cfg)
        except MangaTranslatorError as e:
            console.print(f"[red]字体错误: {e}[/red]")
            raise typer.Exit(1) from e

    optimizer_instance = build_optimizer(
        cfg,
        {
            "optimizer": optimizer,
            "optimizer_tools_dir": optimizer_tools_dir,
            "webp_quality": webp_quality,
        },
    )

    progress = _make_progress()

    _for_each_target(
        folder,
        recursive,
        embed_stage,
        needs_project=True,
        skip_msg="未翻译",
        error_msg="未翻译，请先运行 translate",
        font_path=font_path,
        inpainter_name=inpainter,
        progress=progress,
        inpainter_device=device,
        optimizer=optimizer_instance,
        output_format=output_format,
    )

    console.print("[green]嵌字完成[/green]")


# ---- run ----


@app.command()
def run(
    folder: Path = typer.Argument(..., help="叶子文件夹或根目录"),
    orientation: str = typer.Option(
        ORIENTATION_AUTO, "--orientation", "-o", help="排版方向"
    ),
    ollama_url: Optional[str] = typer.Option(
        None, "--ollama-url", help="Ollama 服务地址"
    ),
    model: Optional[str] = typer.Option(None, "--model", "-m", help="LLM 模型名称"),
    context_size: Optional[int] = typer.Option(
        None, "--context-size", "-c", help="上下文窗口大小(tokens)"
    ),
    inpainter: str = typer.Option(
        INPAINTER_SOLID_FILL, "--inpainter", help=f"修复后端: {INPAINTER_OPTIONS}"
    ),
    font: Optional[str] = typer.Option(None, "--font", help="字体文件路径"),
    device: str = typer.Option(
        "auto", "--device", help="修复后端推理设备: auto/cuda/cpu"
    ),
    output_format: str = typer.Option(
        OUTPUT_FORMAT_KEEP,
        "--output-format",
        help=f"输出图片格式: {OUTPUT_FORMAT_OPTIONS}",
    ),
    optimizer: str = typer.Option(
        "auto", "--optimizer", help=f"图像优化策略: {OPTIMIZER_OPTIONS}"
    ),
    optimizer_tools_dir: Optional[str] = typer.Option(
        None, "--optimizer-tools-dir", help="外部优化工具目录"
    ),
    webp_quality: Optional[int] = typer.Option(
        None, "--webp-quality", help="WebP 输出质量 1-100"
    ),
    recursive: bool = typer.Option(
        False, "--recursive", "-r", help="递归处理所有叶子文件夹"
    ),
    no_resume: bool = typer.Option(
        False, "--no-resume", help="不读取已有 project.json，从头开始"
    ),
    review_checkpoint: bool = typer.Option(
        False,
        "--review-checkpoint",
        help="翻译完成后暂停在校对检查点（stage=awaiting_review），等待 Web 端校对",
    ),
) -> None:
    """全流程：提取 → 翻译 → 嵌字。"""
    cfg = load_config()
    ollama_url = ollama_url or cfg.ollama_url
    model = model or cfg.ollama_model
    context_size = context_size or cfg.context_size
    orientation_override = _orientation_callback(orientation)

    if inpainter not in INPAINTER_OPTIONS:
        console.print(
            f"[red]无效修复后端: {inpainter}。可选: {INPAINTER_OPTIONS}[/red]"
        )
        raise typer.Exit(1)
    # Phase 2：移除回退 white 的旧逻辑，未实现的后端由工厂层显式报错
    _validate_phase2_options(output_format, optimizer)

    if font:
        font_path = Path(font)
    else:
        try:
            font_path = resolve_font_path(cfg)
        except MangaTranslatorError as e:
            console.print(f"[red]字体错误: {e}[/red]")
            raise typer.Exit(1) from e

    optimizer_instance = build_optimizer(
        cfg,
        {
            "optimizer": optimizer,
            "optimizer_tools_dir": optimizer_tools_dir,
            "webp_quality": webp_quality,
        },
    )

    progress = _make_progress()

    try:
        if recursive:
            projects = run_batch(
                folder,
                ollama_url=ollama_url,
                model=model,
                context_size=context_size,
                font_path=font_path,
                inpainter_name=inpainter,
                orientation_override=orientation_override,
                progress=progress,
                resume=not no_resume,
                inpainter_device=device,
                optimizer=optimizer_instance,
                output_format=output_format,
            )
            console.print(f"\n[green]批处理完成：{len(projects)} 个项目[/green]")
        else:
            cli_opts = PipelineOptions(
                ollama_url=ollama_url,
                model=model,
                context_size=context_size,
                font_path=font_path,
                inpainter_name=inpainter,
                orientation_override=orientation_override,
                output_format=output_format,
                resume=not no_resume,
                inpainter_device=device,
            )
            # 注入图像优化器（仅嵌入阶段需要）
            if optimizer_instance is not None:
                cli_opts.embed.optimizer = optimizer_instance
            # review_checkpoint → pause_after
            if review_checkpoint:
                from ..models.stage import STAGE_KEY_TRANSLATE
                cli_opts.pause_after = {STAGE_KEY_TRANSLATE: True}
            run_full_pipeline(folder, cli_opts, progress=progress)
            console.print(f"\n[green]全流程完成：{folder}[/green]")
    except MangaTranslatorError as e:
        console.print(f"[red]错误: {e}[/red]")
        raise typer.Exit(1) from e


# ---- web ----


@app.command()
def web(
    root: Optional[Path] = typer.Option(
        None,
        "--root",
        help="项目根目录（可选，未提供时在浏览器内选择）",
    ),
    host: Optional[str] = typer.Option(
        None, "--host", help="监听地址（默认从配置读取）"
    ),
    port: Optional[int] = typer.Option(
        None, "--port", help="监听端口（默认从配置读取）"
    ),
    reload: bool = typer.Option(False, "--reload", help="开发模式热重载"),
) -> None:
    """启动 Web 工作台。

    支持两种启动模式：
    - 指定 --root：直接进入项目列表页
    - 不指定 --root：独立运行模式，浏览器内通过 /api/fs 选择目录，
      选择后通过 POST /api/root 持久化到 AppConfig.web_root
    """
    # 懒导入：fastapi/uvicorn 属于可选 web extras，
    # 未安装时不能因顶层 import 报错而影响整个 CLI 模块的加载
    try:
        import uvicorn
        from ..web.app import create_app
    except ImportError as e:
        console.print(f"[red]启动 Web 失败：缺少依赖 {e}[/red]")
        console.print('[yellow]请先安装 web extras: pip install -e ".[web]"[/yellow]')
        raise typer.Exit(1)

    # root 未显式传入时尝试从用户配置 web_root 恢复；仍为空保持 None
    cfg = load_config()
    if root is None:
        web_root = cfg.web_root
        if web_root:
            root = Path(web_root)

    # S2-5：host/port 默认从配置读取（127.0.0.1:8000），--host/--port 显式传入时覆盖
    if host is None:
        host = cfg.web_host
    if port is None:
        port = cfg.web_port

    if root is None:
        console.print("[yellow]未指定 --root，请在浏览器内选择漫画目录[/yellow]")
    else:
        console.print(f"项目根目录: {root}")

    web_app = create_app(root)
    console.print(f"[green]启动 Web 工作台: http://{host}:{port}[/green]")
    # V2.1.7.1：timeout_graceful_shutdown=5 确保收到 SIGTERM 后
    # 最多等待 5 秒就强制关闭，避免工作线程阻塞主进程退出
    uvicorn.run(
        web_app, host=host, port=port, reload=reload, timeout_graceful_shutdown=5
    )


# ---- config ----


@config_app.command("show")
def config_show() -> None:
    """显示当前配置。"""
    cfg = load_config()
    table = Table(title="当前配置")
    table.add_column("键", style="cyan")
    table.add_column("值", style="green")
    for k, v in cfg.to_dict().items():
        table.add_row(k, str(v))
    console.print(table)


@config_app.command("set")
def config_set(
    key: str = typer.Argument(..., help="配置键名"),
    value: str = typer.Argument(..., help="配置值"),
    target: str = typer.Option(
        "workspace", "--target", help="保存位置: user/workspace"
    ),
) -> None:
    """设置配置项。"""
    cfg = load_config()
    if not hasattr(cfg, key):
        console.print(f"[red]未知配置项: {key}[/red]")
        console.print(f"可用项: {list(AppConfig.__dataclass_fields__.keys())}")
        raise typer.Exit(1)

    # 类型转换
    field_type = type(getattr(cfg, key))
    if field_type is bool:
        converted = value.lower() in ("true", "1", "yes")
    elif field_type is int:
        converted = int(value)
    else:
        converted = value

    setattr(cfg, key, converted)
    path = save_config(cfg, target=target)
    console.print(f"[green]已保存 {key}={converted} 到 {path}[/green]")


@app.command()
def version() -> None:
    """显示版本号。"""
    console.print(f"manga-translator v{__version__}")


if __name__ == "__main__":
    app()
