"""Optional TestScope 0.5 adapter. Only narrow daily when the map can justify it."""
from importlib.metadata import version

import pytest


def normalize_mapping(mapping):
    # TestScope 0.5 records Windows dependencies with os.sep but snapshots use Git paths.
    # Preserve dependency indices and function names when normalizing.
    def normalize(dep):
        key, sep, tail = dep.partition("::")
        return key.replace("\\", "/") + sep + tail if key.startswith(("f:", "r:", "d:")) else dep

    return {**mapping, "deps": [normalize(d) for d in mapping["deps"]]}


def build_plan(impact, known, failed, route):
    changed = [p.replace("\\", "/") for p in impact.changed]
    if impact.full or not known:
        return None
    routed = route(changed)
    if routed is None or any(p.replace("\\", "/").endswith(".py") for p in impact.unobserved):
        return None
    # JS and CSS execute outside Python. Keep the whole UI domain in that case.
    domains = ["ui"] if any(p.startswith("src/mcp_manager/static/") for p in changed) else []
    include = set(failed)
    include.update(n for n in known if impact.wants(n, True))
    if any(p.startswith("src/") and p.endswith(".py") for p in changed) and not impact.tests:
        return None
    return {
        "known": list(known), "include": sorted(include),
        "domains": domains, "files": sorted(routed[1]),
    }


def prepare(config, route):
    try:
        if version("testscope") != "0.5.0":
            raise pytest.UsageError("Use uv run --with testscope==0.5.0 pytest --suite smart")
        from testscope import selection
    except ImportError as exc:
        raise pytest.UsageError("Use uv run --with testscope==0.5.0 pytest --suite smart") from exc

    root = str(config.rootpath)
    try:
        mapping = selection.load_map(root)
        if not mapping:
            return None
        mapping = normalize_mapping(mapping)
        return build_plan(
            selection.compute(root, mapping), mapping["tests"],
            config.cache.get("cache/lastfailed", {}), route,
        )
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, SyntaxError):
        # Stale, incomplete or unreadable dependency data cannot justify exclusions.
        return None


def selected(plan, node, domains, protected):
    return (plan is None or protected or node not in plan["known"] or node in plan["include"]
            or node.split("::", 1)[0].removeprefix("tests/") in plan["files"]
            or bool(domains.intersection(plan["domains"])))
