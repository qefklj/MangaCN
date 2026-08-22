"""项目列表查询服务测试。

V2.5.6：索引为空时列表页单次遍历的结果应持久化到 index.db，
第二次调用直接命中索引，项目集保持不变。
"""
from __future__ import annotations

from manga_translator.storage.project_index_store import query_project_index
from manga_translator.web.services.project_query_service import list_projects


class _TaskStatus:
    status = "idle"


class _TaskManager:
    def get_status(self, leaf):
        return _TaskStatus()


def _leaf_paths(projects) -> set[str]:
    return {p["leaf"] for p in projects}


def test_view2_5_6_list_persists_index_and_hits_on_second_call(test_root):
    """首次扫描后持久化索引，再次调用命中索引且项目集不变。"""
    root_str = str(test_root).replace("\\", "/")

    projects1, _ = list_projects(test_root, _TaskManager())
    assert _leaf_paths(projects1) == {"ch1", "ch2"}

    # 单次遍历结果已写入磁盘索引
    rows = query_project_index(root_str)
    assert {r["leaf_path"] for r in rows} == {"ch1", "ch2"}
    ch2 = next(r for r in rows if r["leaf_path"] == "ch2")
    assert ch2["image_count"] == 2  # 无 project.json，取实时扫描图片数

    # 第二次调用仍返回相同项目集（命中索引 / 缓存）
    projects2, _ = list_projects(test_root, _TaskManager())
    assert _leaf_paths(projects2) == {"ch1", "ch2"}