"""Keep the existing dependency graph from growing across package boundaries."""
import ast
import sys
from collections import defaultdict
from graphlib import CycleError, TopologicalSorter
from importlib.util import resolve_name
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "src" / "mcp_manager"
BASELINE = Path(__file__).with_name("import_boundaries.txt")
ENTRY = {"app", "cli", "server"}
CORE = {"about", "config", "cors", "database", "db_types", "diagnostics", "environment", "paging"}
PACKAGES = {
    "api", "bootstrap", "maintenance", "persistence", "protocol",
    "audit", "catalog", "core", "gateway", "identity", "jobs", "network", "operations",
    "proposals", "search", "storage", "upstream_oauth", "migrations",
    "mcp_oauth", "identity_providers",
}


def module_name(path):
    parts = path.relative_to(ROOT).with_suffix("").parts
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def dependencies(tree, package, modules):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [item.name for item in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = resolve_name("." * node.level + (node.module or ""), package)
            names = [f"{base}.{item.name}" for item in node.names]
        else:
            continue
        for name in names:
            if not name.startswith("mcp_manager."):
                continue
            target = name.removeprefix("mcp_manager.")
            while target and target not in modules:
                target = target.rpartition(".")[0]
            if target:
                yield target, node.lineno


def check_acyclic(graph, kind):
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as exc:
        chain = " -> ".join(exc.args[1])
        raise AssertionError(f"{kind} import cycle: {chain}") from exc


def test_cycle_detection_catches_indirect_imports():
    graph = {"a": {"b"}, "b": {"c"}, "c": {"a"}}
    with pytest.raises(AssertionError, match="module import cycle"):
        check_acyclic(graph, "module")
    graph["c"].clear()
    check_acyclic(graph, "module")


def test_import_boundaries():
    allowed = set()
    for line in BASELINE.read_text(encoding="utf-8").splitlines():
        source, targets = line.split(" -> ")
        allowed.update((source, target) for target in targets.split())

    paths = sorted(ROOT.rglob("*.py"))
    modules = {module_name(path) for path in paths}
    module_graph = defaultdict(set)
    package_graph = defaultdict(set)
    observed = {}
    for path in paths:
        source = module_name(path)
        domain = source.partition(".")[0]
        if path.parent == ROOT:
            assert not source or source in ENTRY | CORE, f"Assign {path} to a domain package"
        else:
            assert domain in PACKAGES, f"Document the new domain package for {path}"
        package = ".".join(("mcp_manager", *path.parent.relative_to(ROOT).parts))
        tree = ast.parse(path.read_bytes(), filename=str(path))
        if source != "gateway.runtime":
            for node in ast.walk(tree):
                if not isinstance(node, ast.Attribute):
                    continue
                if node.attr not in {"versions", "_versions", "credential_versions", "_credential_versions"}:
                    continue
                receiver = node.value
                if ((isinstance(receiver, ast.Name) and receiver.id == "runtime")
                        or (isinstance(receiver, ast.Attribute) and receiver.attr == "runtime")):
                    pytest.fail(f"{source}:{node.lineno}: use Runtime methods for version state")
        if domain == "core":
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    roots = {alias.name.partition(".")[0] for alias in node.names}
                elif isinstance(node, ast.ImportFrom):
                    roots = {"" if node.level else (node.module or "").partition(".")[0]}
                else:
                    continue
                assert roots <= sys.stdlib_module_names, (
                    f"{path.name}:{node.lineno}: shared definitions must use only the standard library"
                )
        for target, lineno in dependencies(tree, package, modules):
            target_domain = target.partition(".")[0]
            module_graph[source].add(target)
            if domain != target_domain:
                package_graph[domain].add(target_domain)
            if source not in ENTRY:
                assert target_domain not in ENTRY, f"{path}:{lineno}: cannot import {target}"
            if source in ENTRY or target in CORE or target_domain in {"core", domain}:
                continue
            observed[source, target] = f"{path.relative_to(ROOT)}:{lineno}"

    # Even an explicitly approved baseline update must never introduce a cycle.
    check_acyclic(module_graph, "module")
    check_acyclic(package_graph, "package")
    errors = [
        f"{observed[a, b]}: {a} -> {b} (remove the import or review the boundary)"
        for a, b in sorted(observed.keys() - allowed)
    ]
    errors.extend(f"Remove obsolete baseline edge: {a} -> {b}" for a, b in sorted(allowed - observed.keys()))
    assert not errors, "\n" + "\n".join(errors)
