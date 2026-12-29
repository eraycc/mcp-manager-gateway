import re
from pathlib import Path

from mcp_manager.config import PACKAGE_ROOT

ROOT = Path(__file__).parents[2]


def test_installed_package_contains_console_and_migrations():
    for name in (
        "index.html", "app.js", "styles.css", "favicon.ico", "assets/logo.svg",
        "core/dom.js", "core/json-worker.js",
        "shell/routes.js", "shell/layout.js", "shell/layout.css", "features/dashboard.js",
        "features/services/editor.js", "features/services/importer.js",
    ):
        assert (PACKAGE_ROOT / "static" / name).is_file(), name
    assert (PACKAGE_ROOT / "migrations" / "env.py").is_file()
    assert list((PACKAGE_ROOT / "migrations" / "versions").glob("*.py"))


def test_console_module_dependencies():
    """Follow local ES imports, worker URLs and CSS imports from both entry points."""
    root = (PACKAGE_ROOT / "static").resolve()
    imports = re.compile(r"""(?:from\s+|new URL\(|@import\s+url\()['"](\.[^'"]+\.(?:css|js))['"]""")
    visited = set()

    def walk(path, chain):
        assert path.is_relative_to(root) and path.is_file(), path
        assert path not in chain, [item.relative_to(root) for item in (*chain, path)]
        if path in visited:
            return
        visited.add(path)
        for specifier in imports.findall(path.read_text(encoding="utf-8")):
            dependency = (path.parent / specifier).resolve()
            if path.is_relative_to(root / "core"):
                assert dependency.is_relative_to(root / "core"), (path, dependency)
            walk(dependency, (*chain, path))

    for entry in ("app.js", "styles.css"):
        walk(root / entry, ())
    assert root / "core/json-worker.js" in visited


def test_public_docs_link_database_deployment_without_private_paths():
    paths = [ROOT / "README.md", ROOT / "README.zh-CN.md", *sorted((ROOT / "wiki").glob("*.md"))]
    for path in paths:
        text = path.read_text(encoding="utf-8")
        assert "C:\\Users\\" not in text, path
        assert "/Users/" not in text, path
        assert "mygain3d" not in text.lower(), path
    assert "database-deployment.md" in (ROOT / "wiki" / "README.md").read_text(encoding="utf-8")
    assert "wiki/database-deployment.md" in (ROOT / "README.md").read_text(encoding="utf-8")
    assert "wiki/database-deployment.md" in (ROOT / "README.zh-CN.md").read_text(encoding="utf-8")
