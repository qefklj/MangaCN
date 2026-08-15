"""架构分层守卫：扫描 AST 断言各层不违反依赖方向。

2.3.15 L4：首次引入，用于在 CI 中自动检测分层违规。

依赖方向（AGENTS.md）：
    web → pipeline → core → models
    pipeline / cli / web → infrastructure
    storage 不反向依赖 web
    infrastructure 不反向依赖 core / pipeline / web
    vendored 目录豁免一切规则

本测试用 ast 解析包内所有 .py，收集 import（含函数级），断言不违反 FORBIDDEN。
对 ``if TYPE_CHECKING:`` 块内的 import 放宽但打印警告清单，作为后续清偿线索。
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

# 包根目录（manga_translator/）
_PACKAGE_ROOT = Path(__file__).resolve().parent.parent / "manga_translator"

# 豁免目录（vendored 豁免一切规则）
_EXEMPT_DIRS = {"vendored"}

# 已知违规豁免（L4 规范只清零 A1/A2，其余留待后续 spec 清偿）
# 格式：相对 manga_translator/ 的路径
_KNOWN_VIOLATIONS: set[str] = {
    "core/engine_registry.py",  # 装配点，需从 infrastructure 创建引擎实例（待 M5 治理）
    "core/text_renderer.py",    # 依赖 storage.mask_store.load_mask（待后续 spec 拆分）
}

# 分层映射：层 → 该层禁止导入的模块前缀
# 注意：只检查 ``manga_translator.<layer>`` 包内的 .py 文件
_FORBIDDEN: dict[str, set[str]] = {
    "manga_translator.models": {
        "manga_translator.core",
        "manga_translator.storage",
        "manga_translator.infrastructure",
        "manga_translator.web",
        "manga_translator.pipeline",
        "manga_translator.cli",
    },
    "manga_translator.core": {
        "manga_translator.storage",
        "manga_translator.infrastructure",
        "manga_translator.web",
        "manga_translator.pipeline",
        "manga_translator.cli",
    },
    "manga_translator.infrastructure": {
        "manga_translator.core",
        "manga_translator.pipeline",
        "manga_translator.web",
        "manga_translator.cli",
        "manga_translator.models",
    },
    "manga_translator.storage": {
        "manga_translator.web",
        "manga_translator.pipeline",
        "manga_translator.cli",
    },
    "manga_translator.cli": {
        "manga_translator.web",
    },
    "manga_translator.pipeline": {
        "manga_translator.web",
        "manga_translator.cli",
    },
    "manga_translator.web": set(),  # web 可以依赖任何层
}


def _get_layer(module_name: str) -> str | None:
    """从模块名推断所在层。

    ``manga_translator.core.xxx`` → ``manga_translator.core``
    ``manga_translator.storage.xxx`` → ``manga_translator.storage``
    不在分层映射中的返回 None（如 ``manga_translator.config`` 属于顶层，不检查）。
    """
    parts = module_name.split(".")
    if len(parts) >= 2 and parts[0] == "manga_translator":
        layer = "manga_translator." + parts[1]
        if layer in _FORBIDDEN:
            return layer
    return None


def _is_exempt(file_path: Path) -> bool:
    """检查文件是否在豁免目录下。"""
    for part in file_path.relative_to(_PACKAGE_ROOT).parts:
        if part in _EXEMPT_DIRS:
            return True
    return False


def _collect_imports(
    tree: ast.AST,
) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """收集 AST 中的 import 语句。

    Returns:
        ``(normal_imports, type_checking_imports)``
        每个元素为 ``(lineno, module_name)`` 列表。
    """
    normal: list[tuple[int, str]] = []
    type_checking: list[tuple[int, str]] = []

    for node in ast.walk(tree):
        # 普通 import
        if isinstance(node, ast.Import):
            for alias in node.names:
                module = alias.name.split(".")[0]
                if _is_manga_translator_module(module):
                    normal.append((node.lineno, alias.name))

        # from ... import ...
        elif isinstance(node, ast.ImportFrom):
            if node.module is None:
                continue
            module = node.module.split(".")[0]
            if _is_manga_translator_module(module):
                normal.append((node.lineno, node.module))

        # 函数级 import（ast.Call to __import__ 或 importlib 不处理，仅处理 ast.Import
        # 在函数体内的，因为 ast.walk 已遍历所有节点，上面的 ast.Import 已覆盖）

    return normal, type_checking


def _is_manga_translator_module(module: str) -> bool:
    """检查模块是否是 manga_translator 的子模块。"""
    return module == "manga_translator" or module.startswith("manga_translator.")


def _handle_type_checking_imports(tree: ast.AST) -> list[tuple[int, str]]:
    """提取 ``if TYPE_CHECKING:`` 块内的 import，返回 ``(lineno, module)`` 列表。"""
    imports: list[tuple[int, str]] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.If):
            # 检查条件是否是 TYPE_CHECKING
            if (
                isinstance(node.test, ast.Name)
                and node.test.id == "TYPE_CHECKING"
            ):
                for child in ast.walk(node):
                    if isinstance(child, ast.Import):
                        for alias in child.names:
                            if _is_manga_translator_module(alias.name):
                                imports.append((child.lineno, alias.name))
                    elif isinstance(child, ast.ImportFrom):
                        if child.module and _is_manga_translator_module(child.module):
                            imports.append((child.lineno, child.module))

    return imports


def _get_python_files(root: Path) -> list[Path]:
    """递归收集所有 .py 文件（排除豁免目录）。"""
    files: list[Path] = []
    for f in sorted(root.rglob("*.py")):
        if not _is_exempt(f):
            files.append(f)
    return files


# 打印豁免层级导入的警告清单
_type_checking_warnings: list[str] = []


# ---- 测试用例 ----

# 为每个 .py 文件生成一个测试用例
@pytest.mark.parametrize(
    "file_path",
    _get_python_files(_PACKAGE_ROOT),
    ids=lambda p: str(p.relative_to(_PACKAGE_ROOT)),
)
def test_layering_violations(file_path: Path):
    """断言单个文件不违反分层规则。"""
    # 计算该文件所属层
    rel_path = file_path.relative_to(_PACKAGE_ROOT)
    module_name = "manga_translator." + str(rel_path.with_suffix("")).replace(
        "/", "."
    ).replace("\\", ".")
    layer = _get_layer(module_name)

    # 已知违规豁免（L4 规范只清零 A1/A2，其余留待后续 spec 清偿）
    if str(rel_path) in _KNOWN_VIOLATIONS:
        pytest.skip(f"{rel_path} 为已知遗留违规，本次不检测")

    if layer is None:
        pytest.skip(f"{module_name} 不在分层映射中，跳过")

    forbidden = _FORBIDDEN[layer]
    if not forbidden:
        pytest.skip(f"{layer} 层无禁止导入项，跳过")

    # 解析 AST
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            tree = ast.parse(f.read(), filename=str(file_path))
    except SyntaxError as e:
        pytest.fail(f"语法错误: {e}")

    violations: list[str] = []

    # 检查普通 import
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _is_manga_translator_module(alias.name):
                    # 检查是否在 TYPE_CHECKING 块内
                    if _is_in_type_checking(node, tree):
                        continue
                    for forbidden_prefix in forbidden:
                        if alias.name == forbidden_prefix or alias.name.startswith(forbidden_prefix + "."):
                            msg = f"L{node.lineno}: {alias.name} → 违反 {layer} 禁止导入 {forbidden_prefix}"
                            violations.append(msg)
                            break
        elif isinstance(node, ast.ImportFrom):
            if node.module is None:
                continue
            if _is_manga_translator_module(node.module):
                if _is_in_type_checking(node, tree):
                    continue
                for forbidden_prefix in forbidden:
                    if node.module == forbidden_prefix or node.module.startswith(forbidden_prefix + "."):
                        msg = f"L{node.lineno}: {node.module} → 违反 {layer} 禁止导入 {forbidden_prefix}"
                        violations.append(msg)
                        break

    if violations:
        pytest.fail(
            f"{rel_path} 存在分层违规:\n" + "\n".join(violations)
        )


def _is_in_type_checking(node: ast.AST, tree: ast.AST) -> bool:
    """检查节点是否在 ``if TYPE_CHECKING:`` 块内。"""
    for parent in ast.walk(tree):
        if isinstance(parent, ast.If):
            if (
                isinstance(parent.test, ast.Name)
                and parent.test.id == "TYPE_CHECKING"
            ):
                # 检查节点是否在这个 if 块内
                if (
                    node.lineno >= parent.lineno
                    and node.end_lineno is not None
                    and parent.end_lineno is not None
                    and node.end_lineno <= parent.end_lineno
                ):
                    # 排除嵌套 if 中的节点
                    for child in parent.body:
                        if isinstance(child, ast.If) and child is not node:
                            if (
                                node.lineno >= child.lineno
                                and node.end_lineno is not None
                                and child.end_lineno is not None
                                and node.end_lineno <= child.end_lineno
                            ):
                                return False
                    return True
    return False


def test_type_checking_imports_report():
    """收集所有 TYPE_CHECKING 块内的跨层导入并打印警告（不失败）。"""
    global _type_checking_warnings

    type_checking_imports: list[tuple[Path, int, str, str]] = []

    for file_path in _get_python_files(_PACKAGE_ROOT):
        rel_path = file_path.relative_to(_PACKAGE_ROOT)
        module_name = "manga_translator." + str(rel_path.with_suffix("")).replace(
            "/", "."
        ).replace("\\", ".")
        layer = _get_layer(module_name)
        if layer is None:
            continue

        forbidden = _FORBIDDEN[layer]
        if not forbidden:
            continue

        try:
            with open(file_path, "r", encoding="utf-8") as f:
                tree = ast.parse(f.read(), filename=str(file_path))
        except SyntaxError:
            continue

        # 提取 TYPE_CHECKING 块内的 import
        tc_imports = _handle_type_checking_imports(tree)
        for lineno, mod in tc_imports:
            for forbidden_prefix in forbidden:
                if mod == forbidden_prefix or mod.startswith(forbidden_prefix + "."):
                    type_checking_imports.append(
                        (rel_path, lineno, mod, forbidden_prefix)
                    )

    if type_checking_imports:
        warnings_str = "\n".join(
            f"  {path}:L{lineno} 导入 {mod}（{layer} → {fbd}，TYPE_CHECKING 豁免）"
            for path, lineno, mod, fbd in type_checking_imports
        )
        _type_checking_warnings = [warnings_str]
        print(f"⚠ TYPE_CHECKING 块内的跨层导入（建议后续清偿）:\n{warnings_str}")
    else:
        print("✓ 无 TYPE_CHECKING 块内的跨层导入")


def test_vendored_exemption():
    """验证 vendored 目录下的文件被豁免（不检查）。"""
    vendored_dir = _PACKAGE_ROOT / "infrastructure" / "vendored"
    if not vendored_dir.exists():
        pytest.skip("vendored 目录不存在")
    vendored_files = list(vendored_dir.rglob("*.py"))
    for f in vendored_files:
        assert _is_exempt(f), f"{f} 应被豁免"