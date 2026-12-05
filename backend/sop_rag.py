import math
import re
from typing import Any

SOP_DOCUMENTS = [
    {
        "clause_id": "Safety Clause 4.2",
        "category": "Electrical Safety",
        "title": "Exposed Live Conduits & Temporary Site Wiring",
        "rule": (
            "All temporary site electrical conduits and distribution lines must be double-insulated, "
            "routed at least 2.4m overhead or inside rigid PVC sleeves. Any exposed, loose, or "
            "uninsulated wiring in active work bays is a HIGH severity violation requiring immediate "
            "NCR dispatch, electrical isolation, and notification to the Electrical Lead."
        ),
        "severity": "HIGH",
        "owner": "Electrical Lead",
    },
    {
        "clause_id": "BOQ-MAT-101",
        "category": "Material & Cement Ledger",
        "title": "UltraTech OPC 53 Grade Cement Delivery & Storage",
        "rule": (
            "Approved BOQ allocation for Bay 2 is 400 bags of UltraTech OPC 53 cement. "
            "Each delivery challan must specify vendor name, challan number, and bag count. "
            "Deliveries exceeding 400 total bags require Project Manager variance approval. "
            "Store bags on raised wooden pallets 150mm above damp ground."
        ),
        "severity": "MEDIUM",
        "owner": "Site Inventory Lead",
    },
    {
        "clause_id": "Structural Clause 7.1",
        "category": "Rebar & Concrete QA",
        "title": "TMT 12mm Rebar Spacing & Cover Block Inspection",
        "rule": (
            "Slab reinforcement bars (TMT 12mm Fe-550D) must maintain 150mm center-to-center spacing "
            "with 25mm concrete cover blocks before shuttering pour. Spacing deviation beyond ±10mm "
            "or missing cover blocks triggers a HIGH severity NCR and holds concrete pour."
        ),
        "severity": "HIGH",
        "owner": "Structural QA Lead",
    },
    {
        "clause_id": "Safety Clause 2.8",
        "category": "PPE & Working at Height",
        "title": "Mandatory PPE & Full-Body Harness Compliance",
        "rule": (
            "Hard hats, high-visibility vests, and steel-toe boots are mandatory across all bays. "
            "Work above 1.8m requires double-lanyard fall-arrest harnesses anchored to certified lifelines. "
            "Missing PPE triggers a MEDIUM severity NCR; missing harness above 1.8m is HIGH severity."
        ),
        "severity": "HIGH",
        "owner": "HSE Safety Officer",
    },
    {
        "clause_id": "BOQ-MAT-204",
        "category": "Material & Aggregates",
        "title": "River Sand & 20mm Coarse Aggregate Receipt Verification",
        "rule": (
            "Approved BOQ limit for River Sand is 50 cubic meters (m3). "
            "Verify truck volume measurement and silt content under 6% before committing receipt to ledger."
        ),
        "severity": "LOW",
        "owner": "Site Inventory Lead",
    },
]


def _tokenize(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def search_sop_rag(query: str, top_k: int = 2) -> list[dict[str, Any]]:
    q_tokens = _tokenize(query)
    scored = []
    for doc in SOP_DOCUMENTS:
        haystack = f"{doc['clause_id']} {doc['category']} {doc['title']} {doc['rule']}"
        d_tokens = _tokenize(haystack)
        overlap = len(q_tokens & d_tokens)
        score = overlap / math.sqrt(max(len(d_tokens), 1))
        scored.append((score, doc))
    scored.sort(key=lambda item: item[0], reverse=True)
    matches = [doc for score, doc in scored[:top_k] if score > 0]
    return matches if matches else [SOP_DOCUMENTS[0]]