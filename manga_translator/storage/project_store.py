"""项目状态的 JSON 持久化 + SQLite images/blocks 存储。

V2.1.6：project.json 仅保留元信息（<1KB），images + blocks 存储在 project.db。
每个叶子文件夹下：
    some_manga/
    ├── page_001.jpg
    ├── .manga_translator/
    │   ├── project.json      # 元信息（仅 <1KB，不含 images/blocks）
    │   ├── project.db        # images + blocks SQLite 数据库
    │   └── run.log

写入顺序保证一致性：先写 SQLite（事务内），成功后再写 JSON。
"""
from __future__ import annotations

import json
import logging
import tempfile
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from ..exceptions import ProjectCorruptedError, ProjectIOError
from ..models.project import Project
from .paths import (
    ensure_project_dirs,
    project_dir,
    project_json_path,
)

if TYPE_CHECKING:
    # 仅用于类型检查，运行时不导入，避免 storage → web → storage 循环依赖
    from ..web.tasks import TaskManager

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    """当前时间 ISO 字符串（秒精度）。"""
    return datetime.now().isoformat(timespec="seconds")


def save_project(
    project: Project,
    leaf_folder: str | Path | None = None,
    root_path: str | Path | None = None,  # V2.1.7 新增
) -> Path:
    """保存项目（V2.1.6：先写 SQLite images/blocks，再写 JSON 元信息）。

    V2.1.7 新增 root_path 参数：传入时同步刷新跨项目索引（UPSERT）。
    不传入时跳过索引同步（向后兼容，索引由冷启动修复）。

    写入顺序（保证一致性）：
    1. 更新 updated_at 时间戳
    2. 写 SQLite project.db（事务内全量替换 images + blocks）— 失败则抛异常，不写 JSON
    3. 写 project.json（元信息 + image_count/block_count 缓存字段，images 为空数组）
    4. V2.1.7：同步刷新跨项目索引（root_path 非 None 时）
    """
    if leaf_folder is None:
        leaf_folder = project.root_path
    leaf_folder = Path(leaf_folder)
    ensure_project_dirs(leaf_folder)

    project.updated_at = _now_iso()

    # 1. 先写 SQLite（事务内全量替换 images + blocks）
    from .blocks_store import _db_exists, _replace_all_images_and_blocks, get_connection

    image_count = len(project.images)
    block_count = sum(len(img.blocks) for img in project.images)

    if image_count > 0 or _db_exists(leaf_folder):
        conn = get_connection(leaf_folder)
        try:
            _replace_all_images_and_blocks(conn, project.images)
        finally:
            conn.close()

    # 2. 再写 project.json（仅元信息，images 替换为空数组）
    data = project.to_dict()  # to_dict 输出实际 images 数据
    data["images"] = []  # JSON 文件中 images 始终为空（数据在 SQLite）
    data["image_count"] = image_count
    data["block_count"] = block_count
    target = project_json_path(leaf_folder)
    try:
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
        atomic_replace(tmp_path, target)
    except OSError as e:
        # 清理临时文件
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise ProjectIOError(f"写入项目文件失败 {target}: {e}") from e

    # V2.1.7：同步刷新跨项目索引（root_path 非 None 时）
    if root_path is not None:
        import sqlite3

        from .project_index_store import upsert_project_index

        leaf = Path(leaf_folder) if leaf_folder else Path(project.root_path)
        root_abs = Path(root_path)
        try:
            rel = str(leaf.relative_to(root_abs)).replace("\\", "/")
        except ValueError:
            # leaf 不在 root_path 下，跳过索引同步
            logger.warning("leaf %s 不在 root %s 下，跳过索引同步", leaf, root_abs)
        else:
            try:
                upsert_project_index(
                    root_path=str(root_abs).replace("\\", "/"),
                    leaf_path=rel,
                    leaf_name=leaf.name,
                    stage=project.stage,
                    image_count=image_count,
                    block_count=block_count,
                    has_errors=bool(project.errors),
                    updated_at=project.updated_at,
                )
            except sqlite3.Error as e:
                # 索引更新失败不阻塞 save_project（索引可由冷启动修复）
                logger.warning("跨项目索引更新失败，将在下次启动时修复: %s", e)

    logger.debug("项目已保存到 %s", target)
    return target


from ._fileutil import atomic_replace  # S3：抽取到 _fileutil.py 共享单一实现


def _needs_migration(data: dict, db_file: Path) -> bool:
    """检测是否需要从旧 JSON 迁移 images 到 SQLite。

    需要迁移：project.json 中 images 非空（旧格式）。
    不需要迁移：images 为空（新格式或新项目），或 SQLite 已有数据。
    """
    if not data.get("images"):
        return False  # images 为空，无需迁移
    if db_file.exists():
        return False  # SQLite 已存在，可能已迁移
    return True


def load_project(leaf_folder: str | Path) -> Project | None:
    """加载项目（V2.1.6：JSON 元信息 + SQLite images/blocks）。

    1. 读 project.json 元信息
    2. 如需迁移（旧格式 images 非空）：get_connection 触发迁移 → 从 SQLite 加载
    3. 如 SQLite 已存在（新格式）：从 SQLite 加载 images + blocks
    4. 否则（新项目）：images 保持空列表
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

    # V2.1.6：从 SQLite 加载 images + blocks
    from .blocks_store import _db_path, get_connection, load_all_images_with_blocks

    db_file = _db_path(leaf_folder)

    if _needs_migration(data, db_file):
        # 旧格式：project.json 中有 images 数据，get_connection 内部 _ensure_migration 会迁移
        conn = get_connection(leaf_folder)
        try:
            data["images"] = load_all_images_with_blocks(conn)
        finally:
            conn.close()
    elif db_file.exists():
        # 新格式：images 在 SQLite 中
        conn = get_connection(leaf_folder)
        try:
            data["images"] = load_all_images_with_blocks(conn)
        finally:
            conn.close()
    # else: 新项目，无 images 数据，data["images"] 保持空列表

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


# ---- V1.1：导出目录命名 ----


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