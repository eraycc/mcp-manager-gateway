"""Skill catalog identities and verified, read-only file projection (SEP-2640)."""
import asyncio
import base64
import binascii
import hashlib
from bisect import bisect_left
from functools import cache
from itertools import batched
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote

from mcp.extensions.skills.catalog import SkillCatalog
from mcp.extensions.skills.client import SkillVerificationError, verify_file
from mcp.extensions.skills.types import MAX_RESOURCES_PER_SKILL, MAX_TOTAL_SIZE, Skill, skill_name_from_uri

from ..gateway.runtime import GatewayError

GUIDE_URI = "skill://mmg/SKILL.md"
GUIDE_PROVIDER = SimpleNamespace(id="builtin:mmg", slug="mmg", name="MCP Manager Gateway")


@cache
def guide_catalog():
    """Load exactly the shipped guide. Never scan user or agent skill directories."""
    package = Path(__file__).resolve().parents[1]
    path = package / "builtin/mmg/SKILL.md"
    if not path.is_file() and package.parent.name == "src":
        path = package.parents[1] / "SKILL/mmg/SKILL.md"
    return SkillCatalog({"mmg/SKILL.md": path.read_bytes()})


def guide_entry():
    return guide_catalog().skills[GUIDE_URI].model_dump(mode="json", by_alias=True, exclude_none=True)


def guide_resource():
    fields = guide_catalog().skills[GUIDE_URI].frontmatter
    return {"name": fields["name"], "uri": GUIDE_URI, "description": fields["description"],
            "mimeType": "text/markdown"}


def read_guide():
    entry = guide_entry()
    content = {"uri": GUIDE_URI, "text": guide_catalog().files["mmg/SKILL.md"], "mimeType": "text/markdown"}
    _verified_content(entry, GUIDE_URI, {"contents": [content]})
    return GUIDE_PROVIDER, {"contents": [content], "cacheScope": "private", "ttlMs": 0,
                            "skill": {"uri": GUIDE_URI, "verified": True, "resources": entry["resources"]}}


def is_skill_resource(uri):
    """Resource entry points use the same convention as catalog_store.skill_resource_uri."""
    lower = uri.lower()
    return (lower.startswith("skill://") and not lower.startswith("skill:///")
            and lower.endswith("/skill.md") and "/" in lower[8:] and "?" not in uri and "#" not in uri)


def discovery_resource_counts(data):
    """Use the same URI groups for diagnostics that have no persisted catalog yet."""
    resources = {r["uri"] for r in data.get("resources", [])}
    native = {s["uri"] for s in data.get("skills", [])}
    entries = native | {uri for uri in resources if is_skill_resource(uri)}
    return {"resource_count": len(resources | native), "skill_count": len(entries)}


def visible_legacy_catalog(data, *, separate_skills=False):
    """Apply the same URI grouping as the indexed query to pre-index catalogs."""
    if not separate_skills:
        return data
    roots = {entry["uri"] for entry in data["skills"]}
    resources = [item for item in data["resources"] if item["uri"] not in roots]
    entries = [dict(item, resource_only=True) for item in resources if is_skill_resource(item["uri"])]
    resources = [item for item in resources if not is_skill_resource(item["uri"])]
    return dict(data, resources=resources, resource_only_skills=entries)


def summary(entry):
    fields = entry["frontmatter"]
    files = entry["resources"]
    return {**({"resource_manifest": True} if entry.get("_resource_manifest") else {}),
            "uri": entry["uri"], "name": fields["name"], "description": fields["description"][:1024],
            "dynamic": files == "dynamic", "file_count": len(files) if isinstance(files, list) else None}


def public_uri(server_id, uri):
    # Encode the complete origin (including its scheme) into one path component.
    # The last directory must still match the original frontmatter.name.
    encoded = base64.urlsafe_b64encode(uri.encode()).decode().rstrip("=")
    return f"skill://{server_id}/{encoded}/" + uri.rsplit("/", 2)[-2] + "/SKILL.md"


def resolve_uri(uri):
    try:
        if not uri.startswith("skill://") or len(uri) > 8192:
            raise ValueError
        server_id, encoded, name, path = uri[8:].split("/", 3)
        source = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode()
        root = public_uri(server_id, source).removesuffix("SKILL.md")
        if skill_name_from_uri(source) != name or uri != root + path or not path:
            raise ValueError
        return server_id, source, path
    except (IndexError, ValueError, binascii.Error):
        raise GatewayError("invalid_arguments", "Invalid skill URI") from None


def project(server_id, entry):
    entry = dict(entry)
    entry.pop("_resource_manifest", None)
    if entry["resources"] == "dynamic":
        return dict(entry, uri=public_uri(server_id, entry["uri"]))
    source = entry["uri"].removesuffix("SKILL.md")
    main = public_uri(server_id, entry["uri"])
    root = main.removesuffix("SKILL.md")
    resources = []
    for file in entry["resources"]:
        if not file["uri"].startswith(source):
            raise GatewayError("invalid_arguments", "File is outside the skill directory")
        target = root + file["uri"][len(source):]
        if len(target) > 8192:
            raise GatewayError("skill_too_large", "Skill file URI exceeds the gateway limit")
        resources.append(dict(file, uri=target))
    return dict(entry, uri=main, resources=resources)


def _file_bytes(file_uri, result):
    item, = result["contents"]
    if item["uri"] != file_uri or ("text" in item) == ("blob" in item):
        raise ValueError("Unexpected skill resource")
    raw = item["text"].encode() if "text" in item else base64.b64decode(item["blob"], validate=True)
    if len(raw) > MAX_TOTAL_SIZE:
        raise ValueError("Skill file too large")
    return item, raw


