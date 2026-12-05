# SitePulse Live — Multimodal Voice & Vision Agent for Field Operations

**Team Helium** | **Build with Google Gemini** (*PS 02: Voice-Driven Agentic Workflow Automation*)  
**Live Deployment (Google Cloud Run `us-central1`):** https://sitepulse-live-557404666847.us-central1.run.app/

## Problem
Frontline construction and site supervisors in India lose 2–3 hours/day to post-shift manual data entry across paper challans, WhatsApp, and English-only ERPs—leading to 12–18% margin leakage from unverified material deliveries and unlogged safety defects.

## Solution
**SitePulse Live** is a real-time bilingual (English + Hindi/Hinglish) Voice & Vision Agent powered by **Gemini 3.8 Live** via the **Gemini Enterprise Agent Platform API** (`us-central1`). Supervisors speak naturally while pointing their camera at delivery challans or site hazards to trigger grounded SOP verification, deterministic ERP ledger updates, and visual-proof NCR tickets in a single turn.

## Key Capabilities
- **Native Speech-to-Speech + 1 FPS Vision:** Full-duplex 16 kHz noise-suppressed PCM audio and glare-normalized 1 FPS camera streaming over WebSockets (`wss://`) with Semantic VAD mid-sentence barge-in.
- **Deterministic Multi-Agent Tool Loop:**
  - `verify_sop_compliance()`: Grounded RAG lookup over Indian construction safety SOPs and BOQ rules.
  - `update_project_ledger()`: Atomic upsert into SQLite with automatic 400-bag BOQ variance guardrails and mid-sentence correction handling.
  - `dispatch_ncr_ticket()`: Raises severity-tagged Non-Conformance Reports with live camera frame snapshots attached as audit evidence.
  - `get_inventory_summary()`: Authoritative live stock queries directly from SQLite.
- **Weak-Signal Offline Queue:** Browser `localStorage`-backed offline capture with camera snapshots and automatic batch sync (`/api/sync-offline`) when connectivity returns.
- **Production Governance & Live Pilot ROI:** Built-in `context_window_compression`, `session_resumption`, and real-time `usage_metadata` token, cloud cost (₹), and supervisor time-saved telemetry.

## Architecture & Tech Stack
- **AI & Orchestration:** Gemini 3.8 Live (`google-genai`), Gemini Enterprise Agent Platform API (`us-central1`), deterministic JSON function calling
- **Backend:** Python 3.11, FastAPI, Bidirectional WebSockets, SQLite
- **Frontend:** HTML5, AudioWorklet (16 kHz PCM capture / 24 kHz playback), WebRTC 1 FPS camera sampler
- **Cloud Infrastructure:** Google Cloud Run (`us-central1`, session affinity, 3600s WebSocket timeout)

## Project Structure
```text
sitepulse-live/
├── backend/
│   ├── main.py       # FastAPI server, Gemini 3.8 Live WebSocket bridge & offline sync API
│   ├── tools.py      # SQLite Ledger/NCR DB + deterministic tool schemas & handlers
│   └── sop_rag.py    # Indexed construction SOP & BOQ rules retriever
├── frontend/
│   └── index.html    # 3-pane SitePulse Live Operations Console
├── Dockerfile
└── requirements.txt
```

## Local Setup
1. **Create a virtual environment and install dependencies:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

2. **Configure `.env` with your Google Cloud project:**
```env
GOOGLE_CLOUD_PROJECT=your-gcp-project-id
GOOGLE_CLOUD_LOCATION=us-central1
GOOGLE_GENAI_USE_ENTERPRISE=True
```

3. **Authenticate and start the server:**
```bash
gcloud auth application-default login
uvicorn backend.main:app --reload --port 8000
```

Open `http://localhost:8000` in Chrome, grant Camera and Microphone access, and click **Start Live Stream**.