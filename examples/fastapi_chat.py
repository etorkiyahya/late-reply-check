# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "fastapi>=0.115,<1",
#     "httpx>=0.28,<1",
#     "late-reply-check @ https://github.com/etorkiyahya/late-reply-check/releases/download/v0.3.0rc2/late_reply_check-0.3.0rc2-py3-none-any.whl#sha256=c46a7e1a22893603d7257ddb0a6a5f67658d5d1ffe8a7d7b2a97443f67674b6a",
# ]
# ///
"""Run with `uv run fastapi_chat.py -v` or from the checkout with unittest."""

import asyncio
import unittest
from collections.abc import Awaitable, Callable
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import FastAPI, HTTPException, Response
from httpx import ASGITransport, AsyncClient

from late_reply_check import ReplyStore

ReplyGenerator = Callable[[list[str]], Awaitable[str]]


def create_app(store: ReplyStore, generate: ReplyGenerator) -> FastAPI:
    # This in-process example checks HTTP responses and SQLite state directly.
    app = FastAPI(telemetry={"logs": False})

    @app.post("/chats/{chat_id}/replies", status_code=201)
    async def reply(chat_id: str) -> str:
        history = await asyncio.to_thread(store.replies, chat_id)
        text = await generate(history)
        if not await asyncio.to_thread(store.save_reply, chat_id, text):
            raise HTTPException(404, "Conversation not found")
        return text

    @app.delete("/chats/{chat_id}", status_code=204)
    def delete(chat_id: str) -> Response:
        if not store.delete_session(chat_id):
            raise HTTPException(404, "Conversation not found")
        return Response(status_code=204)

    return app


class ChatDeletionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "chat.sqlite3"

    async def test_delete_while_reply_is_being_generated(self) -> None:
        started = asyncio.Event()
        finish = asyncio.Event()

        async def generate(history: list[str]) -> str:
            started.set()
            await finish.wait()
            return "Reply to " + history[-1] if history else "First reply"

        with ReplyStore(self.path) as store:
            first = store.open_session()
            second = store.open_session()
            store.save_reply(first, "one")
            store.save_reply(second, "two")
            transport = ASGITransport(app=create_app(store, generate))
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                pending = asyncio.create_task(client.post(f"/chats/{first}/replies"))
                try:
                    await asyncio.wait_for(started.wait(), timeout=10)
                    deleted = await client.delete(f"/chats/{first}")
                    self.assertEqual(deleted.status_code, 204)
                finally:
                    finish.set()
                    late = await asyncio.wait_for(pending, timeout=10)
                self.assertEqual(late.status_code, 404)
                retry = await client.post(f"/chats/{first}/replies")
                self.assertEqual(retry.status_code, 404)
                active = await client.post(f"/chats/{second}/replies")
                self.assertEqual(active.status_code, 201)
                self.assertEqual(active.json(), "Reply to two")

        with ReplyStore(self.path) as reopened:
            self.assertEqual(reopened.replies(first), [])
            self.assertEqual(reopened.replies(second), ["two", "Reply to two"])

    async def test_delete_after_reply_was_saved(self) -> None:
        async def generate(history: list[str]) -> str:
            return "First reply"

        with ReplyStore(self.path) as store:
            chat = store.open_session()
            transport = ASGITransport(app=create_app(store, generate))
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                saved = await client.post(f"/chats/{chat}/replies")
                self.assertEqual(saved.status_code, 201)
                self.assertEqual(store.replies(chat), ["First reply"])
                deleted = await client.delete(f"/chats/{chat}")
                self.assertEqual(deleted.status_code, 204)

        with ReplyStore(self.path) as reopened:
            self.assertEqual(reopened.replies(chat), [])


if __name__ == "__main__":
    unittest.main()