def _verified_content(entry, file_uri, result):
    try:
        item, raw = _file_bytes(file_uri, result)
        verify_file(Skill.model_validate(entry), file_uri, raw, allow_dynamic=True)
        return {k: item[k] for k in ("text", "blob", "mimeType") if k in item}
    except (ValueError, KeyError, TypeError, AttributeError, SkillVerificationError):
        raise GatewayError("skill_verification_failed", "Skill file changed or failed verification. Refresh the catalog.") from None


async def read_file(catalog, row, user_id, lease_id, entry, path, authorize):
    """Read manifest members or a dynamic entry point with authorization on both sides."""
    mapped = project(row.id, entry)
    uri = entry["uri"].removesuffix("SKILL.md") + path
    if entry["resources"] == "dynamic":
        # Without a manifest only the entry point is known to belong to this skill.
        if path != "SKILL.md":
            raise GatewayError("invalid_arguments", "Unknown dynamic skill file")
    else:
        file = next((item for item in entry["resources"] if item["uri"] == uri), None)
        if not file:
            raise GatewayError("invalid_arguments", "Unknown skill file")
        if file["size"] > MAX_TOTAL_SIZE:
            raise GatewayError("skill_too_large", "Skill file exceeds the 16 MiB limit")
    await authorize()
    result = await catalog.runtime.perform(
        await catalog.spec(row, user_id), lease_id, "read_resource", uri, authorize=authorize,
    )
    item = await asyncio.to_thread(_verified_content, entry, uri, result)
    await authorize()
    item["uri"] = mapped["uri"].removesuffix("SKILL.md") + path
    return {"contents": [item], "cacheScope": "private", "ttlMs": 0}, mapped


def _resource_groups(uris, native):
    """Group listed files only, retaining exact case-sensitive paths and origin."""
    ordered = sorted(uris)
    for main in ordered:
        if main in native or not main.endswith("/SKILL.md"):
            continue
        try:
            skill_name_from_uri(main)
        except ValueError:
            continue
        root = main.removesuffix("SKILL.md")
        start = bisect_left(ordered, root)
        end = start
        while end < len(ordered) and ordered[end].startswith(root) and end - start <= MAX_RESOURCES_PER_SKILL:
            end += 1
        if end - start <= MAX_RESOURCES_PER_SKILL:
            yield main, [main, *(uri for uri in ordered[start:end] if uri != main)]


def _describe_file(uri, result, main):
    _, raw = _file_bytes(uri, result)
    fields = None
    if uri == main:
        name = skill_name_from_uri(main)
        skill, = SkillCatalog({f"{name}/SKILL.md": raw}).skills.values()
        fields = skill.frontmatter
    return {"uri": uri, "size": len(raw), "digest": "sha256:" + hashlib.sha256(raw).hexdigest()}, fields


async def _read_group(batch, read, budget, authorize):
    """Bound both live SDK requests and retained bodies to one small wave."""
    from ..gateway.runtime import oauth_http_401

    async def fetch(uri):
        budget.before_page()
        budget.pages += 1
        try:
            return await read(uri)
        except Exception as exc:
            if oauth_http_401(exc) or getattr(exc, "code", None) in {
                "insufficient_scope", "discovery_budget_exceeded", "auth_required",
                "credential_changed", "forbidden", "permission_revoked", "lease_expired",
            }:
                raise
            return None

    if authorize:
        await authorize()
    tasks = [asyncio.create_task(fetch(uri)) for _, uri in batch]
    try:
        results = await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    if authorize:
        await authorize()
    return results


def _safe_paths(main, files):
    root = main.removesuffix("SKILL.md")
    paths = set()
    for uri in files:
        path = unquote(uri.removeprefix(root))
        if (path in paths or any(part in ("", ".", "..") for part in path.split("/"))
                or "\\" in path or "?" in uri or "#" in uri):
            return False
        paths.add(path)
    return True


async def resource_manifests(uris, native, read, budget, authorize, *, parallelism=1):
    """Validate main files first, then read only the attachments of eligible skills."""
    for group in batched(_resource_groups(uris, native), 32):
        valid = {main: files for main, files in group if _safe_paths(main, files)}
        manifests = {main: [] for main in valid}
        sizes = dict.fromkeys(valid, 0)
        fields = {}
        mains = ((main, main) for main in valid)
        attachments = ((main, uri) for main, files in valid.items() for uri in files[1:] if main in manifests)
        for phase in (mains, attachments):
            for batch in batched(phase, parallelism):
                results = await _read_group(batch, read, budget, authorize)
                for (main, uri), result in zip(batch, results, strict=True):
                    if result is None:
                        manifests.pop(main, None)
                        continue
                    # Charge bytes serially, including replies for a rejected sibling file.
                    await budget.consume_bytes(result)
                    if main not in manifests:
                        continue
                    try:
                        item, metadata = await asyncio.to_thread(_describe_file, uri, result, main)
                    except (ValueError, TypeError, KeyError, AttributeError):
                        del manifests[main]
                        continue
                    sizes[main] += item["size"]
                    if sizes[main] > MAX_TOTAL_SIZE:
                        del manifests[main]
                        continue
                    if uri == main:
                        fields[main] = metadata
                    manifests[main].append(item)
                del results, result
        for main, files in manifests.items():
            try:
                entry = Skill(uri=main, frontmatter=fields[main], resources=files)
            except ValueError:
                continue
            yield dict(entry.model_dump(mode="json", by_alias=True), _resource_manifest=True)
