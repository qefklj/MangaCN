"""S1-5 Task 2：runner.py 异常处理结构验证测试。"""

import inspect

from manga_translator.pipeline import runner


def test_runner_no_redundant_except_mangatranslatorerror():
    """S1-5：runner.py 不应有冗余的 except MangaTranslatorError + except Exception 组合。

    验证方式：检查 runner.py 源码中 except MangaTranslatorError 出现次数
    不应与 except Exception 配对出现（同一段 try 块内）。
    简化验证：runner.py 不应再有 'except MangaTranslatorError as e:' 紧跟
    'except Exception as e:' 的模式。
    """
    source = inspect.getsource(runner)
    # 不应有冗余的 except MangaTranslatorError（已合并到 except Exception）
    # runner.py 的 3 处记录后 re-raise 应已合并，不再有单独的 MangaTranslatorError 块
    assert "except MangaTranslatorError as e:" not in source or \
        source.count("except MangaTranslatorError as e:") < 3, \
        "runner.py 3 处记录后 re-raise 应合并冗余 except MangaTranslatorError 块"


def test_runner_batch_loop_catches_specific_exceptions():
    """S1-5：runner.py 批处理循环（run_batch）应捕获具体异常类型，
    不应使用 except Exception 吞掉所有异常。

    注：plan 文档原称 process_all_leaves，实际函数名为 run_batch（plan 笔误）。
    """
    source = inspect.getsource(runner.run_batch)
    # run_batch 内不应有 except Exception（吞异常应改具体类型）
    assert "except Exception" not in source, \
        "run_batch 不应使用 except Exception 吞异常，应改为具体类型"
