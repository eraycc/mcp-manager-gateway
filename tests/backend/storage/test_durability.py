from backend.gateway.test_runtime import Fake

from mcp_manager.app import create_app
from mcp_manager.config import Settings


async def test_final_log_failure_preserves_successful_downstream_result(tmp_path, monkeypatch):
    app = create_app(Settings(data_dir=tmp_path, secret_key="durability-test"))
    async with app.router.lifespan_context(app):
        fake = Fake()
        app.state.runtime.connector = fake.connect
        row = await app.state.catalog.create({"name": "fake", "transport": "stdio", "config": {"command": "fake"}})
        count = 0
        persist_running = app.state.logs.append
        async def append(event):
            nonlocal count
            count += 1
            if count == 2:
                raise OSError("disk full")
            return await persist_running(event)
        monkeypatch.setattr(app.state.logs, "append", append)
        lease = app.state.runtime.create_lease("u", "t")
        result = await app.state.catalog.call(row, lease, "echo", {"value": "success"})
        assert result["content"][0]["text"] == "success"
        assert fake.calls == 1
        assert count == 2
        assert (await app.state.logs.query())["total"] == 1


async def test_recovered_job_is_not_replayed(db_app):
    store = db_app.app.state.jobs.store
    job = await store.create_job("write", 1, user_id=db_app.actor["id"])
    await store.set_status(job["id"], "running")
    await store.interrupt_unfinished()
    recovered = await store.get_status(job["id"])
    assert recovered["status"] == "interrupted"
    assert recovered["completed"] == 0
