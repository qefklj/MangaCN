"""文件系统浏览 API 测试（SubTask 4.1）。

覆盖 spec enhance-web-workbench-standalone 的 Task 1.5：
- GET /api/fs/list?path=<dir>：列目录，含 404/400/403 错误码与排序规则
- GET /api/fs/roots：列系统根（Windows 盘符 / POSIX `/`）

测试要点：
- 目录在前 + 名称升序（不区分大小写）
- 隐藏文件（. 开头）跳过
- 含 .. 的路径被 resolve() 规范化
- Windows/POSIX 跨平台兼容
"""
from __future__ import annotations

import sys


def test_list_directory_returns_entries(client, tmp_path):
    """GET /api/fs/list 返回正确 entries：目录在前 + 名称升序 + 隐藏文件跳过。"""
    # 使用 tmp_path 的子目录，避免 test_root fixture 创建的 library 目录干扰
    test_dir = tmp_path / "fs_test_dir"
    test_dir.mkdir()
    # 构造目录结构：含子目录、文件、隐藏项
    (test_dir / "zzz_dir").mkdir()
    (test_dir / "aaa_dir").mkdir()
    (test_dir / "zzz_file.txt").write_text("z")
    (test_dir / "aaa_file.txt").write_text("a")
    (test_dir / ".hidden_file").write_text("hidden")
    (test_dir / ".hidden_dir").mkdir()

    resp = client.get("/api/fs/list", params={"path": str(test_dir)})
    assert resp.status_code == 200
    data = resp.json()

    # current 应为规范化后的路径
    assert data["current"] == str(test_dir.resolve())
    # parent 应为 test_dir 的父目录
    assert data["parent"] == str(test_dir.parent.resolve())

    names = [e["name"] for e in data["entries"]]
    # 目录在前 + 名称升序：aaa_dir, zzz_dir, aaa_file.txt, zzz_file.txt
    assert names == ["aaa_dir", "zzz_dir", "aaa_file.txt", "zzz_file.txt"]

    # 隐藏文件/目录不应出现
    assert ".hidden_file" not in names
    assert ".hidden_dir" not in names

    # 验证 is_dir 字段
    by_name = {e["name"]: e for e in data["entries"]}
    assert by_name["aaa_dir"]["is_dir"] is True
    assert by_name["aaa_file.txt"]["is_dir"] is False
    # 可访问性字段应存在
    assert "is_accessible" in by_name["aaa_dir"]


def test_list_roots_returns_os_roots(client):
    """GET /api/fs/roots 返回非空列表，Windows 含 C: 盘符，POSIX 含 / 根。"""
    resp = client.get("/api/fs/roots")
    assert resp.status_code == 200
    data = resp.json()

    roots = data["roots"]
    assert len(roots) > 0

    if sys.platform.startswith("win"):
        # Windows 至少返回 C: 盘符
        names = [r["name"] for r in roots]
        assert "C:" in names
        # 所有根应为目录
        for r in roots:
            assert r["is_dir"] is True
    else:
        # POSIX 返回单一 / 根
        assert len(roots) == 1
        assert roots[0]["name"] == "/"
        assert roots[0]["path"] == "/"
        assert roots[0]["is_dir"] is True


def test_list_nonexistent_returns_404(client, tmp_path):
    """GET 不存在路径返回 404。"""
    nonexistent = tmp_path / "does_not_exist"
    resp = client.get("/api/fs/list", params={"path": str(nonexistent)})
    assert resp.status_code == 404


def test_list_path_normalization(client, tmp_path):
    """GET 含 .. 的路径被 resolve() 规范化后正常列出。"""
    target = tmp_path / "target"
    target.mkdir()
    (target / "subdir").mkdir()
    (target / "file.txt").write_text("hello")

    # 构造含 .. 的路径：tmp_path/nonexistent/../target
    # resolve() 后等价于 tmp_path/target（nonexistent 无需存在，.. 为词法规范化）
    raw_path = str(tmp_path / "nonexistent" / ".." / "target")
    resp = client.get("/api/fs/list", params={"path": raw_path})
    assert resp.status_code == 200
    data = resp.json()

    # current 应为规范化后的真实路径
    assert data["current"] == str(target.resolve())
    names = [e["name"] for e in data["entries"]]
    assert "subdir" in names
    assert "file.txt" in names


def test_list_not_a_directory_returns_400(client, tmp_path):
    """GET 传文件路径（非目录）返回 400。"""
    file_path = tmp_path / "a_file.txt"
    file_path.write_text("not a dir")

    resp = client.get("/api/fs/list", params={"path": str(file_path)})
    assert resp.status_code == 400


def test_list_hidden_files_skipped(client, tmp_path):
    """GET /api/fs/list 跳过 . 开头的隐藏文件与目录。"""
    # 使用子目录避免 test_root fixture 创建的 library 目录干扰
    test_dir = tmp_path / "hidden_test_dir"
    test_dir.mkdir()
    (test_dir / "visible_dir").mkdir()
    (test_dir / "visible_file.txt").write_text("v")
    (test_dir / ".secret").write_text("secret")
    (test_dir / ".git").mkdir()

    resp = client.get("/api/fs/list", params={"path": str(test_dir)})
    assert resp.status_code == 200
    names = [e["name"] for e in resp.json()["entries"]]
    assert "visible_dir" in names
    assert "visible_file.txt" in names
    assert ".secret" not in names
    assert ".git" not in names
