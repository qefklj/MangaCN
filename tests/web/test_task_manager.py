# tests/web/test_task_manager.py
"""get_paddle_engine 单例工厂测试。"""
from pathlib import Path
from unittest.mock import MagicMock, patch

from manga_translator.web.task_manager import get_paddle_engine


def test_get_paddle_engine_returns_singleton():
    """多次调用返回同一实例。"""
    with patch("manga_translator.web.task_manager.PaddleOCREngine") as mock_cls, \
         patch("manga_translator.web.task_manager._paddle_engine_singleton", None):
        mock_cls.return_value = MagicMock()
        engine1 = get_paddle_engine()
        engine2 = get_paddle_engine()
        assert engine1 is engine2
        mock_cls.assert_called_once()


def test_get_paddle_engine_thread_safe():
    """并发调用不会创建多个实例。"""
    import threading

    # 清除单例缓存，确保线程安全测试独立
    with patch("manga_translator.web.task_manager.PaddleOCREngine") as mock_cls, \
         patch("manga_translator.web.task_manager._paddle_engine_singleton", None):
        mock_cls.return_value = MagicMock()
        engines = []

        def get_engine():
            engines.append(get_paddle_engine())

        threads = [threading.Thread(target=get_engine) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # 所有线程拿到同一实例
        assert all(e is engines[0] for e in engines)
        mock_cls.assert_called_once()


# === V2.0.4.3：bbox_contain_threshold 透传测试 ===


def test_run_pipeline_passes_bbox_contain_threshold_to_run_full_pipeline(tmp_path):
    """_run_pipeline 从 cfg 读取 bbox_contain_threshold 透传给 run_full_pipeline。"""
    from manga_translator.web.task_manager import TaskManager, TaskStatus

    captured_kwargs: dict = {}

    def fake_run_full_pipeline(leaf, **kwargs):
        captured_kwargs.update(kwargs)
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
         patch("manga_translator.web.task_manager._resolve_font",
               return_value=Path("/tmp/fake.ttf")), \
         patch("manga_translator.web.task_manager._resolve_stroke_params",
               return_value=(0, (255, 255, 255))), \
         patch("manga_translator.web.task_manager.get_paddle_engine",
               return_value=MagicMock()), \
         patch("manga_translator.web.task_manager.get_paddle_vl_engine",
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

    assert captured_kwargs.get("bbox_contain_threshold") == 0.65, \
        f"_run_pipeline 未透传 bbox_contain_threshold=0.65，实际: {captured_kwargs.get('bbox_contain_threshold')}"


def test_run_pipeline_default_bbox_contain_threshold_0_8(tmp_path):
    """_run_pipeline 未传 bbox_contain_threshold 时用默认 0.8。"""
    from manga_translator.web.task_manager import TaskManager, TaskStatus

    captured_kwargs: dict = {}

    def fake_run_full_pipeline(leaf, **kwargs):
        captured_kwargs.update(kwargs)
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
         patch("manga_translator.web.task_manager._resolve_font",
               return_value=Path("/tmp/fake.ttf")), \
         patch("manga_translator.web.task_manager._resolve_stroke_params",
               return_value=(0, (255, 255, 255))), \
         patch("manga_translator.web.task_manager.get_paddle_engine",
               return_value=MagicMock()), \
         patch("manga_translator.web.task_manager.get_paddle_vl_engine",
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

    assert captured_kwargs.get("bbox_contain_threshold") == 0.8