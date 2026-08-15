"""V1.19.2：翻译流程中断与崩溃检测（B8）。

通过 marker 文件 + snapshot 文件实现中断检测与状态回滚：
    - 翻译开始时创建 marker（含时间戳）+ snapshot（含 pending 块原始状态）
    - 翻译成功完成时删除 marker + snapshot
    - 进程崩溃时 marker 残留（finally 不执行）
    - Web 详情页加载时检测 marker 残留 → 回滚 block 状态 + 清除摘要

文件位置：
    - {project_dir}/.manga_translator/translate_in_progress（marker）
    - {project_dir}/.manga_translator/translate_snapshot.json（snapshot）
"""
from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from ..models.project import Project
from ..models.text_block import TextBlock
from .chunk_summary_store import ChunkSummaryStore

logger = logging.getLogger(__name__)

# 文件名常量（相对 .manga_translator/ 目录）
_MARKER_FILENAME = "translate_in_progress"
_SNAPSHOT_FILENAME = "translate_snapshot.json"


@dataclass
class TextBlockSnapshot:
    """TextBlock 的快照（仅保存翻译过程中可能被修改的字段）。

    翻译过程只修改 status / translation / error / chunk_id，
    其他字段（bbox / text / orientation 等）不会被修改，无需保存。
    """

    id: str
    status: str
    translation: str | None
    error: str | None
    chunk_id: int | None

    @classmethod
    def from_block(cls, block: TextBlock) -> TextBlockSnapshot:
        """从 TextBlock 构造快照。"""
        return cls(
            id=block.id,
            status=block.status,
            translation=block.translation,
            error=block.error,
            chunk_id=block.chunk_id,
        )


@dataclass
class TranslateSnapshot:
    """翻译流程开始时的快照。"""

    pending_blocks: list[TextBlockSnapshot]
    created_at: str


class TranslateStateStore:
    """翻译流程中断与崩溃检测。

    线程安全：translate 是单线程顺序执行，无并发风险。
    """

    def __init__(self, project_dir: Path | str):
        """初始化状态存储。

        Args:
            project_dir: 项目根目录（叶子文件夹路径），
                marker/snapshot 文件存储在其 .manga_translator/ 下。
        """
        self._project_dir = Path(project_dir)
        self._manga_dir = self._project_dir / ".manga_translator"
        self._marker_path = self._manga_dir / _MARKER_FILENAME
        self._snapshot_path = self._manga_dir / _SNAPSHOT_FILENAME

    def mark_start(self, pending_blocks: list[TextBlock]) -> None:
        """翻译开始时创建 marker + snapshot。

        在 pending 块收集和重置后、实际翻译前调用。
        snapshot 保存 pending 块的当前状态（已重置后的状态），
        供中断回滚时恢复。

        Args:
            pending_blocks: 待翻译的 TextBlock 列表（已重置状态）。
        """
        self._manga_dir.mkdir(parents=True, exist_ok=True)

        # marker 文件包含创建时间戳（供日志调试，is_interrupted 不依赖时间）
        marker_data = {"created_at": datetime.now().isoformat()}
        with self._marker_path.open("w", encoding="utf-8") as f:
            json.dump(marker_data, f, ensure_ascii=False)

        # snapshot 保存 pending 块的原始状态
        snapshot = TranslateSnapshot(
            pending_blocks=[
                TextBlockSnapshot.from_block(b) for b in pending_blocks
            ],
            created_at=datetime.now().isoformat(),
        )
        with self._snapshot_path.open("w", encoding="utf-8") as f:
            json.dump(asdict(snapshot), f, ensure_ascii=False, indent=2)

    def mark_done(self) -> None:
        """翻译成功完成时删除 marker + snapshot。

        内部调用 clear()，语义上表示"翻译成功完成"。
        """
        self.clear()

    def is_interrupted(self) -> bool:
        """检测是否有中断的翻译流程。

        只检查 marker 文件是否存在；损坏的 marker 也视为中断。
        调用方负责排除正在运行的场景（通过 task_status 判断）。

        Returns:
            True 表示 marker 存在（翻译中断或崩溃）；False 表示无 marker。
        """
        if not self._marker_path.exists():
            return False
        # 损坏的 marker 也视为中断（会在 rollback 中处理）
        return True

    def rollback(self, project: Project) -> None:
        """回滚 block 状态到翻译前，并清除摘要。

        回滚步骤：
        1. 读取 snapshot，按 block.id 回滚 pending 块的 status/translation/error/chunk_id
        2. 清除 chunk_summaries.json（保持与 block 状态一致）
        3. 清除 marker + snapshot

        snapshot 不存在或损坏时，跳过步骤 1，仍执行步骤 2-3。

        Args:
            project: 当前加载的 Project，回滚操作直接修改其 block 字段。
        """
        # 1. 回滚 block 状态
        if self._snapshot_path.exists():
            try:
                with self._snapshot_path.open("r", encoding="utf-8") as f:
                    data = json.load(f)
                pending_blocks = data.get("pending_blocks", [])
                block_map = {b.id: b for b in project.all_blocks()}
                for snap_block in pending_blocks:
                    block_id = snap_block.get("id")
                    if block_id in block_map:
                        block = block_map[block_id]
                        block.status = snap_block.get("status", block.status)
                        block.translation = snap_block.get("translation")
                        block.error = snap_block.get("error")
                        block.chunk_id = snap_block.get("chunk_id")
            except (json.JSONDecodeError, KeyError, TypeError, OSError) as e:
                # snapshot 损坏时记 warning，仍清除 marker + 摘要
                logger.warning("读取 translate_snapshot.json 失败，跳过状态回滚: %s", e)

        # 2. 清除 chunk summaries（用户决策：回滚状态 + 清除摘要）
        chunk_store = ChunkSummaryStore(self._project_dir)
        chunk_store.clear()

        # 3. 清除 marker + snapshot
        self.clear()

    def clear(self) -> None:
        """删除 marker + snapshot 文件。

        文件不存在时不报错（幂等操作）。
        """
        for path in (self._marker_path, self._snapshot_path):
            if path.exists():
                try:
                    path.unlink()
                except OSError as e:
                    logger.warning("删除 %s 失败: %s", path.name, e)