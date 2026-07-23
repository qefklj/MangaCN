"""测试 core/detector.py 的异常类型规范（S1-5）。

验证 Detector 模块不再使用过宽的 except Exception，改为底层库实际抛出的具体异常类型组合，
避免捕获 KeyboardInterrupt 等不应拦截的异常。
"""
from __future__ import annotations


def test_detector_catches_specific_exceptions_not_bare_exception():
    """S1-5：Detector 应捕获具体异常类型，不应使用 except Exception。

    验证方式：检查 detector.py 源码不含 'except Exception'。
    """
    import inspect
    from manga_translator.core import detector

    source = inspect.getsource(detector)
    # 不应再有 except Exception（detector.py 有 3 处）
    assert "except Exception" not in source, \
        "detector.py 不应使用 except Exception，应改为具体异常类型"
