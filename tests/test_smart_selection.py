"""Guard the union of TestScope results and mandatory MMG checks."""
from types import SimpleNamespace


def test_smart_keeps_new_failed_impacted_and_browser_tests():
    from smart_selection import build_plan, selected

    known = ["tests/example.py::" + name for name in ("changed", "failed", "other", "ui")]
    impact = SimpleNamespace(full=False, unobserved=[], changed=["src/mcp_manager/static/app.js"],
                             wants=lambda node, known: node.endswith("changed"))
    plan = build_plan(impact, known, [known[1]], lambda paths: ({"ui"}, set()))
    assert [selected(plan, k, set(), False) for k in known] == [True, True, False, False]
    assert selected(plan, known[-1], {"ui"}, False)
    assert selected(plan, known[-1], set(), True)
    assert selected(plan, "tests/new.py::test_new", set(), False)


def test_smart_falls_back_for_foundations_and_unobserved_code():
    from smart_selection import build_plan
    from suite_policy import affected_selection

    impact = SimpleNamespace(full=False, unobserved=[], changed=["src/mcp_manager/identity/access.py"])
    assert build_plan(impact, ["test"], [], affected_selection) is None
    impact.changed = impact.unobserved = ["src/mcp_manager/catalog/catalog_store.py"]
    assert build_plan(impact, ["test"], [], affected_selection) is None
    impact.changed = ["src/mcp_manager/mcp_oauth/tokens.py"]
    impact.unobserved = []
    assert build_plan(impact, ["test"], [], affected_selection) is None


def test_windows_dependency_keys_match_git_paths():
    from smart_selection import normalize_mapping

    raw = [r"f:src\catalog\imports.py::deduplicate", r"r:tests\data.json", r"d:src\static", "p:httpx"]
    assert normalize_mapping({"deps": raw})["deps"] == [
        "f:src/catalog/imports.py::deduplicate", "r:tests/data.json", "d:src/static", "p:httpx"
    ]
