"""V2.1.9：AI 校正阶段。

对翻译后的文字块执行后处理：
1. 去除空行（连续换行符替换为单个换行符）
2. 标记含日文、英文、数字的块，写入 review_flag 供人工核查

本阶段应在 translate 之后、embed 之前执行。
"""
from __future__ import annotations

import logging
import re

from ..models.project import Project
from ..models.text_block import (
    STAGE_CORRECTED,
    STATUS_TRANSLATED,
    TextBlock,
)
from ..storage.project_store import save_project

logger = logging.getLogger(__name__)

# 日文字符范围：平假名 \u3040-\u309f、片假名 \u30a0-\u30ff
_JAPANESE_RE = re.compile(r"[\u3040-\u309f\u30a0-\u30ff]")
# 英文字母
_ENGLISH_RE = re.compile(r"[a-zA-Z]")
# 数字
_DIGIT_RE = re.compile(r"[0-9]")


def _correct_block(block: TextBlock) -> str | None:
    """对单个块执行校正，返回 review_flag（无可疑返回 None）。"""
    if not block.translation:
        return None

    # 1. 去除空行：连续 2+ 换行符替换为单个换行符
    block.translation = re.sub(r"\n{2,}", "\n", block.translation)

    # 2. 检测可疑内容
    flags: list[str] = []
    if _JAPANESE_RE.search(block.translation):
        flags.append("含日文")
    if _ENGLISH_RE.search(block.translation):
        flags.append("含英文")
    if _DIGIT_RE.search(block.translation):
        flags.append("含数字")

    return ",".join(flags) if flags else None


def correct(project: Project, force: bool = False) -> Project:
    """对项目执行 AI 校正阶段。

    默认遍历所有 STATUS_TRANSLATED 的块，执行校正并写入 review_flag；
    跳过已嵌入的块（STATUS_EMBEDDED）和已失败的块（STATUS_FAILED）。

    force=True 时（V2.4.4：force_rerun 重新开始场景）遍历所有已有译文的块，
    包括 STATUS_EMBEDDED / approved / reviewed 等已完成块——已完成嵌字的项目
    重新开始只勾「自动校正」时，块状态已是 embedded，仍应重新执行校正标记。

    仅当实际处理了块（corrected_count > 0）时才把 stage 更新为 STAGE_CORRECTED；
    无可校正块时保留原 stage，避免前端误显示「校正继续」并错误触发嵌字。

    Args:
        project: 已翻译的项目
        force: True 时校正所有已有译文的块（含已嵌字块）

    Returns:
        更新后的 Project
    """
    corrected_count = 0
    flagged_count = 0
    flagged_block_ids: list[str] = []

    for img in project.images:
        for block in img.blocks:
            if not force and block.status != STATUS_TRANSLATED:
                continue
            if force and not block.translation:
                continue

            flag = _correct_block(block)
            block.review_flag = flag
            corrected_count += 1
            if flag:
                flagged_count += 1
                flagged_block_ids.append(block.id)

    logger.info(
        "自动校正完成：校正 %d 块，标记 %d 块（含可疑内容）",
        corrected_count, flagged_count,
    )

    # 写入阶段统计
    project.stage_stats["correct"] = {
        "corrected_count": corrected_count,
        "flagged_block_ids": flagged_block_ids,
    }

    if corrected_count == 0:
        # V2.4.4：无可校正块时保留原 stage（不进入校正暂停点），
        # 避免 task_manager 因 stage=corrected 误标 paused，前端显示「校正继续」
        save_project(project)
        return project

    project.stage = STAGE_CORRECTED
    save_project(project)
    return project
