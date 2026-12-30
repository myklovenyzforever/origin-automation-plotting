"""Check Origin scripts and serialized plot specs without running Origin."""

import argparse
import ast
import json
import tokenize
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path

_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_SCOPES = (*_FUNCTIONS, ast.ClassDef, ast.Lambda)
_AXIS_SETTINGS = {"y.IndivScale", "y.showAxes", "y2.showAxes"}


def _scope_nodes(nodes: Iterable[ast.AST]) -> Iterator[ast.AST]:
    for node in nodes:
        yield node
        if not isinstance(node, _SCOPES):
            yield from _scope_nodes(ast.iter_child_nodes(node))


def _origin_method(node: ast.AST, origin_names: set[str]) -> str | None:
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        receiver = node.func.value
        if isinstance(receiver, ast.Name) and receiver.id in origin_names:
            return node.func.attr
    return None


def _has_template_argument(call: ast.Call) -> bool:
    arguments = [*call.args[:1], *(kw.value for kw in call.keywords if kw.arg in {
        "file", "filename", "path"
    })]
    return any(
        (isinstance(node, ast.Name) and node.id == "TEMPLATE")
        or (isinstance(node, ast.Attribute) and node.attr == "TEMPLATE")
        or (isinstance(node, ast.Constant) and isinstance(node.value, str)
            and node.value.casefold().endswith("2.6.opju"))
        for argument in arguments
        for node in ast.walk(argument)
    )


def _uses_pyorigin(node: ast.AST) -> bool:
    if isinstance(node, ast.Name):
        return node.id == "PyOrigin"
    if isinstance(node, ast.Attribute):
        return node.attr == "PyOrigin"
    if isinstance(node, ast.ImportFrom):
        return "PyOrigin" in (node.module or "").split(".")
    if isinstance(node, ast.alias):
        return "PyOrigin" in node.name.split(".")
    if isinstance(node, ast.Call) and node.args:
        method = node.func
        if ((isinstance(method, ast.Name) and method.id in {"__import__", "import_module"})
                or (isinstance(method, ast.Attribute) and method.attr == "import_module")):
            name = node.args[0]
            return isinstance(name, ast.Constant) and isinstance(name.value, str) and (
                "PyOrigin" in name.value.split(".")
            )
    return False


def _property_name(node: ast.expr) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _property_name(node.left) + _property_name(node.right)
    if isinstance(node, ast.JoinedStr) and node.values:
        return _property_name(node.values[-1])
    return ""


def _settings(node: ast.AST) -> Iterator[tuple[ast.expr | None, str, ast.expr]]:
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        if node.func.attr in {"set_int", "set_float", "set_str"} and len(node.args) >= 2:
            yield node.func.value, _property_name(node.args[0]).lstrip("."), node.args[1]
    elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            if isinstance(target, ast.Attribute):
                receiver, name = target.value, target.attr
                if isinstance(receiver, ast.Attribute) and receiver.attr in {"y", "y2"}:
                    receiver, name = receiver.value, f"{receiver.attr}.{name}"
                yield receiver, name, node.value
    elif isinstance(node, ast.Dict):
        # Axis options can be passed to a setter by iterating over a property dictionary.
        for key, value in zip(node.keys, node.values):
            if key is not None:
                yield None, _property_name(key), value


def _number(value: ast.expr) -> int | float | None:
    if isinstance(value, ast.Constant) and isinstance(value.value, (int, float)):
        return value.value
    return None


