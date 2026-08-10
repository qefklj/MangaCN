"""SD 修复后端测试（V2.3.9）。

Task 4：_run_inference 支持调用方显式覆盖 guidance_scale / strength；
均不传时回退 self._guidance_scale / self._denoise。

Task 5：_repair_with_retry 重修复闭环——首次通过即停、第 k 组参数通过、
9 组全失败回退首次结果并追加 report。
"""
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from PIL import Image

from manga_translator.infrastructure.inpainter.sd_inpainting import (
    SDInpaintingInpainter,
)


@pytest.fixture
def sd_inp():
    with patch.object(SDInpaintingInpainter, "_get_pipe") as mock_get_pipe:
        inst = SDInpaintingInpainter(models_dir=Path("/tmp/m"), use_lcm_lora=False)
        inst._pipe = MagicMock()
        # _get_pipe() 返回 inst._pipe（测试中替换为 fake_pipe 以捕获调用参数）
        mock_get_pipe.side_effect = lambda: inst._pipe
        yield inst


def test_run_inference_passes_guidance_and_strength(sd_inp):
    fake_pipe = MagicMock()
    fake_pipe.return_value.images = [Image.new("RGB", (64, 64))]
    sd_inp._pipe = fake_pipe
    sd_inp._num_inference_steps = 6
    sd_inp._guidance_scale = 1.5
    sd_inp._denoise = 0.6
    img = Image.new("RGB", (64, 64))
    mask = Image.new("L", (64, 64))
    sd_inp._run_inference(img, mask, strength=0.8, guidance_scale=1.1)
    _, kwargs = fake_pipe.call_args
    assert kwargs["guidance_scale"] == 1.1
    assert kwargs["strength"] == 0.8
    assert kwargs["num_inference_steps"] == 8  # max(6, ceil(6/0.8)=8)


def test_run_inference_defaults(sd_inp):
    fake_pipe = MagicMock()
    fake_pipe.return_value.images = [Image.new("RGB", (64, 64))]
    sd_inp._pipe = fake_pipe
    sd_inp._num_inference_steps = 6
    sd_inp._guidance_scale = 1.5
    sd_inp._denoise = 0.6
    sd_inp._run_inference(Image.new("RGB", (64, 64)), Image.new("L", (64, 64)))
    _, kwargs = fake_pipe.call_args
    assert kwargs["guidance_scale"] == 1.5
    assert kwargs["strength"] == 0.6


# ---------------------------------------------------------------------------
# Task 5：_repair_with_retry 重修复闭环
# ---------------------------------------------------------------------------


def _pure_color_image(size=(64, 64)):
    return Image.new("RGB", size, (200, 200, 200))


def test_repair_with_retry_first_pass(sd_inp):
    calls = []

    def infer(g, d):
        calls.append((g, d))
        return _pure_color_image()

    def detect(img):
        return False  # 首次未检出含色块 → 通过

    _, passed = sd_inp._repair_with_retry(infer, detect, None, None)
    assert passed is True
    assert len(calls) == 1


def test_repair_with_retry_hits_kth(sd_inp):
    """首次 (1.5,0.6) 检出含色块；循环第 5 组 (1.5,0.8) 未检出含色块 → 采用该次结果。"""
    calls = []

    def infer(g, d):
        calls.append((g, d))
        return _pure_color_image()

    def detect(img):
        return len(calls) != 6  # 仅第 6 次（首次 + 循环第 5 组）未检出含色块 → 通过

    _, passed = sd_inp._repair_with_retry(infer, detect, None, None)
    assert passed is True
    assert calls == [
        (1.5, 0.6),   # 首次：用户默认（检出含色块 → 进入重修复）
        (1.1, 0.6), (1.1, 0.8), (1.1, 1.0), (1.5, 0.6), (1.5, 0.8),
    ]
    assert len(calls) == 6


def test_repair_with_retry_all_fail_appends_report(sd_inp):
    def infer(g, d):
        return _pure_color_image()

    def detect(img):
        return True  # 始终检出含色块 → 重修复全部失败

    report: list[str] = []
    _, passed = sd_inp._repair_with_retry(infer, detect, report, "002_004")
    assert passed is False
    assert report == ["002_004"]  # 9 次全失败回退，追加编号


def test_repair_with_retry_all_fail_no_report(sd_inp):
    def infer(g, d):
        return _pure_color_image()

    def detect(img):
        return True  # 始终检出含色块 → 重修复全部失败

    report: list[str] = []
    _, passed = sd_inp._repair_with_retry(infer, detect, report, None)
    assert passed is False
    assert report == []  # report_id 为 None → 不追加（覆盖 report_id is None 分支）


# ---------------------------------------------------------------------------
# Task 6：fill() 单块路径接入色块检测闭环
# ---------------------------------------------------------------------------


def test_fill_appends_report_when_color_block_undetected(sd_inp):
    """fill()：detect_color_block 始终判色块（9 次重修复全失败）→ 回退首结果并追加 report。"""
    report: list[str] = []
    sd_inp._color_block_detect = True
    with patch(
        "manga_translator.infrastructure.inpainter.sd_inpainting.detect_color_block",
        return_value=True,  # 始终判为色块 → 重修复全失败
    ), patch.object(
        sd_inp, "_run_inference",
        return_value=np.full((64, 64, 3), 200, dtype=np.uint8),
    ):
        sd_inp.fill(
            _pure_color_image(), (10, 10, 50, 50),
            color_block_report=report, report_id="002_004",
        )
    assert report == ["002_004"]
    # 结果回退为首次修复结果（纯色块），流程不抛异常


def test_fill_no_report_when_first_pass(sd_inp):
    """fill()：首次修复即通过检测 → report 为空。"""
    report: list[str] = []
    sd_inp._color_block_detect = True
    with patch(
        "manga_translator.infrastructure.inpainter.sd_inpainting.detect_color_block",
        return_value=False,  # 不判色块 → 首次即通过
    ), patch.object(
        sd_inp, "_run_inference",
        return_value=np.full((64, 64, 3), 200, dtype=np.uint8),
    ):
        sd_inp.fill(
            _pure_color_image(), (10, 10, 50, 50),
            color_block_report=report, report_id="002_004",
        )
    assert report == []
