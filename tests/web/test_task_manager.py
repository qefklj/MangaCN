# tests/web/test_task_manager.py
"""引擎注册表单例工厂测试（M5：迁移至 registry）。"""
from pathlib import Path
from unittest.mock import MagicMock, patch

from manga_translator.config import AppConfig
from manga_translator.core.engine_registry import (
    _ENGINE_FACTORIES,
    _ENGINE_INSTANCES,
    get_engine,
    invalidate,
    register_engine,
)


def test_get_engine_returns_singleton():
    """get_engine 多次调用返回同一实例。"""
    cfg = AppConfig()
    # 注册 mock 工厂，清除缓存，验证单例语义
    saved = _ENGINE_FACTORIES.copy()
    _ENGINE_FACTORIES.clear()
    _ENGINE_INSTANCES.clear()
    try:
        mock_factory = MagicMock(return_value=MagicMock())
        register_engine("test_singleton", mock_factory)

        engine1 = get_engine("test_singleton", cfg)
        engine2 = get_engine("test_singleton", cfg)
        assert engine1 is engine2
        mock_factory.assert_called_once()
    finally:
        _ENGINE_FACTORIES.clear()
        _ENGINE_FACTORIES.update(saved)
        _ENGINE_INSTANCES.clear()


def test_get_engine_thread_safe():
    """并发调用不会创建多个实例。"""
    import threading

    cfg = AppConfig()
    saved = _ENGINE_FACTORIES.copy()
    _ENGINE_FACTORIES.clear()
    _ENGINE_INSTANCES.clear()
    try:
        mock_factory = MagicMock(return_value=MagicMock())
        register_engine("test_thread_safe", mock_factory)
        engines = []

        def _get_engine():
            engines.append(get_engine("test_thread_safe", cfg))

        threads = [threading.Thread(target=_get_engine) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # 所有线程拿到同一实例
        assert all(e is engines[0] for e in engines)
        mock_factory.assert_called_once()
    finally:
        _ENGINE_FACTORIES.clear()
        _ENGINE_FACTORIES.update(saved)
        _ENGINE_INSTANCES.clear()


# === V2.0.4.3：bbox_contain_threshold 透传测试 ===


def test_run_pipeline_passes_bbox_contain_threshold_to_run_full_pipeline(tmp_path):
    """_run_pipeline 从 cfg 读取 bbox_contain_threshold 透传给 run_full_pipeline。"""
    from manga_translator.web.task_manager import TaskManager, TaskStatus

    captured_options = None

    def fake_run_full_pipeline(leaf, options, **kwargs):
        nonlocal captured_options
        captured_options = options
        from manga_translator.models.project import Project
        return Project(root_path=str(leaf), stage="embedded")

    fake_cfg = MagicMock()
    fake_cfg.ocr_backend = "manga_ocr"
    fake_cfg.font_path = ""
    fake_cfg.embed_stroke_width = 0
    fake_cfg.embed_stroke_color = "255,255,255"

    with patch("manga_translator.web.task_manager.run_full_pipeline",
               side_effect=fake_run_full_pipeline), \
         patch("manga_translator.web.task_manager.setup_logging"), \
         patch("manga_translator.web.task_manager.ensure_hf_home"), \
         patch("manga_translator.web.task_manager.load_config", return_value=fake_cfg), \
         patch("manga_translator.web.task_manager.resolve_font",
               return_value=Path("/tmp/fake.ttf")), \
         patch("manga_translator.web.task_manager.resolve_stroke_params",
               return_value=(0, (255, 255, 255))), \
         patch("manga_translator.web.task_manager.get_engine",
               return_value=MagicMock()):
        tm = TaskManager.__new__(TaskManager)
        tm._notify = MagicMock()  # 跳过 __init__，mock 掉通知逻辑
        status = TaskStatus(leaf=tmp_path, progress=MagicMock())
        tm._run_pipeline(
            leaf=tmp_path,
            cfg={
                "ollama_url": "http://localhost:11434",
                "model": "qwen2.5:7b",
                "context_size": 4096,
                "bbox_contain_threshold": 0.65,
            },
            review_checkpoint=False,
            status=status,
        )

    assert captured_options.extract.bbox_contain_threshold == 0.65, \
        f"_run_pipeline 未透传 bbox_contain_threshold=0.65，实际: {captured_options.extract.bbox_contain_threshold}"


def test_run_pipeline_default_bbox_contain_threshold_0_5(tmp_path):
    """V2.2.3：_run_pipeline 未传 bbox_contain_threshold 时用默认 0.5。"""
    from manga_translator.web.task_manager import TaskManager, TaskStatus

    captured_options = None

    def fake_run_full_pipeline(leaf, options, **kwargs):
        nonlocal captured_options
        captured_options = options
        from manga_translator.models.project import Project
        return Project(root_path=str(leaf), stage="embedded")

    fake_cfg = MagicMock()
    fake_cfg.ocr_backend = "manga_ocr"
    fake_cfg.font_path = ""
    fake_cfg.embed_stroke_width = 0
    fake_cfg.embed_stroke_color = "255,255,255"
    fake_cfg.bbox_contain_threshold = 0.5

    with patch("manga_translator.web.task_manager.run_full_pipeline",
               side_effect=fake_run_full_pipeline), \
         patch("manga_translator.web.task_manager.setup_logging"), \
         patch("manga_translator.web.task_manager.ensure_hf_home"), \
         patch("manga_translator.web.task_manager.load_config", return_value=fake_cfg), \
         patch("manga_translator.web.task_manager.resolve_font",
               return_value=Path("/tmp/fake.ttf")), \
         patch("manga_translator.web.task_manager.resolve_stroke_params",
               return_value=(0, (255, 255, 255))), \
         patch("manga_translator.web.task_manager.get_engine",
               return_value=MagicMock()):
        tm = TaskManager.__new__(TaskManager)
        tm._notify = MagicMock()  # 跳过 __init__，mock 掉通知逻辑
        status = TaskStatus(leaf=tmp_path, progress=MagicMock())
        tm._run_pipeline(
            leaf=tmp_path,
            cfg={
                "ollama_url": "http://localhost:11434",
                "model": "qwen2.5:7b",
                "context_size": 4096,
                # 不传 bbox_contain_threshold
            },
            review_checkpoint=False,
            status=status,
        )

    assert captured_options.extract.bbox_contain_threshold == 0.5


def test_run_pipeline_passes_optimizer_to_run_full_pipeline(tmp_path):
    """V2.1.13：_run_pipeline 从 cfg/AppConfig 构造 ImageOptimizer 透传给 run_full_pipeline。"""
    from manga_translator.web.task_manager import TaskManager, TaskStatus
    from manga_translator.core.image_optimizer import ImageOptimizer

    captured_options = None

    def fake_run_full_pipeline(leaf, options, **kwargs):
        nonlocal captured_options
        captured_options = options
        from manga_translator.models.project import Project
        return Project(root_path=str(leaf), stage="embedded")

    fake_cfg = MagicMock()
    fake_cfg.ocr_backend = "manga_ocr"
    fake_cfg.font_path = ""
    fake_cfg.embed_stroke_width = 0
    fake_cfg.embed_stroke_color = "255,255,255"
    # V2.1.13：optimizer 相关字段默认值
    fake_cfg.optimizer = "lossless"
    fake_cfg.optimizer_tools_dir = ""
    fake_cfg.jpeg_quality = 100
    fake_cfg.webp_quality = 100
    fake_cfg.png_lossy_quality = "90-99"

    with patch("manga_translator.web.task_manager.run_full_pipeline",
               side_effect=fake_run_full_pipeline), \
         patch("manga_translator.web.task_manager.setup_logging"), \
         patch("manga_translator.web.task_manager.ensure_hf_home"), \
         patch("manga_translator.web.task_manager.load_config", return_value=fake_cfg), \
         patch("manga_translator.web.task_manager.resolve_font",
               return_value=Path("/tmp/fake.ttf")), \
         patch("manga_translator.web.task_manager.resolve_stroke_params",
               return_value=(0, (255, 255, 255))), \
         patch("manga_translator.web.task_manager.get_engine",
               return_value=MagicMock()):
        tm = TaskManager.__new__(TaskManager)
        tm._notify = MagicMock()
        status = TaskStatus(leaf=tmp_path, progress=MagicMock())
        tm._run_pipeline(
            leaf=tmp_path,
            cfg={
                "ollama_url": "http://localhost:11434",
                "model": "qwen2.5:7b",
                "context_size": 4096,
                "optimizer": "lossless",
                "optimizer_tools_dir": str(tmp_path),
            },
            review_checkpoint=False,
            status=status,
        )

    assert captured_options.optimizer is not None, "run_full_pipeline 未收到 optimizer 参数"
    optimizer = captured_options.optimizer
    assert isinstance(optimizer, ImageOptimizer), f"expected ImageOptimizer, got {type(optimizer)}"
    assert optimizer._cfg.mode == "lossless"
    assert optimizer._cfg.tools_dir == tmp_path


def test_run_pipeline_optimizer_off_returns_none(tmp_path):
    """V2.1.13：optimizer == 'off' 时 _build_optimizer 返回 None。"""
    from manga_translator.web.task_manager import TaskManager, TaskStatus

    captured_options = None

    def fake_run_full_pipeline(leaf, options, **kwargs):
        nonlocal captured_options
        captured_options = options
        from manga_translator.models.project import Project
        return Project(root_path=str(leaf), stage="embedded")

    fake_cfg = MagicMock()
    fake_cfg.ocr_backend = "manga_ocr"
    fake_cfg.font_path = ""
    fake_cfg.embed_stroke_width = 0
    fake_cfg.embed_stroke_color = "255,255,255"
    fake_cfg.optimizer = "off"

    with patch("manga_translator.web.task_manager.run_full_pipeline",
               side_effect=fake_run_full_pipeline), \
         patch("manga_translator.web.task_manager.setup_logging"), \
         patch("manga_translator.web.task_manager.ensure_hf_home"), \
         patch("manga_translator.web.task_manager.load_config", return_value=fake_cfg), \
         patch("manga_translator.web.task_manager.resolve_font",
               return_value=Path("/tmp/fake.ttf")), \
         patch("manga_translator.web.task_manager.resolve_stroke_params",
               return_value=(0, (255, 255, 255))), \
         patch("manga_translator.web.task_manager.get_engine",
               return_value=MagicMock()):
        tm = TaskManager.__new__(TaskManager)
        tm._notify = MagicMock()
        status = TaskStatus(leaf=tmp_path, progress=MagicMock())
        tm._run_pipeline(
            leaf=tmp_path,
            cfg={
                "ollama_url": "http://localhost:11434",
                "model": "qwen2.5:7b",
                "context_size": 4096,
                "optimizer": "off",
            },
            review_checkpoint=False,
            status=status,
        )

    assert captured_options.optimizer is None, "optimizer=off 时应返回 None"


def test_run_embed_passes_optimizer_to_embed(tmp_path):
    """V2.1.13：_run_embed 从 cfg/AppConfig 构造 ImageOptimizer 透传给 embed。"""
    from manga_translator.web.task_manager import TaskManager, TaskStatus
    from manga_translator.core.image_optimizer import ImageOptimizer

    captured_options = None

    def fake_embed(proj, options, **kwargs):
        nonlocal captured_options
        captured_options = options
        from manga_translator.models.project import Project
        return Project(root_path=str(proj), stage="embedded")

    fake_cfg = MagicMock()
    fake_cfg.ocr_backend = "manga_ocr"
    fake_cfg.font_path = ""
    fake_cfg.embed_stroke_width = 0
    fake_cfg.embed_stroke_color = "255,255,255"
    fake_cfg.optimizer = "lossless"
    fake_cfg.optimizer_tools_dir = ""
    fake_cfg.jpeg_quality = 100
    fake_cfg.webp_quality = 100
    fake_cfg.png_lossy_quality = "90-99"

    with patch("manga_translator.web.task_manager.embed",
               side_effect=fake_embed), \
         patch("manga_translator.web.task_manager.setup_logging"), \
         patch("manga_translator.web.task_manager.ensure_hf_home"), \
         patch("manga_translator.web.task_manager.load_config", return_value=fake_cfg), \
         patch("manga_translator.web.task_manager.resolve_font",
               return_value=Path("/tmp/fake.ttf")), \
         patch("manga_translator.web.task_manager.resolve_stroke_params",
               return_value=(0, (255, 255, 255))), \
         patch("manga_translator.web.task_manager.load_reference_project",
               return_value=None), \
         patch("manga_translator.web.task_manager.load_project",
               return_value=MagicMock()):
        tm = TaskManager.__new__(TaskManager)
        tm._notify = MagicMock()
        status = TaskStatus(leaf=tmp_path, progress=MagicMock())
        tm._run_embed(
            leaf=tmp_path,
            cfg={
                "ollama_url": "http://localhost:11434",
                "model": "qwen2.5:7b",
                "context_size": 4096,
                "optimizer": "lossless",
                "optimizer_tools_dir": str(tmp_path),
            },
            status=status,
        )

    assert captured_options.optimizer is not None, "embed 未收到 optimizer 参数"
    optimizer = captured_options.optimizer
    assert isinstance(optimizer, ImageOptimizer), f"expected ImageOptimizer, got {type(optimizer)}"
    assert optimizer._cfg.mode == "lossless"
    assert optimizer._cfg.tools_dir == tmp_path


# === V2.3.9：sd_color_block_* 透传测试 ===


def test_run_pipeline_passes_sd_color_block_params_to_run_full_pipeline(tmp_path):
    """V2.3.9：_run_pipeline 从 cfg 读取 6 个 sd_color_block_* 透传给 run_full_pipeline。"""
    from manga_translator.web.task_manager import TaskManager, TaskStatus

    captured_options = None

    def fake_run_full_pipeline(leaf, options, **kwargs):
        nonlocal captured_options
        captured_options = options
        from manga_translator.models.project import Project
        return Project(root_path=str(leaf), stage="embedded")

    fake_cfg = MagicMock()
    fake_cfg.ocr_backend = "manga_ocr"
    fake_cfg.font_path = ""
    fake_cfg.embed_stroke_width = 0
    fake_cfg.embed_stroke_color = "255,255,255"

    with patch("manga_translator.web.task_manager.run_full_pipeline",
               side_effect=fake_run_full_pipeline), \
         patch("manga_translator.web.task_manager.setup_logging"), \
         patch("manga_translator.web.task_manager.ensure_hf_home"), \
         patch("manga_translator.web.task_manager.load_config", return_value=fake_cfg), \
         patch("manga_translator.web.task_manager.resolve_font",
               return_value=Path("/tmp/fake.ttf")), \
         patch("manga_translator.web.task_manager.resolve_stroke_params",
               return_value=(0, (255, 255, 255))), \
         patch("manga_translator.web.task_manager.get_engine",
               return_value=MagicMock()):
        tm = TaskManager.__new__(TaskManager)
        tm._notify = MagicMock()  # 跳过 __init__，mock 掉通知逻辑
        status = TaskStatus(leaf=tmp_path, progress=MagicMock())
        tm._run_pipeline(
            leaf=tmp_path,
            cfg={
                "ollama_url": "http://localhost:11434",
                "model": "qwen2.5:7b",
                "context_size": 4096,
                "sd_color_block_detect": False,
                "sd_color_block_guidances": [0.5, 1.0],
                "sd_color_block_denoises": [0.4, 0.6],
                "sd_color_block_grad_threshold": 8.0,
                "sd_color_block_area_ratio": 0.8,
                "sd_color_block_min_side": 16,
            },
            review_checkpoint=False,
            status=status,
        )

    assert captured_options.embed.sd_color_block_detect is False, \
        f"未透传 sd_color_block_detect，实际: {captured_options.embed.sd_color_block_detect}"
    assert captured_options.embed.sd_color_block_guidances == [0.5, 1.0]
    assert captured_options.embed.sd_color_block_denoises == [0.4, 0.6]
    assert captured_options.embed.sd_color_block_grad_threshold == 8.0
    assert captured_options.embed.sd_color_block_area_ratio == 0.8
    assert captured_options.embed.sd_color_block_min_side == 16


def test_run_pipeline_default_sd_color_block_params(tmp_path):
    """V2.3.9：_run_pipeline 未传 sd_color_block_* 时用 AppConfig 默认值。"""
    from manga_translator.web.task_manager import TaskManager, TaskStatus

    captured_options = None

    def fake_run_full_pipeline(leaf, options, **kwargs):
        nonlocal captured_options
        captured_options = options
        from manga_translator.models.project import Project
        return Project(root_path=str(leaf), stage="embedded")

    fake_cfg = MagicMock()
    fake_cfg.ocr_backend = "manga_ocr"
    fake_cfg.font_path = ""
    fake_cfg.embed_stroke_width = 0
    fake_cfg.embed_stroke_color = "255,255,255"
    # AppConfig 默认值
    fake_cfg.sd_color_block_detect = True
    fake_cfg.sd_color_block_guidances = [1.1, 1.5, 1.9]
    fake_cfg.sd_color_block_denoises = [0.6, 0.8, 1.0]
    fake_cfg.sd_color_block_grad_threshold = 10.0
    fake_cfg.sd_color_block_area_ratio = 0.7
    fake_cfg.sd_color_block_min_side = 32

    with patch("manga_translator.web.task_manager.run_full_pipeline",
               side_effect=fake_run_full_pipeline), \
         patch("manga_translator.web.task_manager.setup_logging"), \
         patch("manga_translator.web.task_manager.ensure_hf_home"), \
         patch("manga_translator.web.task_manager.load_config", return_value=fake_cfg), \
         patch("manga_translator.web.task_manager.resolve_font",
               return_value=Path("/tmp/fake.ttf")), \
         patch("manga_translator.web.task_manager.resolve_stroke_params",
               return_value=(0, (255, 255, 255))), \
         patch("manga_translator.web.task_manager.get_engine",
               return_value=MagicMock()):
        tm = TaskManager.__new__(TaskManager)
        tm._notify = MagicMock()  # 跳过 __init__，mock 掉通知逻辑
        status = TaskStatus(leaf=tmp_path, progress=MagicMock())
        tm._run_pipeline(
            leaf=tmp_path,
            cfg={
                "ollama_url": "http://localhost:11434",
                "model": "qwen2.5:7b",
                "context_size": 4096,
                # 不传 sd_color_block_*，验证默认值
            },
            review_checkpoint=False,
            status=status,
        )

    assert captured_options.embed.sd_color_block_detect is True
    assert captured_options.embed.sd_color_block_guidances == [1.1, 1.5, 1.9]
    assert captured_options.embed.sd_color_block_denoises == [0.6, 0.8, 1.0]
    assert captured_options.embed.sd_color_block_grad_threshold == 10.0
    assert captured_options.embed.sd_color_block_area_ratio == 0.7
    assert captured_options.embed.sd_color_block_min_side == 32


# V2.2.2 Spec：倾斜文本检测器单例测试（M5：迁移至 registry）
def test_get_ppocr_det_returns_singleton():
    """V2.2.2：get_engine('ppocr_det') 返回进程级单例。"""
    cfg = AppConfig()
    saved = _ENGINE_FACTORIES.copy()
    _ENGINE_FACTORIES.clear()
    _ENGINE_INSTANCES.clear()
    try:
        mock_factory = MagicMock(return_value=MagicMock())
        register_engine("ppocr_det", mock_factory)
        a = get_engine("ppocr_det", cfg)
        b = get_engine("ppocr_det", cfg)
        assert a is b
        mock_factory.assert_called_once()
    finally:
        _ENGINE_FACTORIES.clear()
        _ENGINE_FACTORIES.update(saved)
        _ENGINE_INSTANCES.clear()


def test_get_ppocr_v6_engine_returns_singleton():
    """V2.2.0 Spec 5：get_engine('ppocrv6') 返回进程级单例。"""
    cfg = AppConfig()
    saved = _ENGINE_FACTORIES.copy()
    _ENGINE_FACTORIES.clear()
    _ENGINE_INSTANCES.clear()
    try:
        mock_factory = MagicMock(return_value=MagicMock())
        register_engine("ppocrv6", mock_factory)
        a = get_engine("ppocrv6", cfg)
        b = get_engine("ppocrv6", cfg)
        assert a is b
        mock_factory.assert_called_once()
    finally:
        _ENGINE_FACTORIES.clear()
        _ENGINE_FACTORIES.update(saved)
        _ENGINE_INSTANCES.clear()


# V2.3.0：QwenVL 引擎注册表后端分支测试（M5：迁移至 registry）


class TestGetQwenVlEngineApiBranch:
    def test_api_backend_returns_openai_compatible(self, tmp_path, monkeypatch):
        """vl_backend=api 时返回 OpenAICompatibleVLOCR 实例。"""
        monkeypatch.setenv("HOME", str(tmp_path))
        invalidate("qwen3_vl_4b")

        cfg = AppConfig(vl_backend="api", vl_api_key="sk-test",
                        vl_api_base_url="https://api.example.com/v1",
                        vl_api_model="gpt-4o")
        engine = get_engine("qwen3_vl_4b", cfg)
        from manga_translator.core.qwen_vl_ocr import OpenAICompatibleVLOCR
        assert isinstance(engine, OpenAICompatibleVLOCR)
        assert engine._api_key == "sk-test"
        assert engine._model == "gpt-4o"

    def test_ollama_backend_returns_qwen_vl(self, tmp_path, monkeypatch):
        """vl_backend=ollama 时返回 QwenVLOCR 实例（用 vl_ollama_url）。"""
        monkeypatch.setenv("HOME", str(tmp_path))
        invalidate("qwen3_vl_4b")

        cfg = AppConfig(vl_backend="ollama", vl_ollama_url="http://my-ollama:11434")
        engine = get_engine("qwen3_vl_4b", cfg)
        from manga_translator.core.qwen_vl_ocr import QwenVLOCR
        assert isinstance(engine, QwenVLOCR)
        assert engine._url == "http://my-ollama:11434"

    def test_switch_backend_rebuilds_singleton(self, tmp_path, monkeypatch):
        """切换 vl_backend 时重建单例（配置指纹变化触发）。"""
        monkeypatch.setenv("HOME", str(tmp_path))
        invalidate("qwen3_vl_4b")

        # 先 ollama
        cfg_ollama = AppConfig(vl_backend="ollama", vl_ollama_url="http://localhost:11434")
        engine1 = get_engine("qwen3_vl_4b", cfg_ollama)
        from manga_translator.core.qwen_vl_ocr import QwenVLOCR
        assert isinstance(engine1, QwenVLOCR)

        # 切换到 api（不同配置指纹 → 自动重建实例）
        cfg_api = AppConfig(vl_backend="api", vl_api_key="sk-test",
                            vl_api_base_url="https://api.example.com/v1",
                            vl_api_model="gpt-4o")
        engine2 = get_engine("qwen3_vl_4b", cfg_api)
        from manga_translator.core.qwen_vl_ocr import OpenAICompatibleVLOCR
        assert isinstance(engine2, OpenAICompatibleVLOCR)
        assert engine2 is not engine1