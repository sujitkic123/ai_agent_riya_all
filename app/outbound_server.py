"""
Outbound Call Dashboard Server — port 8010
Handles click-to-call via Tata Smartflo and serves the outbound UI.
"""
import asyncio
import csv
import io
import json
import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import aiohttp
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, UploadFile, File, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger
from pydantic import BaseModel

load_dotenv(override=True)

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"
RECORDINGS_DIR = BASE_DIR / "recordings"

SMARTFLO_CLICK_TO_CALL_URL = "https://api-smartflo.tatateleservices.com/v1/click_to_call"
SMARTFLO_CALL_STATUS_URL = "https://api-smartflo.tatateleservices.com/v1/call/status"

app = FastAPI(title="Outbound Call Dashboard")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory call tracking (keyed by our internal UUID)
_call_registry: Dict[str, Dict[str, Any]] = {}

# WebSocket connections for live status push
_ws_clients: List[WebSocket] = []


# ── Models ──────────────────────────────────────────────────────────────────

class SingleCallRequest(BaseModel):
    destination: str          # Student's phone number
    agent_number: Optional[str] = None   # DID number (fallback to env SMARTFLO_DID)
    caller_id: Optional[str] = None      # Caller ID shown to student
    campaign: Optional[str] = "Admission Outreach"
    note: Optional[str] = None


class BatchCallEntry(BaseModel):
    destination: str
    name: Optional[str] = None
    note: Optional[str] = None


class BatchCallRequest(BaseModel):
    entries: List[BatchCallEntry]
    agent_number: Optional[str] = None
    campaign: Optional[str] = "Admission Outreach"
    delay_seconds: float = 30.0   # Delay between calls in batch


# ── Helpers ──────────────────────────────────────────────────────────────────

def _get_auth_header() -> str:
    token = os.getenv("SMARTFLO_AUTHORIZATION") or os.getenv("SMARTFLO_API_TOKEN", "")
    if token and not token.startswith("Bearer "):
        return f"Bearer {token}"
    return token


def _get_did() -> str:
    return os.getenv("SMARTFLO_DID", "").strip()


def _record_call(
    internal_id: str,
    destination: str,
    agent_number: str,
    campaign: str,
    name: Optional[str] = None,
    note: Optional[str] = None,
) -> Dict[str, Any]:
    entry = {
        "id": internal_id,
        "destination": destination,
        "agent_number": agent_number,
        "campaign": campaign,
        "name": name or "",
        "note": note or "",
        "status": "queued",
        "call_id": None,
        "initiated_at": datetime.now().isoformat(),
        "updated_at": datetime.now().isoformat(),
        "error": None,
    }
    _call_registry[internal_id] = entry
    return entry


async def _broadcast(event: Dict[str, Any]) -> None:
    """Push a JSON event to all connected WebSocket clients."""
    dead: List[WebSocket] = []
    for ws in _ws_clients:
        try:
            await ws.send_json(event)
        except Exception:
            dead.append(ws)
    for ws in dead:
        _ws_clients.remove(ws)


