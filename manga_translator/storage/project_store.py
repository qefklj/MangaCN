"""项目状态的 JSON 持久化。

每个叶子文件夹下生成 `.manga_translator/project.json`：
    some_manga/
    ├── page_001.jpg
    ├── page_001_cn.jpg
    ├── .manga_translator/
    │   ├── project.json
    │   └── run.log

写入采用原子替换（先写临时文件再 rename），避免崩溃时损坏已有状态。
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from ..exceptions import ProjectCorruptedError, ProjectIOError
from ..models.project import Project
from ..models.text_block import SUPPORTED_IMAGE_EXTS
# S1-1：TreeNode 已迁移到 models/tree.py，消除 storage→web 反向依赖。
# storage 层直接 import models 层的数据模型构造项目树。
from ..models.tree import TreeNode

if TYPE_CHECKING:
    # 仅用于类型检查，运行时不导入，避免 storage → web → storage 循环依赖
    from ..web.tasks import TaskManager

logger = logging.getLogger(__name__)

# 项目元数据目录名（叶子文件夹下）
PROJECT_DIRNAME = ".manga_translator"
PROJECT_FILENAME = "project.json"
LOG_FILENAME = "run.log"


def project_dir(leaf_folder: str | Path) -> Path:
    """叶子文件夹下的 .manga_translator/ 目录。"""
    return Path(leaf_folder) / PROJECT_DIRNAME


def project_json_path(leaf_folder: str | Path) -> Path:
    """project.json 完整路径。"""
    return project_dir(leaf_folder) / PROJECT_FILENAME


def log_path(leaf_folder: str | Path) -> Path:
    """run.log 完整路径。"""
    return project_dir(leaf_folder) / LOG_FILENAME


def ensure_project_dirs(leaf_folder: str | Path) -> Path:
    """确保 .manga_translator/ 目录存在，返回该路径。"""
    p = project_dir(leaf_folder)
    p.mkdir(parents=True, exist_ok=True)
    return p


def save_project(project: Project, leaf_folder: str | Path | None = None) -> Path:
    """保存项目状态到 project.json。

    leaf_folder 默认使用 project.root_path。
    返回写入的路径。
    """
    folder = Path(leaf_folder) if leaf_folder else Path(project.root_path)
    ensure_project_dirs(folder)
    target = project_json_path(folder)

    # 更新时间戳
    project.updated_at = datetime.now().isoformat(timespec="seconds")

    data = project.to_dict()
    try:
        # 原子写：临时文件 + rename
        with tempfile.NamedTemporaryFile(
            mode="w",
            dir=str(target.parent),
            prefix=".project.",
            suffix=".tmp",
            delete=False,
            encoding="utf-8",
        ) as tmp:
            json.dump(data, tmp, ensure_ascii=False, indent=2)
            tmp_path = Path(tmp.name)
        _atomic_replace(tmp_path, target)
    except OSError as e:
        # 清理临时文件
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise ProjectIOError(f"写入项目文件失败 {target}: {e}") from e

    logger.debug("项目已保存到 %s", target)
    return target


def _atomic_replace(src: Path, dst: Path, max_attempts: int = 6, backoff: float = 0.05) -> None:
    """在 Windows 上对 os.replace 做重试，避免文件被并发读取时 PermissionError。

    Windows 上若另一进程/线程正在读取 dst（如 /progress 路由 load_project），
    os.replace 会抛 PermissionError [WinError 5]。短退避后重试通常即可成功，
    总等待上限约 max_attempts * backoff 秒（默认 0.3s），不影响正常路径性能。
    """
    last_err: OSError | None = None
    for attempt in range(max_attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError as e:
            last_err = e
            if attempt < max_attempts - 1:
                time.sleep(backoff)
    assert last_err is not None
    raise last_err


def load_project(leaf_folder: str | Path) -> Project | None:
    """加载项目状态。

    文件不存在返回 None；存在但损坏抛 ProjectCorruptedError。
    """
    target = project_json_path(leaf_folder)
    if not target.exists():
        return None

    try:
        with target.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        raise ProjectCorruptedError(
            f"项目文件损坏，无法解析 {target}: {e}。"
            f"请手动检查或备份后删除该文件重跑。"
        ) from e
    except OSError as e:
        raise ProjectIOError(f"读取项目文件失败 {target}: {e}") from e

    try:
        return Project.from_dict(data)
    except (KeyError, TypeError) as e:
        raise ProjectCorruptedError(
            f"项目文件结构不合法 {target}: {e}"
        ) from e


def save_stage_switches(leaf: str | Path, stage_switches: dict) -> None:
    """便利方法：仅更新 project.json 的 stage_switches 字段。

    V1.2 Task 5：用于「用户在前端切换阶段开关时即时持久化」场景。
    采用 load → 替换 stage_switches → save_project 的实现链：
    - 复用 Project.to_dict 完整序列化逻辑，避免手写 JSON 字段替换
      漏掉新增字段或与 save_project 行为不一致
    - save_project 内部已用临时文件 + os.replace 原子写回，
      无需在此重复实现原子写
    - 文件不存在（load_project 返回 None）时抛 ProjectIOError，
      让路由层转换为 404 / 400，与 delete_project 等其他端点错误语义一致

    stage_switches 形参为 dict[str, domain.StageSwitch]，由调用方完成
    web StageSwitch → domain StageSwitch 的转换；本函数不 import web 层 schema，
    保持 storage → domain 的单向依赖。
    """
    proj = load_project(leaf)
    if proj is None:
        # 抛 ProjectIOError 而非 ProjectCorruptedError：文件根本不存在
        # 属于 IO 层错误，与「文件存在但内容损坏」语义不同
        raise ProjectIOError(f"项目不存在，无法更新阶段开关: {leaf}")
    proj.stage_switches = stage_switches
    save_project(proj, leaf)


def delete_project(leaf_folder: str | Path) -> None:
    """删除项目的元数据目录（不影响原图与嵌字图）。"""
    p = project_dir(leaf_folder)
    if p.exists():
        import shutil
        shutil.rmtree(p)


def setup_logging(leaf_folder: str | Path, level: int = logging.INFO) -> logging.Handler:
    """为指定项目配置文件日志 handler，返回该 handler。

    调用方负责在结束时 handler.close()，或使用模块级 logger 即可。

    幂等性：重复调用同一路径会先移除旧 handler 再加新的，
    避免测试或断点续做场景下 handler 累积导致日志被重复写入多次。
    """
    ensure_project_dirs(leaf_folder)
    logger = logging.getLogger("manga_translator")
    log_file = log_path(leaf_folder)

    # 放行 level 及以上日志到 handler：logger 默认 NOTSET 时继承 root 的 WARNING，
    # 会过滤掉 INFO 级别记录导致文件日志为空（Web 模式未调用 basicConfig），
    # 故在 logger 当前有效级别更严格时显式降到 level，仅放宽不收紧
    if logger.getEffectiveLevel() > level:
        logger.setLevel(level)

    # 先移除指向同一日志文件的旧 handler，避免累积
    # 累积会导致一条日志被写入多次，并使测试结束后子线程持有已关闭的 stream
    for h in list(logger.handlers):
        if isinstance(h, logging.FileHandler) and getattr(h, "baseFilename", None) == str(log_file):
            try:
                h.close()
            except OSError:
                # 文件已被外部关闭或不可访问：忽略，仍从 logger 移除
                pass
            logger.removeHandler(h)

    handler = logging.FileHandler(log_file, encoding="utf-8")
    handler.setLevel(level)
    handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    )
    logger.addHandler(handler)
    return handler


# ---- V1.1：目录树构建与导出目录命名 ----


class TaskStatusProvider(Protocol):
    """提供 task_status 查询的协议，解耦 storage 与 web 层。

    storage 层不能 import web 层（分层架构约束），但 build_project_tree
    又需要查询 TaskManager 持有的实时任务状态。此处定义 Protocol，
    让 TaskManager 隐式满足该协议（鸭子类型），storage 层仅依赖协议
    而非具体 TaskManager 类型，避免循环导入。

    get_status 返回的对象需含 .status 字段（与 TaskManager.TaskStatus 对齐）。
    """

    def get_status(self, leaf: Path) -> Any:
        """返回 leaf 对应的 TaskStatus 对象（含 .status 字段）。"""
        ...


def build_project_tree(
    root: str | Path,
    task_manager: TaskStatusProvider | None = None,
) -> TreeNode:
    """递归扫描 root 构建 TreeNode 目录树。

    与 pipeline.utils.discover_leaf_folders 的叶子定义保持一致：
    「无子文件夹且包含至少一张图片」为叶子；空目录被剪枝不进入树，
    避免前端展示大量无意义空节点。

    叶子的 page_count/stage 优先从 project.json 读取（已提取项目），
    未提取时实时扫描图片数；这样前端可基于 has_project 区分
    「待启动」与「断点续做」两种状态，决定渲染按钮与提示文案。

    损坏的 project.json 不会阻塞整棵树加载：捕获 ProjectCorruptedError /
    ProjectIOError 后将 has_project 置为 False 并记录 warning，
    便于运维定位损坏文件而不影响其他项目的展示与操作。

    task_manager 注入让前端能看到实时运行状态而非磁盘上的 stage：
    - 非 None 时调用 get_status(leaf).status 写入 leaf_info.task_status
    - None 时 task_status 保持默认 "idle"，向后兼容旧调用方

    架构说明：本函数严格来说属 application 层职责（编排存储读取 + 任务状态聚合），
    当前放在 storage 层便于与 project_store 的项目读取逻辑协同，避免跨层往返。
    未来若引入独立 application 层，可将其迁移至 application/services.py。
    """
    root_path = Path(root)
    node = _build_tree_node(root_path, root_path, task_manager)
    # root 自身为空目录时仍返回根节点，让前端能渲染「无项目」空状态
    if node is None:
        return TreeNode(name=root_path.name or ".", path=".")
    return node


# 工具自身会产生的子目录名，在叶子判定时忽略
# 嵌字后会生成 output/ 子目录，不应使父目录失去叶子身份
_TOOL_DIRS = frozenset({"output", ".manga_translator"})


def _build_tree_node(
    folder: Path, root: Path, task_manager: TaskStatusProvider | None = None
) -> TreeNode | None:
    """递归构建单个节点。

    返回 None 表示该节点应被剪枝（既非叶子也无有效子节点）。
    返回 TreeNode 时：分支节点 children 非空、leaf_info 为 None；
    叶子节点 leaf_info 非空、children 为空。
    """
    # 跳过工具自身子目录（output/.manga_translator）和以 . 开头的隐藏目录，
    # 与 discover_leaf_folders 保持一致，避免元数据目录混入树
    real_subdirs = [
        p for p in folder.iterdir()
        if p.is_dir() and p.name not in _TOOL_DIRS and not p.name.startswith(".")
    ]
    rel = folder.relative_to(root)
    # 路径用 POSIX 风格正斜杠，根目录用 "."，便于跨平台统一处理
    path_str = "." if str(rel) == "." else str(rel).replace("\\", "/")

    if not real_subdirs:
        # 叶子候选：必须含至少一张图片，否则视为空目录剪枝
        images = [
            p for p in folder.iterdir()
            if p.is_file() and p.suffix.lower() in SUPPORTED_IMAGE_EXTS
        ]
        if not images:
            return None
        return _build_leaf_node(folder, path_str, images, task_manager)

    # 分支节点：递归构建 children，过滤掉空子目录
    children: list[TreeNode] = []
    for sub in real_subdirs:
        child = _build_tree_node(sub, root, task_manager)
        if child is not None:
            children.append(child)
    # 分支节点无任何有效子节点（全部子目录均为空）时剪枝
    if not children:
        return None
    return TreeNode(
        name=folder.name,
        path=path_str,
        children=children,
    )


def _build_leaf_node(
    folder: Path,
    path_str: str,
    images: list[Path],
    task_manager: TaskStatusProvider | None = None,
) -> TreeNode:
    """构造叶子节点：从 project.json 读 stage / images 数，回退到实时扫描。

    task_manager 非 None 时查询实时任务状态写入 leaf_info.task_status，
    让前端区分「磁盘 stage」与「正在运行」。
    """
    has_project = project_json_path(folder).exists()
    stage = ""
    # 默认 page_count：实时扫描的图片数，避免未提取项目强制读 project.json
    page_count = len(images)

    if has_project:
        try:
            proj = load_project(folder)
        except (ProjectCorruptedError, ProjectIOError) as e:
            # 损坏项目不阻塞整棵树展示；前端可显示「项目损坏」并引导修复
            logger.warning("项目文件损坏，跳过读取 %s: %s", folder, e)
            has_project = False
            proj = None
        else:
            if proj is not None and proj.images:
                # 已提取项目：以 project.json 中记录的图片数为准，
                # 因为可能存在「提取时含图、后续原图被删」的情况，
                # 此时 project.json 仍是断点续做的权威来源
                page_count = len(proj.images)
                stage = proj.stage

    # 实时任务状态注入：未注入 task_manager 时回退到默认 "idle"
    task_status = "idle"
    if task_manager is not None:
        try:
            task_status = task_manager.get_status(folder).status
        except (AttributeError, TypeError) as e:
            # task_manager 不符合 Protocol（缺 get_status 或返回值无 .status）
            # 不静默吞异常：记录 warning 让运维定位协议实现错误
            logger.warning(
                "task_manager 查询 %s 状态失败，回退 idle: %s", folder, e
            )

    return TreeNode(
        name=folder.name,
        path=path_str,
        leaf_info=TreeNode.LeafInfo(
            path=path_str,
            page_count=page_count,
            stage=stage,
            has_project=has_project,
            task_status=task_status,
        ),
    )


def export_dir(leaf_path: str | Path, cfg) -> Path:
    """根据配置生成导出目录路径。

    - cfg.use_legacy_output_dir=True 时回退到 inline 模式（返回 leaf_path 自身）
    - 否则按命名规则生成 leaf_path 的同级目录：
      目录名 = export_prefix + leaf_path.name + export_suffix，
      与原图目录平级而非嵌入子目录，避免污染原文件夹、便于整目录分发

    cfg 字段使用 getattr 安全访问：export_prefix/export_suffix/use_legacy_output_dir
    字段可能不存在（旧版配置），getattr 按默认值回退。
    """
    use_legacy = bool(getattr(cfg, "use_legacy_output_dir", False))
    if use_legacy:
        return Path(leaf_path)
    prefix = getattr(cfg, "export_prefix", "") or ""
    suffix = getattr(cfg, "export_suffix", "") or ""
    # V1.16.10：strip dir_name 首尾空格，防御配置层漏处理与 API 直接传参。
    # - 尾部空格：Windows 目录名末尾空格会被 mkdir 自动 strip，但 pathlib
    #   拼接保留原始空格，save_image 写入路径与实际目录不一致 → FileNotFoundError
    # - 开头空格：资源管理器显示目录名时会 strip 开头空格，prefix 开头空格
    #   不可见，用户体验差（看起来前缀没生效）
    # strip 仅去首尾，不影响中间空格（suffix 前导空格作为原名与后缀的分隔，
    # 资源管理器正常显示目录名中间空格）。
    dir_name = f"{prefix}{Path(leaf_path).name}{suffix}".strip()
    return Path(leaf_path).parent / dir_name
