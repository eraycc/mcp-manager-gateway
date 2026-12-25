"""Inbound client identity providers. Select exactly one by identifier namespace.

Only authorization resolves a remote document. Issuance and revocation are
bound to the exact client that obtained consent, even after a mode is closed.
"""
import re
import secrets
from urllib.parse import urlsplit

from fastapi import HTTPException
from sqlalchemy import select

from ..database import now
from ..persistence.mcp_oauth import Client
from .clients import Invalid, cimd, describe, validate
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
        async with state.db.session() as session:
            settings = await require(state, session)
            row = await session.scalar(select(Client).where(Client.client_id == client_id))
            if row is None:
                row = await self._reregister(state, session, settings, client_id, redirect_uri)
            if row.client_id != client_id:
                raise Invalid("invalid_client")
            if row.kind == "dcr_deleted":
                # Restore a deleted DCR registration for clients that cache
                # their client_id; consent is still required for new grants.
                try:
                    await require(state, session, "dcr")
                except HTTPException:
                    raise Invalid("invalid_client") from None
                row.kind, row.disabled = "dcr", False
                await session.commit()
            elif row.disabled or row.kind.endswith("_deleted"):
                raise Invalid("invalid_client")
            await require(state, session, row.kind)
            return describe(row)

    @staticmethod
    async def _reregister(state, session, settings, client_id, redirect_uri):
        """Re-register an unknown DCR id under the open-DCR rules.

        Clients that cache their client_id (ChatGPT) never re-register after
        the server-side record is deleted. While DCR is open, anyone may
        register the same redirect URI anyway, so restoring the id grants
        nothing extra: the redirect host allowlist still applies and fresh
        consent is still required.
        """
        if not redirect_uri or not re.fullmatch(r"mmgc_[A-Za-z0-9_-]{43}", client_id):
            raise Invalid("invalid_client")
        try:
            await require(state, session, "dcr")
        except HTTPException:
            raise Invalid("invalid_client") from None
        try:
            fields = validate({"client_name": urlsplit(redirect_uri).hostname or "OAuth client",
                               "redirect_uris": [redirect_uri],
                               "token_endpoint_auth_method": "none",
                               "scope": "mcp offline_access"},
                              settings["mcp_oauth_dcr_allowed_redirect_hosts"])
        except Invalid:
            raise Invalid("invalid_client") from None
        row = Client(**fields, client_id=client_id, kind="dcr")
        session.add(row)
        await session.commit()
        return row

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
