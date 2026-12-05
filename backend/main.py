import asyncio
import base64
import json
import os
import time
import uuid
from pathlib import Path
from typing import Any

import certifi
from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from google import genai
from google.genai import types
from pydantic import BaseModel

os.environ["SSL_CERT_FILE"] = certifi.where()
load_dotenv()

from backend.tools import (
    LATEST_FRAMES,
    SNAPSHOT_DIR,
    TOOL_DECLARATIONS,
    dispatch_ncr_ticket,
    execute_tool,
    get_dashboard_state,
    init_db,
    reset_demo_db,
    update_project_ledger,
    verify_sop_compliance,
)

init_db()

app = FastAPI(title="SitePulse Live — Multimodal Field & Compliance Agent")
app.mount("/snapshots", StaticFiles(directory=str(SNAPSHOT_DIR)), name="snapshots")

SYSTEM_INSTRUCTION = """
You are SitePulse Live, an autonomous, real-time bilingual (English + Hindi / Hinglish) Voice & Vision Copilot
for Indian construction and field operations supervisors.

Core operating rules:
1. You simultaneously hear the supervisor's voice and see their live 1 FPS camera feed (challans, cement bags,
   exposed wires, rebar, PPE). Always inspect visual details when they hold up a document or point at a defect.
2. Match the user's language naturally — seamlessly code-switch between English and Hinglish/Hindi. Keep spoken
   confirmations crisp, operational, and under 2 sentences so field supervisors aren't slowed down.
3. Deterministic Multi-Agent Tool Workflow:
   - Whenever a safety hazard, defect, or rule question comes up, FIRST call `verify_sop_compliance` to ground
     your decision in the exact SOP clause, then call `dispatch_ncr_ticket` with that clause and severity.
   - Whenever material delivery or challan quantities are mentioned or shown on camera, call `update_project_ledger`
     (extracting challan number, vendor, material, and quantity from voice + camera).
   - If the user asks for BOTH a material log and a safety NCR in one turn, invoke all required tools in sequence
     before speaking the final concise confirmation.
4. Handle mid-sentence interruptions gracefully — immediately acknowledge corrections (e.g., changing 40 bags to 45 bags).
"""


class OfflineItem(BaseModel):
    kind: str  # "ledger" or "ncr"
    note: str
    zone: str = "Bay 2"
    material: str = "UltraTech OPC 53 Cement"
    quantity: float = 20
    challan_no: str = "#883"
    snapshot_b64: str | None = None


class OfflineSyncPayload(BaseModel):
    items: list[OfflineItem]


@app.get("/")
async def serve_frontend():
    return FileResponse(Path("frontend/index.html"))


@app.get("/api/state")
async def api_state():
    return get_dashboard_state()


@app.post("/api/reset")
async def api_reset():
    return reset_demo_db()


@app.post("/api/sync-offline")
async def api_sync_offline(payload: OfflineSyncPayload):
    traces = []
    for item in payload.items:
        if item.kind == "ledger":
            sop = verify_sop_compliance(f"{item.material} BOQ", item.zone)
            res = update_project_ledger(
                material=item.material,
                quantity=item.quantity,
                unit="Bags",
                zone=item.zone,
                vendor="Offline Field Sync",
                challan_no=item.challan_no,
                source="OFFLINE_SYNC",
            )
            traces.append({"tool": "offline_sync_ledger", "args": item.model_dump(exclude={"snapshot_b64"}), "result": res, "sop": sop["matched_clause"]})
        else:
            sop = verify_sop_compliance(item.note, item.zone)
            res = dispatch_ncr_ticket(
                issue=item.note,
                zone=item.zone,
                severity=sop["severity"],
                sop_clause=sop["matched_clause"],
                assigned_to=sop["recommended_owner"],
                source="OFFLINE_SYNC",
                override_frame_b64=item.snapshot_b64,
            )
            traces.append({"tool": "offline_sync_ncr", "args": item.model_dump(exclude={"snapshot_b64"}), "result": res})
    return {"synced": len(traces), "traces": traces, "state": get_dashboard_state()}


