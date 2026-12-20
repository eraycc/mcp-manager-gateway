"""Skill catalog identities and verified, read-only file projection (SEP-2640)."""
import asyncio
import base64
import binascii
from functools import cache
from pathlib import Path
from types import SimpleNamespace

from mcp.extensions.skills.catalog import SkillCatalog
from mcp.extensions.skills.client import SkillVerificationError, verify_file
from mcp.extensions.skills.types import Skill, skill_name_from_uri

from .runtime import GatewayError

GUIDE_URI = "skill://mmg/SKILL.md"
GUIDE_PROVIDER = SimpleNamespace(id="builtin:mmg", slug="mmg", name="MCP Manager Gateway")


@cache
def guide_catalog():
    """Load exactly the shipped guide. Never scan user or agent skill directories."""
    package = Path(__file__).resolve().parent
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


def visible_legacy_catalog(data, *, published, separate_skills=False):
    """Apply the same URI rules as the indexed query to pre-index catalogs."""
    if published and not separate_skills:
        return data
    roots = {entry["uri"] for entry in data["skills"]}
    resources = [item for item in data["resources"] if item["uri"] not in roots
                 and (published or not item["uri"].lower().startswith("skill://"))]
    templates = [item for item in data["templates"]
                 if published or not item["uriTemplate"].lower().startswith("skill://")]
    entries = []
    if published and separate_skills:
        entries = [dict(item, resource_only=True) for item in resources if is_skill_resource(item["uri"])]
        resources = [item for item in resources if not is_skill_resource(item["uri"])]
    return dict(data, resources=resources, templates=templates, resource_only_skills=entries)


def summary(entry):
    fields = entry["frontmatter"]
    files = entry["resources"]
    return {"uri": entry["uri"], "name": fields["name"], "description": fields["description"][:1024],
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
    if entry["resources"] == "dynamic":
        raise GatewayError("skill_unverified", "Dynamic skills have no verifiable manifest")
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


def _verified_content(entry, file_uri, result):
    try:
        contents = result["contents"]
        if len(contents) != 1 or contents[0]["uri"] != file_uri:
            raise ValueError
        item = contents[0]
        if ("text" in item) == ("blob" in item):
            raise ValueError
        raw = item["text"].encode() if "text" in item else base64.b64decode(item["blob"], validate=True)
        verify_file(Skill.model_validate(entry), file_uri, raw)
        return {k: item[k] for k in ("text", "blob", "mimeType") if k in item}
    except (ValueError, KeyError, TypeError, AttributeError, SkillVerificationError):
        raise GatewayError("skill_verification_failed", "Skill file changed or failed verification. Refresh the catalog.") from None


async def read_file(catalog, row, user_id, lease_id, entry, path, authorize):
    """Read only exact manifest members, fenced before dispatch and after verification."""
    mapped = project(row.id, entry)
    uri = entry["uri"].removesuffix("SKILL.md") + path
    file = next((item for item in entry["resources"] if item["uri"] == uri), None)
    if not file:
        raise GatewayError("invalid_arguments", "Unknown skill file")
    if file["size"] > 16 * 1024 * 1024:
        raise GatewayError("skill_too_large", "Skill file exceeds the 16 MiB limit")
    await authorize()
    result = await catalog.runtime.perform(
        await catalog.spec(row, user_id), lease_id, "read_resource", uri, authorize=authorize,
    )
    item = await asyncio.to_thread(_verified_content, entry, uri, result)
    await authorize()
    item["uri"] = mapped["uri"].removesuffix("SKILL.md") + path
    return {"contents": [item], "cacheScope": "private", "ttlMs": 0}, mapped