def _dual_axis_errors(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[tuple[int, str]]:
    layers: dict[str, dict[str, list[ast.expr]]] = {}
    for node in _scope_nodes(function.body):
        for receiver, prop, value in _settings(node):
            if receiver is not None and prop in _AXIS_SETTINGS:
                layers.setdefault(ast.unparse(receiver), {}).setdefault(prop, []).append(value)

    for layer, settings in layers.items():
        enabling = next((value for value in settings.get("y.IndivScale", ())
                         if _number(value) == 1), None)
        if enabling is None:
            continue
        for prop in ("y.showAxes", "y2.showAxes"):
            if {_number(value) for value in settings.get(prop, ())} != {3}:
                yield enabling.lineno, (
                    f"{function.name}: y.IndivScale=1 requires {prop}=3 on {layer}"
                )


def _finalizers(nodes: Iterable[ast.AST], origin_names: set[str]) -> Iterator[ast.Try | ast.TryStar]:
    for node in nodes:
        if isinstance(node, (ast.Try, ast.TryStar)) and any(
            _origin_method(child, origin_names) == "exit"
            for child in _scope_nodes(node.finalbody)
        ):
            yield node


def _called_functions(nodes: Iterable[ast.AST]) -> set[str]:
    return {node.func.id for node in nodes
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}


def _session_errors(tree: ast.Module, origin_names: set[str]) -> Iterator[tuple[int, str]]:
    module_nodes = list(_scope_nodes(tree.body))
    module_finalizers = list(_finalizers(module_nodes, origin_names))
    finalized_runners: set[str] = set()
    for handler in module_finalizers:
        finalized_runners.update(_called_functions(
            _scope_nodes([*handler.body, *handler.handlers, *handler.orelse])
        ))

    runner_names = {"main", "_main"} | _called_functions(module_nodes)
    for scope in [tree, *(node for node in module_nodes
                          if isinstance(node, _FUNCTIONS) and node.name in runner_names)]:
        nodes = module_nodes if scope is tree else list(_scope_nodes(scope.body))
        session = next((node for node in nodes
                        if _origin_method(node, origin_names) in {"set_show", "save"}), None)
        if session is None:
            continue
        if scope is tree:
            has_cleanup = bool(module_finalizers)
        else:
            has_cleanup = scope.name in finalized_runners or any(_finalizers(nodes, origin_names))
        if not has_cleanup:
            yield session.lineno, "An Origin session requires op.exit() in a finally handler"


def lint_origin_script(path: Path) -> list[str]:
    try:
        with tokenize.open(path) as source:
            tree = ast.parse(source.read(), filename=str(path))
    except (OSError, SyntaxError, UnicodeError) as error:
        return [f"{path}: {error}"]

    nodes = list(ast.walk(tree))
    origin_names = {"op"} | {node.asname or node.name for node in nodes
                             if isinstance(node, ast.alias) and node.name == "originpro"}
    findings = list(_session_errors(tree, origin_names))
    for node in nodes:
        if _uses_pyorigin(node):
            findings.append((node.lineno, "PyOrigin is forbidden"))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            method = _origin_method(node, origin_names)
            if method == "attach" or node.func.attr == "Attach":
                findings.append((node.lineno, "Attaching to an existing Origin session is forbidden"))
            if method == "open" and _has_template_argument(node) and not any(
                kw.arg == "readonly" and isinstance(kw.value, ast.Constant) and kw.value.value is True
                for kw in node.keywords
            ):
                findings.append((node.lineno, "Open Origin templates with readonly=True"))

        for _, prop, value in _settings(node):
            if prop.split(".")[-1] == "font" and _number(value) in {435, 479}:
                findings.append((value.lineno, "Resolve fonts by name instead of indices 435 or 479"))
            if prop.split(".")[-1] == "numFormat" and _number(value) != 1:
                findings.append((value.lineno, "Axis label numFormat must be 1 (Decimal 1000)"))

        if isinstance(node, _FUNCTIONS):
            findings.extend(_dual_axis_errors(node))

    return [f"{path}:{line}: {message}" for line, message in sorted(set(findings))]


def lint_plot_spec_json(spec_path: Path) -> list[str]:
    try:
        spec = json.loads(spec_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        return [f"{spec_path}: could not read plot spec JSON: {error}"]

    panels = spec.get("panels") if isinstance(spec, dict) else None
    if not isinstance(panels, list):
        return [f"{spec_path}: panels must be an array"]

    errors: list[str] = []
    for number, panel in enumerate(panels, start=1):
        location = f"{spec_path}: panel {number}"
        if not isinstance(panel, dict):
            errors.append(f"{location}: expected an object")
            continue
        for axis in ("left_axis_title", "right_axis_title"):
            title = panel.get(axis)
            if not isinstance(title, str):
                continue
            if "kWh" in title:
                errors.append(f"{location}: {axis} contains bare kWh")
            if "·" in title.replace(r"\f:Times New Roman(·)", ""):
                errors.append(f"{location}: {axis} contains an unwrapped ·")

        legend = panel.get("legend")
        if not isinstance(legend, dict):
            errors.append(f"{location}: legend must be an object")
            continue
        if legend.get("placement") != "outside_top":
            errors.append(f"{location}: legend placement must be outside_top")
        try:
            above_frame = float(legend["y"]) > float(legend["ylim_top"])
        except (KeyError, OverflowError, TypeError, ValueError):
            above_frame = False
        if not above_frame:
            errors.append(f"{location}: legend y must be greater than ylim_top")

        xlim = panel.get("xlim")
        has_panel_xlim = isinstance(xlim, list) and bool(xlim)
        if legend.get("avoids_panel_tag") is False:
            errors.append(f"{location}: legend must avoid the panel tag")
        elif "xlim_left" in legend or has_panel_xlim or "avoids_panel_tag" in legend:
            xlim_left = legend.get("xlim_left", xlim[0] if has_panel_xlim else -1e9)
            try:
                clears_tag = float(legend["x"]) > float(xlim_left)
            except (KeyError, OverflowError, TypeError, ValueError):
                clears_tag = False
            if not clears_tag:
                errors.append(f"{location}: legend x must be greater than xlim_left to avoid the panel tag")
    return errors


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", type=Path, nargs="+",
                        help="Python scripts, plot spec JSON files, or script directories")
    args = parser.parse_args(argv)
    errors: list[str] = []
    for path in args.paths:
        if path.is_dir():
            for script in sorted(path.rglob("*.py")):
                errors.extend(lint_origin_script(script))
        elif path.is_file():
            lint = lint_plot_spec_json if path.suffix.casefold() == ".json" else lint_origin_script
            errors.extend(lint(path))
        else:
            errors.append(f"{path}: path does not exist")
    for error in errors:
        print(error)
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