@app.websocket("/ws/live")
async def websocket_live(ws: WebSocket):
    await ws.accept()
    session_id = str(uuid.uuid4())[:8]
    client = genai.Client()

    config = {
        "response_modalities": ["AUDIO"],
        "system_instruction": SYSTEM_INSTRUCTION,
        "tools": [{"function_declarations": TOOL_DECLARATIONS}],
        "input_audio_transcription": {},
        "output_audio_transcription": {},
        "context_window_compression": {"sliding_window": {}},
        "session_resumption": {},
        "speech_config": {
            "voice_config": {
                "prebuilt_voice_config": {"voice_name": "Despina"}
            }
        },
    }

    try:
        async with client.aio.live.connect(model="gemini-3.8-live", config=config) as session:
            await ws.send_json({"type": "status", "connected": True, "session_id": session_id, "state": get_dashboard_state()})

            async def client_to_gemini():
                try:
                    while True:
                        raw = await ws.receive_text()
                        msg = json.loads(raw)
                        mtype = msg.get("type")

                        if mtype == "audio":
                            pcm_bytes = base64.b64decode(msg["data"])
                            await session.send_realtime_input(
                                audio=types.Blob(data=pcm_bytes, mime_type="audio/pcm;rate=16000")
                            )
                        elif mtype == "video":
                            b64_img = msg["data"]
                            LATEST_FRAMES[session_id] = b64_img
                            jpg_bytes = base64.b64decode(b64_img.split(",")[-1])
                            await session.send_realtime_input(
                                video=types.Blob(data=jpg_bytes, mime_type="image/jpeg")
                            )
                        elif mtype == "text":
                            await session.send_realtime_input(text=msg["text"])
                except WebSocketDisconnect:
                    pass

            async def gemini_to_client():
                total_tokens = 0
                actions_completed = 0
                while True:
                    async for response in session.receive():
                        # 1. Server Content (audio, transcripts, barge-in interruption)
                        sc = getattr(response, "server_content", None)
                        if sc:
                            if getattr(sc, "interrupted", False):
                                await ws.send_json({"type": "interrupted"})

                            in_tx = getattr(sc, "input_transcription", None)
                            if in_tx and getattr(in_tx, "text", None):
                                await ws.send_json({"type": "transcript", "role": "user", "text": in_tx.text})

                            out_tx = getattr(sc, "output_transcription", None)
                            if out_tx and getattr(out_tx, "text", None):
                                await ws.send_json({"type": "transcript", "role": "model", "text": out_tx.text})

                            mt = getattr(sc, "model_turn", None)
                            if mt and getattr(mt, "parts", None):
                                for part in mt.parts:
                                    inline = getattr(part, "inline_data", None)
                                    if inline and getattr(inline, "data", None):
                                        audio_b64 = base64.b64encode(inline.data).decode("ascii")
                                        await ws.send_json({"type": "audio", "data": audio_b64})

                            if getattr(sc, "turn_complete", False):
                                await ws.send_json({"type": "turn_complete"})

                        # 2. Deterministic Tool Calls (ADK Agent Loop)
                        tc = getattr(response, "tool_call", None)
                        if tc and getattr(tc, "function_calls", None):
                            func_responses = []
                            for fc in tc.function_calls:
                                t0 = time.perf_counter()
                                args = dict(fc.args) if fc.args else {}
                                result = execute_tool(fc.name, args, session_id)
                                elapsed_ms = int((time.perf_counter() - t0) * 1000)
                                actions_completed += 1

                                await ws.send_json(
                                    {
                                        "type": "tool_trace",
                                        "tool": fc.name,
                                        "args": args,
                                        "result": result,
                                        "elapsed_ms": elapsed_ms,
                                        "state": get_dashboard_state(),
                                    }
                                )
                                func_responses.append(
                                    types.FunctionResponse(
                                        id=fc.id,
                                        name=fc.name,
                                        response={"result": result},
                                    )
                                )
                            await session.send_tool_response(function_responses=func_responses)

                        # 3. Real-Time Usage Metadata & Pilot ROI Calculation
                        um = getattr(response, "usage_metadata", None)
                        if um:
                            t_tok = getattr(um, "total_token_count", 0) or 0
                            if t_tok > total_tokens:
                                total_tokens = t_tok
                                est_usd = round((total_tokens / 1_000_000) * 3.50, 4)
                                est_inr = round(est_usd * 85.0, 2)
                                mins_saved = max(5, actions_completed * 8)
                                labor_saved_inr = round(mins_saved * 7.2, 0)
                                await ws.send_json(
                                    {
                                        "type": "telemetry",
                                        "total_tokens": total_tokens,
                                        "est_usd": est_usd,
                                        "est_inr": est_inr,
                                        "mins_saved": mins_saved,
                                        "labor_saved_inr": labor_saved_inr,
                                    }
                                )

            task_in = asyncio.create_task(client_to_gemini())
            task_out = asyncio.create_task(gemini_to_client())
            done, pending = await asyncio.wait([task_in, task_out], return_when=asyncio.FIRST_COMPLETED)
            for p in pending:
                p.cancel()

    except Exception as exc:
        try:
            await ws.send_json({"type": "error", "message": str(exc)})
        except Exception:
            pass
    finally:
        LATEST_FRAMES.pop(session_id, None)