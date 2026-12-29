import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.auth import decode_access_token, token_is_revoked
from app.database import SessionLocal
from app.models.user import User
from app.realtime import hub

router = APIRouter(tags=["realtime"])


def _authenticate(token: str | None):
    if not token:
        return None
    payload = decode_access_token(token)
    if not payload:
        return None
    with SessionLocal() as db:
        if token_is_revoked(db, payload):
            return None
        user = db.get(User, int(payload["sub"]))
        if not user or not user.is_active or user.deleted_at is not None or user.password is None:
            return None
        return user


@router.websocket("/ws")
async def form_realtime(ws: WebSocket):
    await ws.accept()
    try:
        first = await asyncio.wait_for(ws.receive_json(), timeout=10)
    except (asyncio.TimeoutError, WebSocketDisconnect, Exception):
        try:
            await ws.close(code=4401)
        except Exception:
            pass
        return

    if not isinstance(first, dict) or first.get("type") != "auth":
        await ws.close(code=4401)
        return
    user = await asyncio.to_thread(_authenticate, first.get("token"))
    if not user:
        await ws.send_json({"type": "auth_error"})
        await ws.close(code=4401)
        return

    client_id = first.get("client_id")
    await hub.accept(ws, user, str(client_id)[:80] if client_id else None)
    await ws.send_json({
        "type": "ready",
        "user": {"id": user.id, "name": user.name, "color": hub.clients[ws]["color"]},
    })

    try:
        while True:
            msg = await ws.receive_json()
            if not isinstance(msg, dict):
                continue
            kind = msg.get("type")
            if kind == "subscribe":
                try:
                    await hub.subscribe(ws, int(msg.get("form_id")))
                except (TypeError, ValueError):
                    continue
            elif kind == "unsubscribe":
                try:
                    await hub.unsubscribe(ws, int(msg.get("form_id")))
                except (TypeError, ValueError):
                    continue
            elif kind == "presence":
                try:
                    await hub.set_presence(ws, int(msg.get("form_id")), msg.get("location"))
                except (TypeError, ValueError):
                    continue
            elif kind == "ping":
                await hub.send_to_ws(ws, {"type": "pong"})
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        await hub.disconnect(ws)
