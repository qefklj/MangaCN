"""测试 batch_status_store：批量执行状态持久化。

V2.1.4 新增：验证阶段级增量更新、原子写、线程安全、清空等行为。

覆盖点：
    - 文件不存在时返回空结构
    - save_stage_result 增量更新（保留其他阶段）
    - clear_batch_status 清空
    - 持久化后重新加载一致性
    - 并发写入不损坏文件
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from manga_translator.storage import batch_status_store


@pytest.fixture
def status_path(tmp_path: Path):
    """使用临时目录作为状态文件路径，测试后恢复默认。"""
    path = tmp_path / "batch_status.json"
    batch_status_store.set_status_path(path)
    yield path
    batch_status_store.set_status_path(None)


def _make_stage_result(
    stage: str,
    total: int = 10,
    success: int = 8,
    results: list | None = None,
) -> dict:
    """构造阶段结果字典。"""
    return {
        "batch_id": f"20260802_153000_{stage}",
        "total": total,
        "success": success,
        "started_at": "2026-08-02T15:30:00",
        "finished_at": "2026-08-02T15:50:00",
        "results": results or [],
    }


def test_load_batch_status_file_not_exists_returns_empty(status_path: Path):
    """文件不存在时返回空结构。"""
    assert not status_path.exists()
    data = batch_status_store.load_batch_status()
    assert data == {"version": 1, "last_updated": "", "stages": {}}


def test_save_stage_result_creates_file(status_path: Path):
    """save_stage_result 应创建状态文件。"""
    result = _make_stage_result("extract", total=5, success=5)
    batch_status_store.save_stage_result("extract", result)
    assert status_path.exists()
    data = batch_status_store.load_batch_status()
    assert data["stages"]["extract"] == result
    assert data["last_updated"] != ""


def test_save_stage_result_preserves_other_stages(status_path: Path):
    """增量更新：先写 extract，再写 translate，extract 应保留。"""
    extract_result = _make_stage_result("extract", total=10, success=8)
    batch_status_store.save_stage_result("extract", extract_result)

    translate_result = _make_stage_result("translate", total=10, success=10)
    batch_status_store.save_stage_result("translate", translate_result)

    data = batch_status_store.load_batch_status()
    assert data["stages"]["extract"] == extract_result
    assert data["stages"]["translate"] == translate_result


def test_save_stage_result_overwrites_same_stage(status_path: Path):
    """同一阶段再次写入应覆盖旧结果。"""
    first = _make_stage_result("extract", total=5, success=3)
    batch_status_store.save_stage_result("extract", first)

    second = _make_stage_result("extract", total=10, success=8)
    batch_status_store.save_stage_result("extract", second)

    data = batch_status_store.load_batch_status()
    assert data["stages"]["extract"] == second
    assert data["stages"]["extract"]["total"] == 10


def test_clear_batch_status(status_path: Path):
    """clear_batch_status 应清空所有阶段。"""
    batch_status_store.save_stage_result("extract", _make_stage_result("extract"))
    batch_status_store.save_stage_result("translate", _make_stage_result("translate"))

    batch_status_store.clear_batch_status()

    data = batch_status_store.load_batch_status()
    assert data["stages"] == {}
    assert data["version"] == 1


def test_load_batch_status_corrupted_file_returns_empty(status_path: Path):
    """文件损坏时返回空结构。"""
    status_path.parent.mkdir(parents=True, exist_ok=True)
    status_path.write_text("not valid json {{{", encoding="utf-8")

    data = batch_status_store.load_batch_status()
    assert data == {"version": 1, "last_updated": "", "stages": {}}


def test_concurrent_writes_no_corruption(status_path: Path):
    """并发写入不应损坏文件。"""
    stages = ["extract", "translate", "embed"]
    threads = []
    errors = []

    def write_stage(stage: str):
        try:
            batch_status_store.save_stage_result(stage, _make_stage_result(stage))
        except Exception as e:
            errors.append(e)

    for stage in stages:
        t = threading.Thread(target=write_stage, args=(stage,))
        threads.append(t)
        t.start()

    for t in threads:
        t.join()

    assert not errors, f"并发写入出错: {errors}"

    data = batch_status_store.load_batch_status()
    assert set(data["stages"].keys()) == set(stages)


def test_stage_result_with_details(status_path: Path):
    """验证带详细 results 的阶段结果正确持久化。"""
    results = [
        {
            "leaf": "vol1/ch1",
            "leaf_name": "ch1",
            "success": True,
            "fallback_count": 3,
            "failed_count": 0,
        },
        {
            "leaf": "vol1/ch2",
            "leaf_name": "ch2",
            "success": False,
            "fallback_count": 1,
            "failed_count": 1,
            "error": "OCR 失败",
        },
    ]
    result = _make_stage_result("extract", total=2, success=1, results=results)
    batch_status_store.save_stage_result("extract", result)

    data = batch_status_store.load_batch_status()
    saved_results = data["stages"]["extract"]["results"]
    assert len(saved_results) == 2
    assert saved_results[0]["leaf_name"] == "ch1"
    assert saved_results[0]["fallback_count"] == 3
    assert saved_results[1]["success"] is False
    assert saved_results[1]["error"] == "OCR 失败"


def test_three_stages_cumulative_display(status_path: Path):
    """验证分3次批量执行后状态栏累积显示三个阶段。"""
    # 第一次：只执行 extract
    batch_status_store.save_stage_result("extract", _make_stage_result("extract", total=10, success=10))

    # 第二次：只执行 translate
    batch_status_store.save_stage_result("translate", _make_stage_result("translate", total=10, success=10))

    # 第三次：只执行 embed
    embed_results = [
        {"leaf": "vol1/ch1", "leaf_name": "ch1", "success": False,
         "fallback_count": 0, "failed_count": 2, "error": "嵌字失败"},
    ]
    batch_status_store.save_stage_result(
        "embed",
        _make_stage_result("embed", total=10, success=9, results=embed_results),
    )

    data = batch_status_store.load_batch_status()
    # 三个阶段都应存在
    assert "extract" in data["stages"]
    assert "translate" in data["stages"]
    assert "embed" in data["stages"]
    # embed 阶段保留失败详情
    assert data["stages"]["embed"]["success"] == 9
    assert len(data["stages"]["embed"]["results"]) == 1
