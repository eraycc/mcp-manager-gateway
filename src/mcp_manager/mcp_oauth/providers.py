"""Inbound client identity providers. Select exactly one by identifier namespace.

Only authorization resolves a remote document. Issuance and revocation are
bound to the exact client that obtained consent, even after a mode is closed.
"""
import secrets

from sqlalchemy import select

from ..database import now
from ..persistence.mcp_oauth import Client
from .clients import Invalid, cimd, describe
from .policy import digest, require


class RegisteredClient:
    prefix = "mmgc_"

    @staticmethod
    async def lookup(session, client_id):
        row = await session.scalar(select(Client).where(Client.client_id == client_id))
        if not row or row.disabled or row.client_id != client_id:
            raise Invalid("invalid_client")
        return row

    async def identify(self, state, client_id):
        async with state.db.session() as session:
            await require(state, session)
            row = await self.lookup(session, client_id)
            await require(state, session, row.kind)
            return describe(row)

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
    async def identify(state, client_id):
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
