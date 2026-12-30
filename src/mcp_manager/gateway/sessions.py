"""Session bindings and lease cleanup independent of HTTP and database access."""
from .embedded_resources import EmbeddedResources
from .principals import matches_token


class SessionBindings:
    def __init__(self):
        self.sessions = {}
        self.retention = {}
        self.embedded = EmbeddedResources()

    async def disconnect_lease(self, runtime, lease_id, close_session):
        """Revoke routing before yielding, then clean up leases and SDK transports."""
        released = lease_id in runtime.leases
        sessions = [(sid, bound) for sid, bound in self.sessions.items()
                    if lease_id in {bound.get("lease"), bound.get("explicit_lease")}]
        targets = {lease_id} | {bound["lease"] for _, bound in sessions}
        affected = [i for i in runtime.instances.values() if i.refs & targets]
        # Revoke routing before the first await: a request must not recreate a lease
        # through the session being disconnected.
        self.embedded.release(("lease", lease_id))
        for sid, _ in sessions:
            self.embedded.release(("session", sid))
            self.sessions.pop(sid, None)
        for key, value in list(self.retention.items()):
            if value in targets:
                self.retention.pop(key, None)
        for target in targets:
            await runtime.release(target)
        cleanup_ok = True
        for sid, _ in sessions:
            try:
                await close_session(sid)
            except Exception:  # noqa: BLE001 - SDK cleanup failed after revocation; never retry or expose secrets
                cleanup_ok = False
        instances = []
        for instance in affected:
            outcome = ("stopped" if instance.closed.is_set() else
                       "shared" if instance.refs else
                       "draining" if instance.phase in {"draining", "stopping"} else "kept_alive")
            instances.append({
                "server_id": instance.spec.id, "generation": instance.generation,
                "outcome": outcome, "lease_count": len(instance.refs),
            })
        return {"ok": cleanup_ok, "released": released, "already_released": not released,
                "session_cleanup_ok": cleanup_ok, "instances": instances}

    async def revoke(self, runtime, token_id, close_session):
        for item in list(self.embedded.items.values()):
            kind, key = item["namespace"]
            lease = runtime.leases.get(key) if kind == "lease" else None
            if kind == "lease" and (lease is None or matches_token(lease.token_id, token_id)):
                self.embedded.release((kind, key))
        for sid, bound in list(self.sessions.items()):
            if matches_token(bound["owner"][1], token_id):
                await close_session(sid)
        for key, lease_id in list(self.retention.items()):
            if matches_token(key[1], token_id):
                self.retention.pop(key, None)
                await runtime.release(lease_id)

    async def reap(self, runtime, valid_owners, close_session, disconnect_lease):
        self.embedded.prune()
        for uri, item in list(self.embedded.items.items()):
            kind, key = item["namespace"]
            lease = runtime.leases.get(key) if kind == "lease" else None
            if kind == "lease" and (lease is None or runtime.lease_expired(lease)):
                self.embedded.release((kind, key))
        sessions = list(self.sessions.items())
        retention = list(self.retention.items())
        identities = {bound["owner"] for _, bound in sessions} | {identity for identity, _ in retention}
        valid = await valid_owners(identities)
        # Validate only the snapshot included in the query. A connection can
        # arrive while the database yields and must be checked on the next pass.
        for sid, bound in sessions:
            if (self.sessions.get(sid) is bound and bound["owner"][0] != "anonymous"
                    and bound["owner"] not in valid):
                await close_session(sid)
        for identity, lease_id in retention:
            if (self.retention.get(identity) == lease_id and identity[0] != "anonymous"
                    and identity not in valid):
                self.retention.pop(identity, None)
                await runtime.release(lease_id)
        for sid, bound in list(self.sessions.items()):
            lease_id = bound.get("explicit_lease") or bound["lease"]
            lease = runtime.leases.get(lease_id)
            if (self.sessions.get(sid) is bound
                    and (lease is None or runtime.lease_expired(lease))):
                await disconnect_lease(lease_id)
        for key, lease_id in list(self.retention.items()):
            lease = runtime.leases.get(lease_id)
            if lease and runtime.lease_expired(lease):
                await runtime.release(lease_id, if_expired=True)
            if lease_id not in runtime.leases and self.retention.get(key) == lease_id:
                self.retention.pop(key, None)
