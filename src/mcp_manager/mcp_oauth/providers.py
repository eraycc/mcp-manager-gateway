"""Inbound client identity providers. Select exactly one by identifier namespace.

Only authorization resolves a remote document. Issuance and revocation are
bound to the exact client that obtained consent, even after a mode is closed.
"""
import re
import secrets

from sqlalchemy import select

from ..database import now
from ..persistence.mcp_oauth import Client
from .clients import Invalid, admit_dcr, cimd, describe, matches, redirect
from .policy import digest, require


class RegisteredClient:
    prefix = "mmgc_"

    @staticmethod
    async def lookup(session, client_id):
        row = await session.scalar(select(Client).where(Client.client_id == client_id))
        if not row or row.disabled or row.client_id != client_id:
            raise Invalid("invalid_client")
        return row

    async def identify(self, state, client_id, redirect_uri=None):
        async with state.db.locked() as session:
            settings = await require(state, session)
            row = await session.scalar(select(Client).where(Client.client_id == client_id))
            if row is not None and row.client_id != client_id:
                raise Invalid("invalid_client")
            if row is None or row.kind == "dcr_deleted":
                row = await self._restore(session, settings, row, client_id, redirect_uri)
            elif row.disabled or row.kind.endswith("_deleted"):
                raise Invalid("invalid_client")
            await require(state, session, row.kind)
            return describe(row)

    @staticmethod
    async def _restore(session, settings, row, client_id, redirect_uri):
        if (not settings["mcp_oauth_dcr_enabled"] or not redirect_uri
                or not re.fullmatch(r"mmgc_[A-Za-z0-9_-]{43}", client_id)):
            raise Invalid("invalid_client")
        try:
            if row is not None:
                if not matches(redirect_uri, row.redirect_uris):
                    raise Invalid()
                await admit_dcr(session, describe(row), settings)
                row.kind, row.disabled = "dcr", False
            else:
                fields = await admit_dcr(session, {
                    "client_name": redirect(redirect_uri).hostname,
                    "redirect_uris": [redirect_uri], "token_endpoint_auth_method": "none",
                }, settings)
                row = Client(**fields, client_id=client_id, kind="dcr")
                session.add(row)
            await session.flush()
            return row
        except Invalid:
            raise Invalid("invalid_client") from None

    async def revalidate(self, session, snapshot):
        row = await self.lookup(session, snapshot["client_id"])
        if describe(row) != snapshot:
            raise Invalid("invalid_client")

    async def authenticate(self, session, data, method):
        row = await self.lookup(session, data["client_id"])
        if (row.token_endpoint_auth_method != method or (method != "none" and not secrets.compare_digest(
                digest(data["client_secret"]), row.client_secret_hash or ""))):
            raise Invalid("invalid_client")
        row.last_used_at = now()


class DocumentClient:
    prefix = "https://"

    @staticmethod
    async def identify(state, client_id, redirect_uri=None):
        async with state.db.session() as session:
            await require(state, session, "cimd")
        return await cimd(state, client_id)

    @staticmethod
    async def revalidate(session, snapshot):
        if snapshot["kind"] != "cimd" or snapshot["token_endpoint_auth_method"] != "none":
            raise Invalid("invalid_client")

    @staticmethod
    async def authenticate(session, data, method):
        if method != "none":
            raise Invalid("invalid_client")


PROVIDERS = (DocumentClient(), RegisteredClient())


def provider_for(client_id):
    if isinstance(client_id, str) and len(client_id) <= 512:
        for provider in PROVIDERS:
            if client_id.startswith(provider.prefix):
                return provider
    raise Invalid("invalid_client")
