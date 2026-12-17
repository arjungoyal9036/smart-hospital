"""Pharmacy Safety Agent (AG-5, autonomy L1 - pharmacist approves or overrides with a reason).

On PrescriptionIssued (and on demand) it checks drug-drug interactions (new items and the patient's other
recent medicines), allergy conflicts, maximum daily doses and stock, and attaches warnings - each citing its
knowledge-base source - to the pharmacy verification queue. The checks are deterministic rules keyed to the
cited reference sections; retrieval supplies the passage text that is shown to the pharmacist."""
from __future__ import annotations

from agents import rag
from agents.shared.base import create_agent_app
from agents.shared.mcp_client import ToolError, call_tool
from common.auth import service_token
from common.db import Database, declarative_base, platform_tables
from common.events import PoisonMessage
from common.logging import log

AGENT, SERVICE = "pharmacy_safety", "pharmacy-safety-agent"
Base = declarative_base()
_, ProcessedEvent, _, FailedWork = platform_tables(Base)
db = Database(SERVICE)
Base.metadata.create_all(db.engine)

INTERACTIONS = [  # (class/drug A, class/drug B, severity, source code)
    ({"anticoagulant"}, {"antiplatelet", "nsaid"}, "major", "INT-001"),
    ({"anticoagulant"}, {"macrolide"}, "major", "INT-002"),
    ({"DR-009"}, {"DR-003"}, "contraindicated", "INT-003"),
    ({"ace_inhibitor"}, {"potassium_sparing_diuretic"}, "major", "INT-004"),
    ({"ssri"}, {"opioid"}, "major", "INT-005"),
    ({"nsaid"}, {"ace_inhibitor"}, "moderate", "INT-006"),
    ({"antiplatelet"}, {"nsaid"}, "moderate", "INT-007"),
]
ALLERGY = {"penicillin": ({"penicillin"}, "ALG-001"), "sulfonamide": ({"sulfonamide"}, "ALG-002"),
           "nsaid": ({"nsaid", "antiplatelet"}, "ALG-003"), "macrolide": ({"macrolide"}, "ALG-004")}


def _keys(item):
    return {item["drug_id"], item.get("drug_class", "")}


def review(rx: dict, allergies: list[str], other_meds: list[dict], drugs: dict, stock: list[dict]) -> list[dict]:
    items = [{**i, "drug_class": i.get("drug_class") or drugs.get(i["drug_id"], {}).get("drug_class", "")} for i in rx["items"]]
    warnings = []
    pool = items + [{**m, "_existing": True} for m in other_meds]
    seen = set()
    for _i, a in enumerate(items):
        for b in pool:
            if b is a or (b.get("_existing") and b["drug_id"] == a["drug_id"]):
                continue
            for ka, kb, sev, code in INTERACTIONS:
                if (_keys(a) & ka and _keys(b) & kb) or (_keys(a) & kb and _keys(b) & ka):
                    pair = tuple(sorted([a["drug_id"], b["drug_id"]])) + (code,)
                    if pair in seen:
                        continue
                    seen.add(pair)
                    src = rag.cite(code)
                    warnings.append({"type": "interaction", "severity": sev, "drugs": [a["drug_id"], b["drug_id"]],
                                     "message": f"{a.get('drug_name', a['drug_id'])} + {b.get('drug_name', b['drug_id'])}"
                                                f"{' (already prescribed)' if b.get('_existing') else ''}: {src['text'] if src else code}",
                                     "source": f"{src['id']} - {src['section']}" if src else code})
    for al in allergies:
        classes, code = ALLERGY.get(al.lower(), (set(), None))
        for it in items:
            if it["drug_class"] in classes:
                src = rag.cite(code)
                warnings.append({"type": "allergy", "severity": "contraindicated", "drugs": [it["drug_id"]],
                                 "message": f"Patient has a recorded {al} allergy; {it.get('drug_name', it['drug_id'])} conflicts. "
                                            f"{src['text'] if src else ''}", "source": f"{src['id']} - {src['section']}" if src else code})
    dose_src = rag.cite("DOSE-001")
    for it in items:
        mx = drugs.get(it["drug_id"], {}).get("max_daily_mg")
        daily = float(it["dose_mg"]) * int(it["frequency_per_day"])
        if mx and daily > mx:
            warnings.append({"type": "dose", "severity": "major", "drugs": [it["drug_id"]],
                             "message": f"{it.get('drug_name', it['drug_id'])}: {daily:g} mg/day exceeds the adult maximum of {mx} mg/day.",
                             "source": f"{dose_src['id']} - {dose_src['section']}" if dose_src else "DOSE-001"})
    st = {s["id"]: s for s in stock}
    for it in items:
        s = st.get(it["drug_id"])
        if s and s["stock"] < int(it.get("quantity") or 1):
            warnings.append({"type": "stock", "severity": "moderate", "drugs": [it["drug_id"]],
                             "message": f"{s['name']}: only {s['stock']} in stock for {it.get('quantity')} requested.",
                             "source": "pharmacy-service GET /v1/stock"})
    return warnings


def run_review(prescription_id: str, token: str) -> dict:
    rx = call_tool(AGENT, "get_prescription", {"prescription_id": prescription_id}, token)
    allergies = call_tool(AGENT, "get_allergies", {"patient_id": rx["patient_id"]}, token)["allergies"]
    meds = []
    for p in call_tool(AGENT, "get_medications", {"patient_id": rx["patient_id"]}, token):
        if p["prescription_id"] != prescription_id:
            meds += p["items"]
    drugs = {d["id"]: d for d in call_tool(AGENT, "list_drugs", {}, token)}
    stock = call_tool(AGENT, "check_stock", {"drug_ids": [i["drug_id"] for i in rx["items"]]}, token)
    warnings = review(rx, allergies, meds, drugs, stock)
    checked = ["interactions", "allergies", "max_daily_dose", "stock"]
    call_tool(AGENT, "attach_safety_review", {"prescription_id": prescription_id, "warnings": warnings, "checked": checked}, token)
    return {"prescription_id": prescription_id, "warnings": warnings, "checked": checked}


def on_prescription(s, e):
    d = e["data"]
    if not d.get("prescription_id"):
        raise PoisonMessage("PrescriptionIssued without prescription_id")
    try:
        r = run_review(d["prescription_id"], service_token(AGENT))
        log("pharmacy.review_attached", warnings=len(r["warnings"]))
    except ToolError as exc:
        if exc.code == "NOT_FOUND":  # pharmacy queue not populated yet -> retry by redelivery
            raise RuntimeError("prescription not yet in pharmacy queue")
        raise


def handle(skill, inp, ctx):
    if not inp.get("prescription_id"):
        return {"status": "error", "text": "prescription_id is required"}
    r = run_review(inp["prescription_id"], ctx.token)
    n = len(r["warnings"])
    return {**r, "status": "ok", "text": f"{n} warning{'s' if n != 1 else ''} attached for pharmacist review." if n else
            "No interaction, allergy, dose or stock issues found in the reference set."}


app = create_agent_app(AGENT, SERVICE, "Checks prescriptions for interactions, allergy conflicts, dose limits and stock.",
                       [{"id": "check_prescription", "name": "Prescription safety check",
                         "description": "prescription_id -> warnings with knowledge-base citations", "tags": ["pharmacy"]}],
                       handle, db=db, ProcessedEvent=ProcessedEvent, FailedWork=FailedWork,
                       consumers={"emr-events": {"PrescriptionIssued": on_prescription}}, autonomy="L1 (pharmacist decides)")
