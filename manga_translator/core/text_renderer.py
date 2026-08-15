"""文字渲染：将译文按 bbox 与方向嵌入图像。

横排：从左到右、从上到下，自动换行，居中。
竖排：从右到左分列，每列从上到下，居中。

字号通过二分查找自适应：在不溢出 bbox 的前提下取最大字号。
字号下限 8px，低于此则强制 8px 并允许溢出（记录 warning）。
"""
from __future__ import annotations

import logging
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from ..exceptions import FontLoadError
from ..models.text_block import ORIENTATION_VERTICAL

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

    V1.16 新增描边支持：通过 stroke_width / stroke_color 在构造时配置，
    PIL draw.text() 的 stroke_width 会让文字向外扩展 stroke_width 像素，
    故 _fit_horizontal / _fit_vertical 在自适应字号计算可用宽高时扣除
    2 * stroke_width，避免描边溢出 bbox。
    """

    def __init__(
        self,
        font_path: str | Path,
        stroke_width: int = 0,
        stroke_color: tuple[int, int, int] = (255, 255, 255),
    ):
        self._font_path = Path(font_path)
        if not self._font_path.exists():
            raise FontLoadError(f"字体文件不存在: {self._font_path}")
        self._font_cache: dict[int, ImageFont.FreeTypeFont] = {}
        # 描边参数：stroke_width=0 表示不描边（向后兼容旧调用方）
        # stroke_color 默认白色，搭配黑色文字形成「黑字白边」黑白双层效果
        self._stroke_width = max(0, int(stroke_width))
        self._stroke_color = stroke_color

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
        text_color: tuple[int, int, int] | None = None,
    ) -> Image.Image:
        """在 image 的 bbox 区域渲染 text，返回新图像。

        Args:
            text_color: 文字颜色（RGB）。None 时使用默认黑色。
        """
        if not text:
            return image.copy()

        img = image.convert("RGB").copy()
        draw = ImageDraw.Draw(img)
        fill_color = text_color if text_color is not None else (0, 0, 0)

        x1, y1, x2, y2 = bbox
        width = x2 - x1
        height = y2 - y1
        if width <= 0 or height <= 0:
            logger.warning("无效 bbox %s，跳过渲染", bbox)
            return img

        pad_w = int(width * PADDING_RATIO)
        pad_h = int(height * PADDING_RATIO)
        # V1.16：描边会向外扩展 stroke_width 像素，左右/上下各扩一处，
        # 故可用宽高再减去 2 * stroke_width 避免描边溢出 bbox 边界
        stroke_pad = 2 * self._stroke_width
        avail_w = max(1, width - 2 * pad_w - stroke_pad)
        avail_h = max(1, height - 2 * pad_h - stroke_pad)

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
            self._draw_vertical(draw, layout, font, x1, y1, pad_w, pad_h, avail_w, avail_h, font_size, fill_color)
        else:
            self._draw_horizontal(draw, layout, font, x1, y1, pad_w, pad_h, avail_w, avail_h, font_size, fill_color)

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
        fill_color: tuple[int, int, int],
    ) -> None:
        """绘制横排文字，在 bbox 内居中。"""
        line_height = int(font_size * LINE_SPACING_RATIO)
        total_h = line_height * len(lines)
        # 居中起点
        start_y = y1 + pad_h + (avail_h - total_h) // 2

        # V1.16：描边偏移，让文字主体相对描边居中
        # PIL draw.text 的 stroke_width 向外扩展，故绘制位置需补 stroke_width
        # 偏移使整个「文字+描边」组合在 bbox 内居中
        stroke_offset = self._stroke_width
        text_kwargs: dict = {"font": font, "fill": fill_color}
        if self._stroke_width > 0:
            text_kwargs["stroke_width"] = self._stroke_width
            text_kwargs["stroke_fill"] = self._stroke_color

        for i, line in enumerate(lines):
            line_w = self._text_width(font, line)
            start_x = x1 + pad_w + (avail_w - line_w) // 2 + stroke_offset
            y = start_y + i * line_height + stroke_offset
            draw.text((start_x, y), line, **text_kwargs)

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
        fill_color: tuple[int, int, int],
    ) -> None:
        """绘制竖排文字：列从右到左，每列从上到下，整体居中。"""
        col_width = font_size
        char_height = int(font_size * CHAR_SPACING_RATIO)
        total_w = col_width * len(columns)
        # 列居中起点（最右列的 x 坐标）
        start_x = x1 + pad_w + (avail_w - total_w) // 2 + col_width * (len(columns) - 1)

        # V1.16：描边偏移，与横排保持一致的居中策略
        stroke_offset = self._stroke_width
        text_kwargs: dict = {"font": font, "fill": fill_color}
        if self._stroke_width > 0:
            text_kwargs["stroke_width"] = self._stroke_width
            text_kwargs["stroke_fill"] = self._stroke_color

        for col_idx, col in enumerate(columns):
            col_h = char_height * len(col)
            start_y = y1 + pad_h + (avail_h - col_h) // 2
            x = start_x - col_idx * col_width
            for ch_idx, ch in enumerate(col):
                y = start_y + ch_idx * char_height + stroke_offset
                # 单字居中到列宽
                ch_w = self._text_width(font, ch)
                draw.text((x + (col_width - ch_w) // 2 + stroke_offset, y), ch, **text_kwargs)

    # ---- 工具 ----

    @staticmethod
    def _extract_text_color(
        image: Image.Image,
        bbox: tuple[int, int, int, int],
        mask: np.ndarray | None = None,  # V2.1.8: 与原图同尺寸的 mask（0/255），仅提取 mask 区域内文字颜色
    ) -> tuple[int, int, int]:
        """从原图 bbox 区域提取文字主色调。

        V2.1.8: 当传入 mask 时，仅使用 mask 范围内的像素进行颜色提取，
        使用众色（量化 + 加权最频繁颜色）方法：
        - 白色/浅色像素（三通道均 > 230）不参与计算
        - 黑色/深色像素（三通道均 < 30）权重降至 0.5（排除描边干扰）
        - 其余像素权重 1.0
        无 mask 时回退黑色 (0,0,0)。
        """
        x1, y1, x2, y2 = bbox
        width, height = image.size
        x1 = max(0, min(x1, width))
        x2 = max(0, min(x2, width))
        y1 = max(0, min(y1, height))
        y2 = max(0, min(y2, height))

        if x2 <= x1 or y2 <= y1:
            return (0, 0, 0)

        if mask is not None:
            # V2.1.8: mask 范围众色提取
            try:
                crop = image.crop((x1, y1, x2, y2)).convert("RGB")
                arr = np.array(crop, dtype=np.float32)
            except (OSError, ValueError):
                return (0, 0, 0)

            try:
                mask_crop = mask[y1:y2, x1:x2]
                pixels = arr[mask_crop == 255]
            except (IndexError, ValueError):
                pixels = np.empty((0, 3), dtype=np.float32)

            if len(pixels) < 10:
                return (0, 0, 0)

            # 降采样以加速
            if len(pixels) > 10000:
                step = len(pixels) // 10000
                pixels = pixels[::step]

            # 排除白色/浅色像素（三通道均 > 230），降低黑色/深色像素权重（三通道均 < 30）
            white_mask = (pixels > 230).all(axis=1)
            dark_mask = (pixels < 30).all(axis=1) & ~white_mask
            # 白色不参与计算
            valid = ~white_mask
            pixels = pixels[valid]
            dark_mask = dark_mask[valid]

            if len(pixels) < 10:
                return (0, 0, 0)

            # 权重：黑色 0.2，其余 1.0
            weights = np.where(dark_mask, 0.2, 1.0)

            # 量化颜色到 16 级色块，加权众数选取最频繁颜色
            quantized = (pixels // 16).astype(np.int32)
            try:
                unique, inverse = np.unique(quantized, axis=0, return_inverse=True)
                weighted_counts = np.zeros(len(unique), dtype=np.float64)
                np.add.at(weighted_counts, inverse, weights)
                best_idx = weighted_counts.argmax()
                most_common = unique[best_idx]
                # 取该色块内所有像素的平均值
                mask_q = (quantized == most_common).all(axis=1)
                avg = pixels[mask_q].mean(axis=0).round().astype(int)
                return tuple(max(0, min(255, int(v))) for v in avg)
            except (ValueError, IndexError):
                return (0, 0, 0)

        # 无 mask 时回退黑色
        return (0, 0, 0)

    @staticmethod
    def extract_text_color(
        image: Image.Image,
        bbox: tuple[int, int, int, int],
        mask: np.ndarray | None = None,
    ) -> tuple[int, int, int]:
        """公开包装：从原图 bbox 区域提取文字主色调。

        委托给 ``_extract_text_color`` 实现，提供公开 API 供路由层/service 层调用。
        """
        return TextRenderer._extract_text_color(image, bbox, mask=mask)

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
    text_color: tuple[int, int, int] | None = None,
    stroke_width: int = 0,
    stroke_color: tuple[int, int, int] = (255, 255, 255),
) -> Image.Image:
    """便利函数：在 image 的 bbox 渲染 text。

    V1.16：新增 stroke_width / stroke_color 透传给 TextRenderer 构造函数，
    默认 stroke_width=0 不描边，向后兼容旧调用方。
    """
    renderer = TextRenderer(font_path, stroke_width=stroke_width, stroke_color=stroke_color)
    return renderer.render(image, bbox, text, orientation, text_color=text_color)


def match_blocks_by_color(
    project: object,
    block_id: str,
    tolerance: float,
    leaf_path: Path,
) -> dict:
    """按颜色匹配所有同色块。

    V2.1.10：以指定块的颜色为基准，遍历项目所有块提取颜色，
    RGB 欧氏距离 ≤ tolerance 视为匹配。

    性能优化：按图片分组加载，避免重复读取同一张图。

    Args:
        project: Project 实例（需有 .images 属性）
        block_id: 基准块 ID
        tolerance: 颜色匹配容差
        leaf_path: 项目根目录

    Returns:
        {"matching_block_ids": list[str], "color": [R,G,B], "color_hex": str, "count": int}
    """
    from ..storage.mask_store import load_mask

    # 查找基准块
    block = None
    for img_info in project.images:
        for b in img_info.blocks:
            if b.id == block_id:
                block = b
                break
        if block:
            break

    if block is None:
        return {"matching_block_ids": [], "color": [0, 0, 0], "color_hex": "#000000", "count": 0}

    # 提取基准块颜色
    img_path = leaf_path / block.image_path
    if not img_path.exists():
        return {"matching_block_ids": [], "color": [0, 0, 0], "color_hex": "#000000", "count": 0}

    base_image = Image.open(img_path).convert("RGB")
    base_mask = load_mask(leaf_path, block.mask_path) if block.mask_path else None
    base_color = TextRenderer.extract_text_color(base_image, block.bbox, mask=base_mask)
    base_color_arr = np.array(base_color, dtype=np.float32)

    # 按图片分组遍历所有块
    matching_ids: list[str] = []
    image_cache: dict[str, Image.Image] = {}

    for img_info in project.images:
        img_rel = img_info.path
        if img_rel not in image_cache:
            full_path = leaf_path / img_rel
            if not full_path.exists():
                continue
            image_cache[img_rel] = Image.open(full_path).convert("RGB")

        image = image_cache[img_rel]

        for b in img_info.blocks:
            mask = load_mask(leaf_path, b.mask_path) if b.mask_path else None
            color = TextRenderer.extract_text_color(image, b.bbox, mask=mask)
            color_arr = np.array(color, dtype=np.float32)

            # RGB 欧氏距离
            distance = np.sqrt(np.sum((color_arr - base_color_arr) ** 2))
            if distance <= tolerance:
                matching_ids.append(b.id)

    color_list = [int(base_color[0]), int(base_color[1]), int(base_color[2])]
    color_hex = "#{:02X}{:02X}{:02X}".format(*color_list)

    return {
        "matching_block_ids": matching_ids,
        "color": color_list,
        "color_hex": color_hex,
        "count": len(matching_ids),
    }
