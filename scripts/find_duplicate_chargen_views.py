"""Find duplicate methods across character-creation view classes and template pickers.

Run python scripts/find_duplicate_chargen_views.py [--output PATH] from the
repository root, or use an absolute script path from another directory.
The report reads source without importing Django. Exact groups ignore method
docstrings. Shape groups also ignore literal values and flag candidates for
review. Classes without their own methods contribute only to family totals.
"""

import argparse
import ast
import copy
import hashlib
import json
from collections import defaultdict
from importlib.util import resolve_name
from pathlib import Path

CHARGEN_ENTRIES = (
    "BasicsView",
    "CharacterCreationView",
    "TemplateSelectView",
    "TemplateSelectionForm",
)
CHARGEN_MIXINS = {
    "characters.views.core.chargen_mixins.ChargenStepMixin",
    "characters.views.core.chargen_mixins.ChargenProgressMixin",
}


class Normalize(ast.NodeTransformer):
    def __init__(self, literals=False):
        self.literals = literals

    def visit_FunctionDef(self, node):
        if (
            node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
            and isinstance(node.body[0].value.value, str)
        ):
            node.body.pop(0)
        return self.generic_visit(node)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Constant(self, node):
        if self.literals:
            return ast.Constant(value=type(node.value).__name__)
        return node


def fingerprint(methods, *, literals=False):
    tree = ast.Module(body=copy.deepcopy(methods), type_ignores=[])
    normalized = ast.dump(Normalize(literals).visit(tree), include_attributes=False)
    return hashlib.sha256(normalized.encode()).hexdigest()[:16]


def read_classes(root):
    for path in sorted((root / "characters/views").rglob("*.py")):
        module = ".".join(path.relative_to(root).with_suffix("").parts)
        package = module.rpartition(".")[0]
        if path.name == "__init__.py":
            module = package
        bindings = {}
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.ImportFrom):
                source = resolve_name("." * node.level + (node.module or ""), package)
                bindings.update(
                    (alias.asname or alias.name, f"{source}.{alias.name}") for alias in node.names
                )
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    name = alias.name.partition(".")[0]
                    bindings[alias.asname or name] = alias.name if alias.asname else name
            elif isinstance(node, ast.ClassDef):
                class_path = f"{module}.{node.name}"
                bases = {resolve_base(base, bindings) for base in node.bases}
                yield class_path, node, bases
                bindings[node.name] = class_path


def resolve_base(base, bindings):
    name, dot, attribute = ast.unparse(base).partition(".")
    return f"{bindings.get(name, name)}{dot}{attribute}"


def chargen_class_paths(classes):
    # Entry points and chargen ancestry delimit the report. Ordinary create,
    # detail and update views do not become steps merely by sharing a model prefix.
    paths = CHARGEN_MIXINS | {
        class_path for class_path, node, _ in classes if node.name.endswith(CHARGEN_ENTRIES)
    }
    while True:
        added = {class_path for class_path, _, bases in classes if bases & paths} - paths
        if not added:
            return paths
        paths.update(added)


def step_family(name, model_prefixes):
    if name.endswith("CharacterCreationView"):
        return "CreationView"
    for suffix in ("TemplateSelectView", "TemplateSelectionForm"):
        if name.endswith(suffix):
            return suffix
    for prefix in model_prefixes:
        if name.startswith(prefix):
            family = name[len(prefix) :]
            if family[:1].isupper():
                return family
    return name


def duplicate_report(root):
    classes = []
    groups = {kind: defaultdict(list) for kind in ("exact", "shape")}
    definitions = list(read_classes(root))
    chargen_paths = chargen_class_paths(definitions)
    model_prefixes = sorted(
        {"Character"}  # Shared step implementations use the generic model name.
        | {
            node.name.removesuffix("BasicsView")
            for _, node, _ in definitions
            if node.name.endswith("BasicsView")
        },
        key=lambda prefix: (-len(prefix), prefix),
    )
    for class_path, node, _ in definitions:
        if class_path not in chargen_paths or node.name.endswith("Mixin"):
            continue
        methods = [n for n in node.body if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)]
        entry = {
            "class": class_path,
            "family": step_family(node.name, model_prefixes),
            "bases": [ast.unparse(base) for base in node.bases],
            "lines": node.end_lineno - node.lineno + 1,
            "methods": [n.name for n in methods],
            "configuration": [
                ast.unparse(n) for n in node.body if isinstance(n, ast.Assign | ast.AnnAssign)
            ],
            "configuration_only": not methods,
        }
        for kind in groups:
            entry[kind] = fingerprint(methods, literals=kind == "shape") if methods else None
            if methods:
                groups[kind][entry[kind]].append(class_path)
        classes.append(entry)
    families = {}
    for family in sorted({entry["family"] for entry in classes}):
        entries = [entry for entry in classes if entry["family"] == family]
        families[family] = {
            "classes": len(entries),
            "own_implementations": sum(not e["configuration_only"] for e in entries),
            "lines": sum(e["lines"] for e in entries),
        }
    return {
        "note": "Own-method comparison only; shape groups ignore literal values and require semantic review.",
        "families": families,
        "duplicate_groups": {
            kind: [v for _, v in sorted(group.items()) if len(v) > 1]
            for kind, group in groups.items()
        },
        "classes": classes,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = json.dumps(duplicate_report(Path(__file__).resolve().parents[1]), indent=2) + "\n"
    if args.output:
        args.output.write_text(result, encoding="utf-8")
    else:
        print(result, end="")
