"""Validation and storage for administrator-managed CIMD documents."""
import json

from fastapi import HTTPException

from ..database import SystemSetting, invalidate_setting_cache
from . import clients

KEY = "mcp_oauth_cimd_pinned"


def summary(url, document, source):
    try:
        fields = clients.document_fields(document, url)
    except clients.Invalid:
        fields = {"client_name": "", "redirect_uris": []}
    return {"client_id": url, "client_name": fields["client_name"],
            "redirect_uris": fields["redirect_uris"], "source": source}


async def listing(state):
    documents = await clients.pinned_documents(state)
    return {"items": [summary(url, doc, source) for url, (doc, source) in sorted(documents.items())]}


def validate(document):
    if not isinstance(document, dict) or len(json.dumps(document)) > 8192:
        raise clients.Invalid()
    url = document.get("client_id")
    if not isinstance(url, str) or len(url) > 512 or "?" in url:
        raise clients.Invalid()
    try:
        clients.checked_url(url)
        clients.metadata_url(url)
    except ValueError:
        raise clients.Invalid() from None
    item = summary(url, document, "managed")
    if not item["client_name"]:
        raise clients.Invalid()
    return item


def revision(document):
    return clients.digest(json.dumps(document, sort_keys=True, separators=(",", ":")))


async def detail(session, client_id):
    row = await session.get(SystemSetting, KEY)
    if not row or not isinstance(row.value, dict) or client_id not in row.value:
        raise HTTPException(404, "预置文档不存在，请刷新列表")
    document = row.value[client_id]
    return {"document": document, "revision": revision(document)}


async def update(session, client_id, document=None, *, expected=None, create_only=False):
    row = await session.get(SystemSetting, KEY)
    managed = dict(row.value) if row and isinstance(row.value, dict) else {}
    if expected is not None:
        if client_id not in managed:
            raise HTTPException(404, "该预置文档已删除，请刷新列表")
        if expected != revision(managed[client_id]):
            raise HTTPException(409, "文档已变更，请复制修改内容后重新打开编辑")
    if create_only and client_id in managed:
        raise HTTPException(409, "已预置此 client_id，请在列表中编辑")
    if document is None:
        if client_id not in managed:
            raise HTTPException(404, "Unknown pinned document")
        del managed[client_id]
    else:
        managed[client_id] = document
    if row:
        row.value = managed
    else:
        session.add(SystemSetting(key=KEY, value=managed))


def invalidate(state):
    invalidate_setting_cache(state.db, [KEY])
