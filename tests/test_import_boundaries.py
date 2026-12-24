"""Keep the existing dependency graph from growing across package boundaries."""
import ast
from importlib.util import resolve_name
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "src" / "mcp_manager"
BASELINE = Path(__file__).with_name("import_boundaries.txt")
ENTRY = {"app", "cli", "server"}
CORE = {"about", "config", "cors", "database", "db_types", "diagnostics", "environment", "paging"}
PACKAGES = {
    "audit", "catalog", "gateway", "identity", "jobs", "network", "operations",
    "proposals", "search", "storage", "upstream_oauth", "migrations",
    "mcp_oauth", "identity_providers",
}
# Temporary logical names while the packages move one at a time.
PENDING = {
    "identity": "identity",
    "token_secrets": "identity",
    "oauth": "upstream_oauth",
    "oauth_config": "upstream_oauth",
    "oauth_discovery": "upstream_oauth",
    "oauth_http": "upstream_oauth",
    "oauth_metadata": "upstream_oauth",
    "oauth_proxy": "upstream_oauth",
    "oauth_states": "upstream_oauth",
    "credentials": "upstream_oauth",
    "credentials_api": "upstream_oauth",
    "gateway": "gateway",
    "runtime": "gateway",
    "bridge": "gateway",
    "transports": "gateway",
    "posix_transport": "gateway",
    "discovery": "gateway",
    "leases_api": "gateway",
    "embedded_resources": "gateway",
    "prompt_resources": "gateway",
    "resource_discovery": "gateway",
    "resource_notifications": "gateway",
    "tool_headers": "gateway",
    "protocol_errors": "gateway",
    "schema_validation": "gateway",
    "catalog": "catalog",
    "catalog_api": "catalog",
    "catalog_manifests": "catalog",
    "catalog_models": "catalog",
    "catalog_operations": "catalog",
    "catalog_retrieval": "catalog",
    "catalog_sql_budget": "catalog",
    "catalog_store": "catalog",
    "catalog_terms": "catalog",
    "catalog_types": "catalog",
    "manifest_inventory": "catalog",
    "directory_snapshot": "catalog",
    "legacy_catalog_import": "catalog",
    "service_order": "catalog",
    "imports": "catalog",
    "skills": "catalog",
    "storage_admission": "storage",
    "storage_api": "storage",
    "storage_async": "storage",
    "storage_backup": "storage",
    "storage_gate": "storage",
    "storage_governance": "storage",
    "storage_governor": "storage",
    "storage_inventory": "storage",
    "storage_maintenance": "storage",
    "storage_manual": "storage",
    "storage_migration": "storage",
    "storage_policy": "storage",
    "storage_runtime": "storage",
    "derived_cache": "storage",
    "derived_index": "storage",
    "derived_models": "storage",
    "derived_queries": "storage",
    "derived_schema": "storage",
    "artifact_store": "storage",
    "jsonl_store": "storage",
    "cache_index_schema": "storage",
    "object_inventory": "storage",
    "retention": "storage",
    "home_migration": "storage",
    "owner_cleanup": "storage",
    "call_cleanup": "storage",
    "call_rewrite": "storage",
    "audit_api": "audit",
    "audit_context": "audit",
    "audit_events": "audit",
    "audit_store": "audit",
    "logs": "audit",
    "log_epoch": "audit",
    "log_index_migrations": "audit",
    "log_projection_ids": "audit",
    "log_sources": "audit",
    "outbound": "network",
    "outbound_api": "network",
    "outbound_ca": "network",
    "outbound_rules": "network",
    "system_proxy": "network",
    "http_budget": "network",
    "embeddings": "search",
    "embedding_api": "search",
    "embedding_models": "search",
    "tool_index": "search",
    "proposals": "proposals",
    "proposal_service": "proposals",
    "proposal_snapshots": "proposals",
    "catalog_control": "proposals",
    "control_results": "proposals",
    "jobs": "jobs",
    "job_models": "jobs",
    "job_store": "jobs",
    "operations_api": "operations",
    "updates": "operations",
    "translation": "operations"
}


def module_name(path):
    parts = path.relative_to(ROOT).with_suffix("").parts
    if parts[-1] == "__init__":
        parts = parts[:-1]
    if len(parts) == 1 and parts[0] in PENDING and path.name != "__init__.py":
        return f"{PENDING[parts[0]]}.{parts[0]}"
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
                yield modules[target], node.lineno


def test_import_boundaries():
    allowed = set()
    for line in BASELINE.read_text(encoding="utf-8").splitlines():
        source, targets = line.split(" -> ")
        allowed.update((source, target) for target in targets.split())

    paths = sorted(ROOT.rglob("*.py"))
    modules = {}
    for path in paths:
        parts = path.relative_to(ROOT).with_suffix("").parts
        key = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
        modules[key] = module_name(path)

    observed = {}
    for path in paths:
        source = module_name(path)
        domain = source.partition(".")[0]
        assert not source or domain in ENTRY | CORE | PACKAGES, f"Assign {path} to a domain package"
        package = ".".join(("mcp_manager", *path.parent.relative_to(ROOT).parts))
        tree = ast.parse(path.read_bytes(), filename=str(path))
        for target, lineno in dependencies(tree, package, modules):
            if source in ENTRY or target in CORE or domain == target.partition(".")[0]:
                continue
            observed[source, target] = f"{path.relative_to(ROOT)}:{lineno}"

    # Exact module-pair equality also prevents new cycles between domains.
    errors = [
        f"{observed[a, b]}: {a} -> {b} (remove the import or review the boundary)"
        for a, b in sorted(observed.keys() - allowed)
    ]
    errors.extend(f"Remove obsolete baseline edge: {a} -> {b}" for a, b in sorted(allowed - observed.keys()))
    assert not errors, "\n" + "\n".join(errors)
