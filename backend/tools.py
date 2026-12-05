import base64
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from backend.sop_rag import search_sop_rag

DB_PATH = Path("sitepulse.db")
SNAPSHOT_DIR = Path("snapshots")
SNAPSHOT_DIR.mkdir(exist_ok=True)

# Latest 1 FPS camera frame (base64 JPEG) cached per active session for NCR visual proof
LATEST_FRAMES: dict[str, str] = {}

BOQ_LIMITS = {
    "cement": 400,
    "ultratech": 400,
    "tmt": 25,
    "sand": 50,
}


def init_db() -> None:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            challan_no TEXT,
            material TEXT NOT NULL,
            quantity REAL NOT NULL,
            unit TEXT NOT NULL,
            zone TEXT NOT NULL,
            vendor TEXT,
            status TEXT DEFAULT 'VERIFIED',
            source TEXT DEFAULT 'LIVE',
            created_at TEXT NOT NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS ncr_tickets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_code TEXT UNIQUE NOT NULL,
            zone TEXT NOT NULL,
            issue TEXT NOT NULL,
            severity TEXT NOT NULL,
            sop_clause TEXT NOT NULL,
            assigned_to TEXT NOT NULL,
            snapshot_url TEXT,
            status TEXT DEFAULT 'OPEN',
            source TEXT DEFAULT 'LIVE',
            created_at TEXT NOT NULL
        )
        """
    )
    # Seed baseline rows once so dashboard looks realistic immediately
    cur.execute("SELECT COUNT(*) FROM ledger")
    if cur.fetchone()[0] == 0:
        seed_ledger = [
            ("#880", "River Sand", 12, "m3", "Bay 1", "Deccan Aggregates", "VERIFIED", "SEED", "09:15 AM"),
            ("#881", "TMT 12mm Rebar", 2.5, "Tons", "Bay 2", "Vizag Steel Mart", "VERIFIED", "SEED", "10:05 AM"),
            ("#879", "UltraTech OPC 53 Cement", 300, "Bags", "Bay 2", "Sharma Traders", "VERIFIED", "SEED", "08:30 AM"),
        ]
        cur.executemany(
            "INSERT INTO ledger (challan_no, material, quantity, unit, zone, vendor, status, source, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            seed_ledger,
        )
    conn.commit()
    conn.close()


def get_dashboard_state() -> dict[str, Any]:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    ledger_rows = [dict(r) for r in cur.execute("SELECT * FROM ledger ORDER BY id DESC LIMIT 12").fetchall()]
    ncr_rows = [dict(r) for r in cur.execute("SELECT * FROM ncr_tickets ORDER BY id DESC LIMIT 8").fetchall()]
    cement_total = cur.execute(
        "SELECT COALESCE(SUM(quantity), 0) FROM ledger WHERE LOWER(material) LIKE '%cement%'"
    ).fetchone()[0]
    open_ncrs = cur.execute("SELECT COUNT(*) FROM ncr_tickets WHERE status = 'OPEN'").fetchone()[0]
    conn.close()
    return {
        "cement_total_bags": int(cement_total),
        "open_ncr_count": open_ncrs,
        "ledger": ledger_rows,
        "ncrs": ncr_rows,
    }


def reset_demo_db() -> dict[str, Any]:
    if DB_PATH.exists():
        DB_PATH.unlink()
    init_db()
    return get_dashboard_state()


# ---- Tool 1: Compliance Guard Sub-Agent (SOP & BOQ RAG) ----
def verify_sop_compliance(query: str, zone: str = "Bay 2") -> dict[str, Any]:
    matches = search_sop_rag(query, top_k=2)
    top = matches[0]
    return {
        "status": "CHECKED",
        "zone": zone,
        "matched_clause": top["clause_id"],
        "category": top["category"],
        "severity": top["severity"],
        "recommended_owner": top["owner"],
        "rule_summary": top["rule"],
        "all_matches": [m["clause_id"] for m in matches],
    }


# ---- Tool 2: Ledger Execution & Inventory Grounding Sub-Agents ----
def _normalize_zone(zone: str) -> str:
    z = zone.strip().upper().replace("-", " ")
    if z in {"B1", "BAY1", "BAY 1"}:
        return "Bay 1"
    if z in {"B2", "BAY2", "BAY 2"}:
        return "Bay 2"
    return zone.strip()


def _normalize_challan(challan_no: str) -> str:
    c = str(challan_no).strip()
    return c if c.startswith("#") else f"#{c}"


def get_inventory_summary(zone: str = "Bay 2", material: str = "cement") -> dict[str, Any]:
    norm_zone = _normalize_zone(zone)
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    total = cur.execute(
        "SELECT COALESCE(SUM(quantity), 0) FROM ledger WHERE LOWER(zone) = LOWER(?) AND LOWER(material) LIKE ?",
        (norm_zone, f"%{material.lower()}%"),
    ).fetchone()[0]
    conn.close()
    return {
        "zone": norm_zone,
        "material": material,
        "total_in_database": total,
        "unit": "Bags" if "cement" in material.lower() else "Units",
    }


def update_project_ledger(
    material: str,
    quantity: float,
    unit: str = "Bags",
    zone: str = "Bay 2",
    vendor: str = "Sharma Traders",
    challan_no: str = "#882",
    source: str = "LIVE",
) -> dict[str, Any]:
    norm_zone = _normalize_zone(zone)
    norm_challan = _normalize_challan(challan_no)
    now_str = datetime.now().strftime("%I:%M %p")

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    # Check if this challan already exists (UPSERT for barge-in corrections)
    existing = cur.execute(
        "SELECT id FROM ledger WHERE challan_no = ? AND LOWER(zone) = LOWER(?)",
        (norm_challan, norm_zone),
    ).fetchone()

    if existing:
        cur.execute(
            "UPDATE ledger SET material = ?, quantity = ?, unit = ?, vendor = ?, status = 'VERIFIED', created_at = ? WHERE id = ?",
            (material, quantity, unit, vendor, now_str, existing[0]),
        )
        action_type = "UPDATED_EXISTING_CHALLAN"
    else:
        cur.execute(
            "INSERT INTO ledger (challan_no, material, quantity, unit, zone, vendor, status, source, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 'VERIFIED', ?, ?)",
            (norm_challan, material, quantity, unit, norm_zone, vendor, source, now_str),
        )
        action_type = "INSERTED_NEW_CHALLAN"

    # Recalculate authoritative DB total & BOQ cap
    mat_key = "cement" if "cement" in material.lower() else material.lower()
    new_zone_total = cur.execute(
        "SELECT COALESCE(SUM(quantity), 0) FROM ledger WHERE LOWER(zone) = LOWER(?) AND LOWER(material) LIKE ?",
        (norm_zone, f"%{mat_key}%"),
    ).fetchone()[0]

    boq_flag, boq_note = "VERIFIED", "Within approved BOQ limit."
    for key, limit in BOQ_LIMITS.items():
        if key in mat_key and new_zone_total > limit:
            boq_flag = "BOQ_VARIANCE_FLAG"
            boq_note = f"Exceeds approved BOQ cap ({new_zone_total} > {limit} {unit}). Manager review required."
            cur.execute(
                "UPDATE ledger SET status = ? WHERE challan_no = ? AND LOWER(zone) = LOWER(?)",
                (boq_flag, norm_challan, norm_zone),
            )
            break

    conn.commit()
    conn.close()
    return {
        "action": action_type,
        "status": boq_flag,
        "challan_no": norm_challan,
        "material": material,
        "quantity_logged": quantity,
        "unit": unit,
        "zone": norm_zone,
        "updated_zone_total": new_zone_total,
        "boq_note": boq_note,
    }


# ---- Tool 3: Escalation Sub-Agent (NCR + Camera Snapshot) ----
def dispatch_ncr_ticket(
    issue: str,
    zone: str = "Bay 2 East",
    severity: str = "HIGH",
    sop_clause: str = "Safety Clause 4.2",
    assigned_to: str = "Electrical Lead",
    session_id: str = "default",
    source: str = "LIVE",
    override_frame_b64: str | None = None,
) -> dict[str, Any]:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    count = cur.execute("SELECT COUNT(*) FROM ncr_tickets").fetchone()[0]
    ticket_code = f"NCR-{104 + count}"

    snapshot_url = None
    frame_b64 = override_frame_b64 or LATEST_FRAMES.get(session_id)
    if frame_b64:
        try:
            raw_b64 = frame_b64.split(",")[-1]
            fname = f"{ticket_code.lower()}.jpg"
            (SNAPSHOT_DIR / fname).write_bytes(base64.b64decode(raw_b64))
            snapshot_url = f"/snapshots/{fname}"
        except Exception:
            snapshot_url = None

    now_str = datetime.now().strftime("%I:%M %p")
    cur.execute(
        "INSERT INTO ncr_tickets (ticket_code, zone, issue, severity, sop_clause, assigned_to, snapshot_url, status, source, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, 'OPEN', ?, ?)",
        (ticket_code, zone, issue, severity.upper(), sop_clause, assigned_to, snapshot_url, source, now_str),
    )
    conn.commit()
    conn.close()
    return {
        "status": "DISPATCHED",
        "ticket_code": ticket_code,
        "zone": zone,
        "issue": issue,
        "severity": severity.upper(),
        "sop_clause": sop_clause,
        "assigned_to": assigned_to,
        "snapshot_attached": bool(snapshot_url),
        "snapshot_url": snapshot_url,
    }


# Gemini Live Function Declarations (Strict Deterministic JSON Schemas)
TOOL_DECLARATIONS = [
    {
        "name": "verify_sop_compliance",
        "description": (
            "Search indexed Indian construction engineering SOPs, safety rules, and BOQ limits via RAG. "
            "Always call this BEFORE logging a compliance violation or verifying material/rebar/electrical rules."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": "What safety hazard, rebar spec, or material BOQ rule to check.",
                },
                "zone": {
                    "type": "STRING",
                    "description": "Site zone or bay (e.g., Bay 2, Bay 1).",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "update_project_ledger",
        "description": (
            "Commit a verified material delivery, inventory receipt, or challan entry into the live ERP project ledger "
            "with automatic BOQ cap checking."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "material": {"type": "STRING", "description": "Material name, e.g., UltraTech OPC 53 Cement"},
                "quantity": {"type": "NUMBER", "description": "Numeric quantity delivered, e.g., 40"},
                "unit": {"type": "STRING", "description": "Unit of measure, e.g., Bags, Tons, m3"},
                "zone": {"type": "STRING", "description": "Site zone, e.g., Bay 2"},
                "vendor": {"type": "STRING", "description": "Supplier name from voice or camera challan"},
                "challan_no": {"type": "STRING", "description": "Delivery challan number, e.g., #882"},
            },
            "required": ["material", "quantity"],
        },
    },
    {
        "name": "get_inventory_summary",
        "description": "Query SQLite for the exact total stock of a material in a zone. Always call this before answering total stock questions.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "zone": {"type": "STRING", "description": "Zone name, e.g., Bay 2"},
                "material": {"type": "STRING", "description": "Material keyword, e.g., cement"},
            },
            "required": ["zone"],
        },
    },
    {
        "name": "dispatch_ncr_ticket",
        "description": (
            "Create and dispatch a Non-Conformance Report (NCR) safety/quality ticket, automatically attaching "
            "the latest live camera frame snapshot as visual audit evidence."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "issue": {"type": "STRING", "description": "Concise description of the hazard or defect seen/reported"},
                "zone": {"type": "STRING", "description": "Site location, e.g., Bay 2 East"},
                "severity": {"type": "STRING", "description": "HIGH, MEDIUM, or LOW"},
                "sop_clause": {"type": "STRING", "description": "Matched SOP clause ID, e.g., Safety Clause 4.2"},
                "assigned_to": {"type": "STRING", "description": "Responsible lead, e.g., Electrical Lead"},
            },
            "required": ["issue", "severity", "sop_clause"],
        },
    },
]


def execute_tool(name: str, args: dict[str, Any], session_id: str) -> dict[str, Any]:
    if name == "verify_sop_compliance":
        return verify_sop_compliance(**args)
    if name == "update_project_ledger":
        return update_project_ledger(**args)
    if name == "get_inventory_summary":
        return get_inventory_summary(**args)
    if name == "dispatch_ncr_ticket":
        return dispatch_ncr_ticket(session_id=session_id, **args)
    return {"error": f"Unknown tool: {name}"}