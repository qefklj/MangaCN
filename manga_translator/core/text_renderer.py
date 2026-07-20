"""文字渲染：将译文按 bbox 与方向嵌入图像。

横排：从左到右、从上到下，自动换行，居中。
竖排：从右到左分列，每列从上到下，居中。

字号通过二分查找自适应：在不溢出 bbox 的前提下取最大字号。
字号下限 8px，低于此则强制 8px 并允许溢出（记录 warning）。
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Sequence

from PIL import Image, ImageDraw, ImageFont

from ..exceptions import FontLoadError
from ..models.text_block import ORIENTATION_HORIZONTAL, ORIENTATION_VERTICAL

logger = logging.getLogger(__name__)

# 字号下限：低于此值强制使用，允许溢出
MIN_FONT_SIZE = 8
# 字号上限：避免不必要的大字号
MAX_FONT_SIZE = 200
# bbox 留白比例
PADDING_RATIO = 0.05
# 行间距倍数（相对字号）
LINE_SPACING_RATIO = 1.15
# 字间距倍数（竖排每字垂直间距）
CHAR_SPACING_RATIO = 1.0
# 二分查找初始字号：min(W, H) 的 80%
INITIAL_FONT_RATIO = 0.8


class TextRenderer:
    """CJK 文字渲染器。

    字体在构造时加载一次，进程内复用。
    """

    def __init__(self, font_path: str | Path):
        self._font_path = Path(font_path)
        if not self._font_path.exists():
            raise FontLoadError(f"字体文件不存在: {self._font_path}")
        self._font_cache: dict[int, ImageFont.FreeTypeFont] = {}

    def _get_font(self, size: int) -> ImageFont.FreeTypeFont:
        """按字号获取字体（带缓存）。"""
        if size not in self._font_cache:
            try:
                self._font_cache[size] = ImageFont.truetype(str(self._font_path), size)
            except OSError as e:
                raise FontLoadError(f"加载字体失败 {self._font_path}: {e}") from e
        return self._font_cache[size]

    def render(
        self,
        image: Image.Image,
        bbox: tuple[int, int, int, int],
        text: str,
        orientation: str,
    ) -> Image.Image:
        """在 image 的 bbox 区域渲染 text，返回新图像。"""
        if not text:
            return image.copy()

        img = image.convert("RGB").copy()
        draw = ImageDraw.Draw(img)

        x1, y1, x2, y2 = bbox
        width = x2 - x1
        height = y2 - y1
        if width <= 0 or height <= 0:
            logger.warning("无效 bbox %s，跳过渲染", bbox)
            return img

        pad_w = int(width * PADDING_RATIO)
        pad_h = int(height * PADDING_RATIO)
        avail_w = max(1, width - 2 * pad_w)
        avail_h = max(1, height - 2 * pad_h)

        if orientation == ORIENTATION_VERTICAL:
            font_size, layout = self._fit_vertical(text, avail_w, avail_h)
        else:
            font_size, layout = self._fit_horizontal(text, avail_w, avail_h)

        if font_size < MIN_FONT_SIZE:
            logger.warning(
                "bbox %s 过小，文字 '%s' 被强制使用最小字号 %d（可能溢出）",
                bbox, text[:20], MIN_FONT_SIZE,
            )
            font_size = MIN_FONT_SIZE
            # 用最小字号重新计算布局（允许溢出）
            if orientation == ORIENTATION_VERTICAL:
                _, layout = self._fit_vertical(text, avail_w, avail_h, force_size=MIN_FONT_SIZE)
            else:
                _, layout = self._fit_horizontal(text, avail_w, avail_h, force_size=MIN_FONT_SIZE)

        font = self._get_font(font_size)
        # 绘制（layout 为相对坐标，需平移到 bbox 内并居中）
        if orientation == ORIENTATION_VERTICAL:
            self._draw_vertical(draw, layout, font, x1, y1, pad_w, pad_h, avail_w, avail_h, font_size)
        else:
            self._draw_horizontal(draw, layout, font, x1, y1, pad_w, pad_h, avail_w, avail_h, font_size)

        return img

    # ---- 横排 ----

    def _fit_horizontal(
        self,
        text: str,
        avail_w: int,
        avail_h: int,
        force_size: int | None = None,
    ) -> tuple[int, list[str]]:
        """二分查找横排最大字号，返回 (字号, 行列表)。"""
        if force_size is not None:
            lines = self._wrap_horizontal(text, force_size, avail_w)
            return force_size, lines

        # 二分查找
        lo, hi = MIN_FONT_SIZE, max(MIN_FONT_SIZE + 1, min(int(min(avail_w, avail_h) * INITIAL_FONT_RATIO), MAX_FONT_SIZE))
        best_size = MIN_FONT_SIZE
        best_lines: list[str] = [text]

        while lo <= hi:
            mid = (lo + hi) // 2
            lines = self._wrap_horizontal(text, mid, avail_w)
            line_height = int(mid * LINE_SPACING_RATIO)
            total_h = line_height * len(lines)
            if total_h <= avail_h and lines:
                best_size = mid
                best_lines = lines
                lo = mid + 1
            else:
                hi = mid - 1

        return best_size, best_lines

    def _wrap_horizontal(self, text: str, font_size: int, avail_w: int) -> list[str]:
        """贪心换行：按字符宽度断行，CJK 可在任意字符间断行。"""
        font = self._get_font(font_size)
        lines: list[str] = []
        current = ""

        for ch in text:
            candidate = current + ch
            w = self._text_width(font, candidate)
            if w > avail_w and current:
                lines.append(current)
                current = ch
            else:
                current = candidate

        if current:
            lines.append(current)
        return lines

    def _draw_horizontal(
        self,
        draw: ImageDraw.ImageDraw,
        lines: list[str],
        font: ImageFont.FreeTypeFont,
        x1: int, y1: int,
        pad_w: int, pad_h: int,
        avail_w: int, avail_h: int,
        font_size: int,
    ) -> None:
        """绘制横排文字，在 bbox 内居中。"""
        line_height = int(font_size * LINE_SPACING_RATIO)
        total_h = line_height * len(lines)
        # 居中起点
        start_y = y1 + pad_h + (avail_h - total_h) // 2

        for i, line in enumerate(lines):
            line_w = self._text_width(font, line)
            start_x = x1 + pad_w + (avail_w - line_w) // 2
            y = start_y + i * line_height
            draw.text((start_x, y), line, font=font, fill=(0, 0, 0))

    # ---- 竖排 ----

    def _fit_vertical(
        self,
        text: str,
        avail_w: int,
        avail_h: int,
        force_size: int | None = None,
    ) -> tuple[int, list[list[str]]]:
        """二分查找竖排最大字号，返回 (字号, 列列表)。

        每列为一个字符串列表（按字符），从右到左排列。
        """
        if force_size is not None:
            columns = self._wrap_vertical(text, force_size, avail_w, avail_h)
            return force_size, columns

        lo, hi = MIN_FONT_SIZE, max(MIN_FONT_SIZE + 1, min(int(min(avail_w, avail_h) * INITIAL_FONT_RATIO), MAX_FONT_SIZE))
        best_size = MIN_FONT_SIZE
        best_columns: list[list[str]] = [[ch] for ch in text]

        while lo <= hi:
            mid = (lo + hi) // 2
            columns = self._wrap_vertical(text, mid, avail_w, avail_h)
            col_width = mid
            total_w = col_width * len(columns)
            if total_w <= avail_w and columns:
                best_size = mid
                best_columns = columns
                lo = mid + 1
            else:
                hi = mid - 1

        return best_size, best_columns

    def _wrap_vertical(
        self,
        text: str,
        font_size: int,
        avail_w: int,
        avail_h: int,
    ) -> list[list[str]]:
        """竖排列分配：每列从上到下，列从右到左。

        每列最多容纳 avail_h / (font_size * CHAR_SPACING_RATIO) 个字符。
        """
        char_height = int(font_size * CHAR_SPACING_RATIO)
        if char_height <= 0:
            return [[ch] for ch in text]
        max_chars_per_col = max(1, avail_h // char_height)

        columns: list[list[str]] = []
        current: list[str] = []
        for ch in text:
            if len(current) >= max_chars_per_col:
                columns.append(current)
                current = []
            current.append(ch)
        if current:
            columns.append(current)
        return columns

    def _draw_vertical(
        self,
        draw: ImageDraw.ImageDraw,
        columns: list[list[str]],
        font: ImageFont.FreeTypeFont,
        x1: int, y1: int,
        pad_w: int, pad_h: int,
        avail_w: int, avail_h: int,
        font_size: int,
    ) -> None:
        """绘制竖排文字：列从右到左，每列从上到下，整体居中。"""
        col_width = font_size
        char_height = int(font_size * CHAR_SPACING_RATIO)
        total_w = col_width * len(columns)
        # 列居中起点（最右列的 x 坐标）
        start_x = x1 + pad_w + (avail_w - total_w) // 2 + col_width * (len(columns) - 1)

        for col_idx, col in enumerate(columns):
            col_h = char_height * len(col)
            start_y = y1 + pad_h + (avail_h - col_h) // 2
            x = start_x - col_idx * col_width
            for ch_idx, ch in enumerate(col):
                y = start_y + ch_idx * char_height
                # 单字居中到列宽
                ch_w = self._text_width(font, ch)
                draw.text((x + (col_width - ch_w) // 2, y), ch, font=font, fill=(0, 0, 0))

    # ---- 工具 ----

    @staticmethod
    def _text_width(font: ImageFont.FreeTypeFont, text: str) -> int:
        """测量文本宽度（像素）。"""
        if not text:
            return 0
        bbox = font.getbbox(text)
        return bbox[2] - bbox[0]


def render_text(
    image: Image.Image,
    bbox: tuple[int, int, int, int],
    text: str,
    orientation: str,
    font_path: str | Path,
) -> Image.Image:
    """便利函数：在 image 的 bbox 渲染 text。"""
    renderer = TextRenderer(font_path)
    return renderer.render(image, bbox, text, orientation)
