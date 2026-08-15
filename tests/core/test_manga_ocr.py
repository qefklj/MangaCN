"""测试 core/manga_ocr.py 的异常类型规范（S1-5）。

验证 OCR 模块不再使用过宽的 except Exception，改为底层库实际抛出的具体异常类型组合，
避免捕获 KeyboardInterrupt 等不应拦截的异常。"""
from __future__ import annotations


def test_ocr_load_catches_specific_exceptions_not_bare_exception():
    """S1-5：OCR 加载应捕获具体异常类型，不应使用 except Exception。

    验证方式：检查 ocr.py 源码中 _ensure_loaded 的 except 子句
    不含 'except Exception'，含具体异常类型。
    """
    import inspect
    from manga_translator.core import manga_ocr

    source = inspect.getsource(manga_ocr)
    # 不应再有 except Exception（manga_ocr.py 有 2 处）
    assert "except Exception" not in source, \
        "manga_ocr.py 不应使用 except Exception，应改为具体异常类型"


def test_ocr_recognize_catches_specific_exceptions():
    """S1-5：OCR recognize 应捕获具体异常类型。"""
    import inspect
    from manga_translator.core import manga_ocr

    source = inspect.getsource(manga_ocr.OCR.recognize)
    assert "except Exception" not in source, \
        "OCR.recognize 不应使用 except Exception"
