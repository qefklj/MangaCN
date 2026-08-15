"""V1.19.2：chunk 摘要持久化存储。

将翻译流程中每个 chunk 的摘要持久化到独立 JSON 文件，供整图重翻（B6）与
重写摘要按钮（B7）恢复上下文。

文件位置：{project_dir}/.manga_translator/chunk_summaries.json
文件结构：
    {
        "version": 1,
        "model": "qwen3.5:9b",
        "records": [
            {
                "chunk_index": 0,
                "chunk_label": "1a",
                "image_paths": ["page_001.jpg"],
                "block_ids": ["blk_000_000", "blk_000_001"],
                "summary": "摘要内容...",
                "generated_at": "2026-07-27T14:30:00"
            }
        ]
    }

写入采用原子替换（先写 .tmp 再 os.replace），避免崩溃时损坏已有状态。
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

# 文件名常量（相对 .manga_translator/ 目录）
_CHUNK_SUMMARIES_FILENAME = "chunk_summaries.json"


@dataclass
class ChunkSummaryRecord:
    """单个 chunk 的摘要记录。

    Attributes:
        chunk_index: chunk 在翻译流程中的全局序号（从 0 开始，与 Chunk.index 一致）。
        chunk_label: 显示用标签（如 "1a" / "2b"，B3 引入）；by_block 模式为 str(index)。
        image_paths: 这个 chunk 包含的所有图片路径（去重，用于 get_summary_before_image 查询）。
        block_ids: 这个 chunk 包含的所有 block id（用于 B7 重写摘要时定位 chunk）。
        summary: 这个 chunk 翻译完后生成的摘要（供下一个 chunk 使用）；最后一个 chunk 为空字符串。
        generated_at: 摘要生成的 ISO 格式时间戳。
    """

    chunk_index: int
    chunk_label: str
    image_paths: list[str] = field(default_factory=list)
    block_ids: list[str] = field(default_factory=list)
    summary: str = ""
    generated_at: str = ""


class ChunkSummaryStore:
    """chunk 摘要持久化存储。

    文件位置：{project_dir}/.manga_translator/chunk_summaries.json

    线程安全：translate 是单线程顺序执行，无并发风险。
    """

    def __init__(self, project_dir: Path | str):
        """初始化存储。

        Args:
            project_dir: 项目根目录（叶子文件夹路径），摘要文件存储在其 .manga_translator/ 下。
        """
        self._path = Path(project_dir) / ".manga_translator" / _CHUNK_SUMMARIES_FILENAME

    def load(self) -> list[ChunkSummaryRecord]:
        """加载所有 chunk 摘要记录。

        Returns:
            ``ChunkSummaryRecord`` 列表（按 chunk_index 排序）；文件不存在或损坏时返回空列表。
        """
        if not self._path.exists():
            return []
        try:
            with self._path.open("r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            logger.warning("读取 chunk_summaries.json 失败，返回空列表: %s", e)
            return []

        records_data = data.get("records", [])
        records: list[ChunkSummaryRecord] = []
        for item in records_data:
            try:
                records.append(ChunkSummaryRecord(
                    chunk_index=item["chunk_index"],
                    chunk_label=item.get("chunk_label", ""),
                    image_paths=item.get("image_paths", []),
                    block_ids=item.get("block_ids", []),
                    summary=item.get("summary", ""),
                    generated_at=item.get("generated_at", ""),
                ))
            except (KeyError, TypeError) as e:
                logger.warning("跳过损坏的 chunk 摘要记录: %s", e)
                continue

        # 按 chunk_index 排序，保证 get_summary_before_image 的顺序正确
        records.sort(key=lambda r: r.chunk_index)
        return records

    def save(self, records: list[ChunkSummaryRecord], model: str = "") -> None:
        """全量保存 chunk 摘要记录（原子写入）。

        Args:
            records: 要保存的记录列表（全量覆盖）。
            model: 生成摘要时使用的模型名称（写入文件头部，供 B6 判断 model 是否匹配）。
        """
        self._path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "version": 1,
            "model": model,
            "records": [asdict(r) for r in records],
        }
        # 原子写：先写临时文件再 os.replace，与 project_store.save_project 一致
        # 用 NamedTemporaryFile 确保临时文件在 .manga_translator/ 同目录（同文件系统保证 rename 原子）
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=self._path.parent,
            prefix=".chunk_summaries_",
            suffix=".tmp",
            delete=False,
        ) as tmp:
            json.dump(data, tmp, ensure_ascii=False, indent=2)
            tmp_path = Path(tmp.name)

        try:
            os.replace(tmp_path, self._path)
        except OSError as e:
            # os.replace 失败时清理临时文件
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def get_summary_before_image(self, image_path: str) -> str:
        """找到含目标图的 chunk，返回前一个 chunk 的 summary。

        用于整图重翻（B6）时恢复上下文。

        Args:
            image_path: 目标图片路径（与 TextBlock.image_path 一致）。

        Returns:
            前一个 chunk 的 summary；首图（在第一个 chunk）或无匹配时返回空字符串。
        """
        records = self.load()
        for i, record in enumerate(records):
            if image_path in record.image_paths:
                if i == 0:
                    # 目标图在第一个 chunk，无前文摘要
                    return ""
                return records[i - 1].summary
        # 无匹配
        return ""

    def get_summary_by_chunk_index(self, idx: int) -> str:
        """按 chunk_index 查询 summary。

        Args:
            idx: chunk 全局序号。

        Returns:
            对应 chunk 的 summary；不存在时返回空字符串。
        """
        records = self.load()
        for record in records:
            if record.chunk_index == idx:
                return record.summary
        return ""

    def update_summary(self, chunk_index: int, summary: str) -> None:
        """单 chunk 更新 summary 字段（其他字段不变）。

        供 B6/B7 重翻或重写摘要后更新单条记录。

        Args:
            chunk_index: 要更新的 chunk 全局序号。
            summary: 新的摘要内容。
        """
        records = self.load()
        found = False
        for record in records:
            if record.chunk_index == chunk_index:
                record.summary = summary
                found = True
                break
        if not found:
            # 不追加新记录：B7 路由层负责构造完整记录并调用 save
            logger.warning(
                "update_summary 未找到 chunk_index=%d 的记录，忽略更新",
                chunk_index,
            )
            return
        # 保留原 model 字段（load 不返回 model，需重新读取）
        model = self._read_model()
        self.save(records, model=model)

    def clear(self) -> None:
        """删除摘要文件。

        翻译流程被用户中止（PipelineCancelled）时调用，避免残留半成品摘要。
        文件不存在时不报错。
        """
        if self._path.exists():
            try:
                self._path.unlink()
            except OSError as e:
                logger.warning("删除 chunk_summaries.json 失败: %s", e)

    def _read_model(self) -> str:
        """读取文件头部的 model 字段（update_summary 保留原 model 用）。"""
        if not self._path.exists():
            return ""
        try:
            with self._path.open("r", encoding="utf-8") as f:
                data = json.load(f)
            return data.get("model", "")
        except (OSError, json.JSONDecodeError):
            return ""