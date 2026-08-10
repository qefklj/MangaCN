"""SD 修复后端 _run_inference guidance_scale 覆盖支持测试（V2.3.9）。

Task 4：_run_inference 支持调用方显式覆盖 guidance_scale / strength；
均不传时回退 self._guidance_scale / self._denoise。
"""
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from manga_translator.infrastructure.inpainter.sd_inpainting import (
    SDInpaintingInpainter,
)


@pytest.fixture
def sd_inp():
    with patch.object(SDInpaintingInpainter, "_get_pipe") as mock_get_pipe, \
         patch("manga_translator.infrastructure.inpainter.sd_inpainting.Image") as mock_img:
        inst = SDInpaintingInpainter(models_dir=Path("/tmp/m"), use_lcm_lora=False)
        inst._pipe = MagicMock()
        # _get_pipe() 返回 inst._pipe（测试中替换为 fake_pipe 以捕获调用参数）
        mock_get_pipe.side_effect = lambda: inst._pipe
        mock_img.fromarray.side_effect = lambda arr: Image.fromarray(arr)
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
