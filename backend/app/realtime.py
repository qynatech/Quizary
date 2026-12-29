"""WebSocket presence + change events for live form collaboration.

Single-process, in-memory hub. Runs alongside sync FastAPI endpoints via a
captured event loop; all DB access happens in short-lived sessions.
"""

import asyncio
import json
import time

from fastapi import WebSocket

from app.database import SessionLocal
from app.dependencies import can_access_form
from app.models.form import Form

# Dark enough for white 11px text; deliberately quiet, no neon/glow.
PRESENCE_COLORS = [
    "#0F766E",  # teal
    "#B45309",  # amber
    "#1D4ED8",  # blue
    "#BE123C",  # rose
    "#4338CA",  # indigo
    "#15803D",  # green
]


def color_for(user_id: int) -> str:
    return PRESENCE_COLORS[int(user_id) % len(PRESENCE_COLORS)]


class RealtimeHub:
    def __init__(self) -> None:
        self.loop: asyncio.AbstractEventLoop | None = None
        self.clients: dict[WebSocket, dict] = {}

    def _schedule(self, coro) -> None:
        if not self.loop or self.loop.is_closed() or not self.clients:
            coro.close()
            return
        try:
            asyncio.run_coroutine_threadsafe(coro, self.loop)
        except RuntimeError:
            coro.close()

    async def accept(self, ws: WebSocket, user, client_id: str | None) -> None:
        self.loop = asyncio.get_running_loop()
        self.clients[ws] = {
            "user_id": user.id,
            "name": user.name,
            "color": color_for(user.id),
            "client_id": client_id,
            "forms": set(),
            "presence": {},
        }

    async def disconnect(self, ws: WebSocket) -> None:
        client = self.clients.pop(ws, None)
        if not client:
            return
        for form_id in list(client["forms"]):
            await self.broadcast_presence(form_id)

    async def _send(self, ws: WebSocket, payload: dict) -> None:
        try:
            await asyncio.wait_for(ws.send_json(payload), timeout=1.0)
        except Exception:
            pass

    async def send_to_ws(self, ws: WebSocket, payload: dict) -> None:
        await self._send(ws, payload)

    async def broadcast_form(self, form_id: int, payload: dict) -> None:
        targets = [ws for ws, c in list(self.clients.items()) if form_id in c["forms"]]
        if not targets:
            return
        await asyncio.gather(*(self._send(ws, payload) for ws in targets))

    def _presence_users(self, form_id: int) -> list[dict]:
        by_user: dict[int, dict] = {}
        for client in self.clients.values():
            if form_id not in client["forms"]:
                continue
            uid = client["user_id"]
            location = client["presence"].get(form_id)
            current = by_user.get(uid)
            if current is None or (location is not None and current.get("location") is None):
                by_user[uid] = {
                    "user_id": uid,
                    "name": client["name"],
                    "color": client["color"],
                    "location": location,
                }
        return sorted(by_user.values(), key=lambda u: u["user_id"])

    async def broadcast_presence(self, form_id: int) -> None:
        await self.broadcast_form(
            form_id,
            {"type": "presence", "form_id": form_id, "users": self._presence_users(form_id)},
        )

    async def subscribe(self, ws: WebSocket, form_id: int) -> None:
        client = self.clients.get(ws)
        if not client:
            return
        def _allowed() -> bool:
            with SessionLocal() as db:
                form = db.get(Form, form_id)
                return can_access_form(db, form, client["user_id"])
        allowed = await asyncio.to_thread(_allowed)
        if not allowed:
            await self._send(ws, {"type": "error", "code": "forbidden", "form_id": form_id})
            return
        client["forms"].add(form_id)
        client["presence"].setdefault(form_id, None)
        await self._send(ws, {"type": "subscribed", "form_id": form_id})
        await self.broadcast_presence(form_id)

    async def unsubscribe(self, ws: WebSocket, form_id: int) -> None:
        client = self.clients.get(ws)
        if not client:
            return
        client["forms"].discard(form_id)
        client["presence"].pop(form_id, None)
        await self._send(ws, {"type": "unsubscribed", "form_id": form_id})
        await self.broadcast_presence(form_id)

    def _clean_location(self, value) -> dict | None:
        if value is None or not isinstance(value, dict):
            return None
        location = {}
        for key in ("type", "id", "field"):
            raw = value.get(key)
            if raw is not None:
                location[key] = str(raw)[:80]
        if not location.get("type"):
            return None
        return location

    async def set_presence(self, ws: WebSocket, form_id: int, location) -> None:
        client = self.clients.get(ws)
        if not client or form_id not in client["forms"]:
            return
        clean = self._clean_location(location)
        if client["presence"].get(form_id) == clean:
            return
        client["presence"][form_id] = clean
        await self.broadcast_presence(form_id)

    async def broadcast_form_event(
        self,
        form_id: int,
        actor_id: int | None,
        actor_name: str,
        action: str = "changed",
        scope: str = "form",
        client_id: str | None = None,
    ) -> None:
        await self.broadcast_form(
            form_id,
            {
                "type": "form.changed",
                "form_id": form_id,
                "action": action,
                "scope": scope,
                "actor_id": actor_id,
                "actor_name": actor_name,
                "client_id": client_id,
                "ts": time.time(),
            },
        )

    async def send_to_user(self, user_id: int, payload: dict) -> None:
        targets = [ws for ws, c in list(self.clients.items()) if c["user_id"] == user_id]
        if not targets:
            return
        await asyncio.gather(*(self._send(ws, payload) for ws in targets))

    async def remove_user_from_form(self, form_id: int, user_id: int) -> None:
        affected = False
        for client in self.clients.values():
            if client["user_id"] == user_id and form_id in client["forms"]:
                client["forms"].discard(form_id)
                client["presence"].pop(form_id, None)
                affected = True
        await self.send_to_user(user_id, {"type": "form.removed", "form_id": form_id})
        if affected:
            await self.broadcast_presence(form_id)

    # Sync bridge for threadpool endpoints -----------------------------------
    def emit_form_event_nowait(self, form_id: int, actor_id: int | None, actor_name: str, action: str = "changed", scope: str = "form", client_id: str | None = None) -> None:
        self._schedule(self.broadcast_form_event(form_id, actor_id, actor_name, action, scope, client_id))

    def emit_user_event_nowait(self, user_id: int, payload: dict) -> None:
        self._schedule(self.send_to_user(user_id, payload))

    def emit_form_removed_nowait(self, form_id: int, user_id: int) -> None:
        self._schedule(self.remove_user_from_form(form_id, user_id))


hub = RealtimeHub()