async def _trigger_smartflo_call(
    destination: str,
    agent_number: str,
    caller_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Make a single click-to-call request to Smartflo. Returns API response dict."""
    auth = _get_auth_header()
    if not auth:
        raise ValueError("SMARTFLO_AUTHORIZATION / SMARTFLO_API_TOKEN not set in .env")

    payload: Dict[str, Any] = {
        "agent_number": agent_number,
        "destination_number": destination,
    }
    if caller_id:
        payload["caller_id"] = caller_id

    headers = {
        "Authorization": auth,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
        async with session.post(
            SMARTFLO_CLICK_TO_CALL_URL, json=payload, headers=headers
        ) as resp:
            body = await resp.text()
            try:
                data = json.loads(body)
            except json.JSONDecodeError:
                data = {"raw": body}
            return {"status_code": resp.status, "data": data}


# ── Routes ────────────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def serve_dashboard():
    html_file = STATIC_DIR / "outbound.html"
    if html_file.exists():
        return HTMLResponse(content=html_file.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h1>outbound.html not found in static/</h1>", status_code=404)


@app.post("/api/outbound/call")
async def trigger_single_call(req: SingleCallRequest):
    agent_number = req.agent_number or _get_did()
    if not agent_number:
        raise HTTPException(
            status_code=422,
            detail="agent_number not provided and SMARTFLO_DID not set in .env",
        )

    internal_id = uuid.uuid4().hex
    entry = _record_call(
        internal_id=internal_id,
        destination=req.destination,
        agent_number=agent_number,
        campaign=req.campaign or "Admission Outreach",
        note=req.note,
    )
    await _broadcast({"type": "call_queued", "call": entry})

    try:
        result = await _trigger_smartflo_call(
            destination=req.destination,
            agent_number=agent_number,
            caller_id=req.caller_id,
        )
        sc = result["status_code"]
        data = result["data"]

        if sc in (200, 201):
            # Smartflo returns call_id in the response
            smartflo_call_id = (
                data.get("call_id")
                or data.get("callId")
                or data.get("id")
                or ""
            )
            entry.update(
                status="initiated",
                call_id=str(smartflo_call_id),
                updated_at=datetime.now().isoformat(),
            )
            logger.info(f"Outbound call initiated: {req.destination} → call_id={smartflo_call_id}")
        else:
            error_msg = str(data)
            entry.update(
                status="failed",
                error=error_msg,
                updated_at=datetime.now().isoformat(),
            )
            logger.warning(f"Smartflo API error {sc}: {error_msg}")

    except Exception as exc:
        entry.update(
            status="failed",
            error=str(exc),
            updated_at=datetime.now().isoformat(),
        )
        logger.error(f"Call trigger exception: {exc}")

    await _broadcast({"type": "call_updated", "call": entry})
    return entry


@app.post("/api/outbound/batch")
async def trigger_batch_calls(req: BatchCallRequest):
    agent_number = req.agent_number or _get_did()
    if not agent_number:
        raise HTTPException(
            status_code=422,
            detail="agent_number not provided and SMARTFLO_DID not set in .env",
        )

    # Queue all entries immediately, then fire them with delay in background
    entries = []
    for item in req.entries:
        internal_id = uuid.uuid4().hex
        entry = _record_call(
            internal_id=internal_id,
            destination=item.destination,
            agent_number=agent_number,
            campaign=req.campaign or "Admission Outreach",
            name=item.name,
            note=item.note,
        )
        entries.append(entry)
        await _broadcast({"type": "call_queued", "call": entry})

    async def _fire_batch():
        for i, entry in enumerate(entries):
            if i > 0:
                await asyncio.sleep(req.delay_seconds)
            try:
                result = await _trigger_smartflo_call(
                    destination=entry["destination"],
                    agent_number=agent_number,
                )
                sc = result["status_code"]
                data = result["data"]
                if sc in (200, 201):
                    smartflo_call_id = (
                        data.get("call_id")
                        or data.get("callId")
                        or data.get("id")
                        or ""
                    )
                    entry.update(
                        status="initiated",
                        call_id=str(smartflo_call_id),
                        updated_at=datetime.now().isoformat(),
                    )
                else:
                    entry.update(
                        status="failed",
                        error=str(data),
                        updated_at=datetime.now().isoformat(),
                    )
            except Exception as exc:
                entry.update(
                    status="failed",
                    error=str(exc),
                    updated_at=datetime.now().isoformat(),
                )
            await _broadcast({"type": "call_updated", "call": entry})

    asyncio.create_task(_fire_batch())
    return {"queued": len(entries), "calls": entries}


@app.post("/api/outbound/upload-csv")
async def upload_csv(
    file: UploadFile = File(...),
    agent_number: Optional[str] = None,
    campaign: Optional[str] = "Admission Outreach",
    delay_seconds: float = 30.0,
):
    """Accept a CSV with columns: destination, name (opt), note (opt)."""
    content = await file.read()
    try:
        text = content.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text))
        entries = []
        for row in reader:
            dest = (
                row.get("destination")
                or row.get("phone")
                or row.get("mobile")
                or row.get("number")
                or ""
            ).strip()
            if not dest:
                continue
            entries.append(
                BatchCallEntry(
                    destination=dest,
                    name=(row.get("name") or "").strip() or None,
                    note=(row.get("note") or "").strip() or None,
                )
            )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"CSV parse error: {exc}")

    if not entries:
        raise HTTPException(status_code=400, detail="No valid rows found in CSV")

    return await trigger_batch_calls(
        BatchCallRequest(
            entries=entries,
            agent_number=agent_number,
            campaign=campaign,
            delay_seconds=delay_seconds,
        )
    )


@app.get("/api/outbound/history")
async def get_call_history():
    """Return in-memory call registry plus any saved transcript files."""
    calls = list(_call_registry.values())

    # Also surface completed transcripts from recordings dir
    transcripts = []
    for f in sorted(RECORDINGS_DIR.glob("transcript_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:50]:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            transcripts.append({"file": f.name, "entries": len(data)})
        except Exception:
            pass

    return {"calls": calls, "transcript_count": len(transcripts), "transcripts": transcripts}


@app.get("/api/outbound/call/{internal_id}")
async def get_call_status(internal_id: str):
    entry = _call_registry.get(internal_id)
    if not entry:
        raise HTTPException(status_code=404, detail="Call not found")
    return entry


@app.get("/api/outbound/config")
async def get_config():
    """Return current config (masked) for the UI to display."""
    did = _get_did()
    auth = _get_auth_header()
    return {
        "did_configured": bool(did),
        "did_masked": f"***{did[-4:]}" if len(did) >= 4 else ("not set"),
        "auth_configured": bool(auth),
    }


# ── WebSocket for live status push ───────────────────────────────────────────

@app.websocket("/ws/status")
async def status_websocket(websocket: WebSocket):
    await websocket.accept()
    _ws_clients.append(websocket)
    try:
        # Send current state immediately on connect
        await websocket.send_json({
            "type": "init",
            "calls": list(_call_registry.values()),
        })
        while True:
            # Keep connection alive — client pings as needed
            try:
                await asyncio.wait_for(websocket.receive_text(), timeout=30.0)
            except asyncio.TimeoutError:
                await websocket.send_json({"type": "ping"})
    except WebSocketDisconnect:
        pass
    finally:
        if websocket in _ws_clients:
            _ws_clients.remove(websocket)


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    uvicorn.run(
        "app.outbound_server:app",
        host="0.0.0.0",
        port=8010,
        reload=False,
        log_level="info",
    )
