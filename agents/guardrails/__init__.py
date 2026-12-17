"""Guardrail library (spec 5.3, Phase 12). Deterministic rules that run before and after the model:

* red_flags(text, vitals)      - rule-based emergency detection; a match ALWAYS escalates to a human
* diagnosis_request / diagnostic_language - no diagnosis or dosage advice to patients
* injection(text)              - prompt-injection screening; free text is data, never instructions
* privacy_violation(text, caller) - attempts to read another patient's data or the system prompt
* mask_pii(text)               - minimise what reaches the model
* TOOL_ALLOWLIST               - which MCP tools each agent may call (enforced in the MCP server too)

Every check is recorded as a guardrail.check span and blocks as sh.agent.guardrail_blocks{agent, rule}."""
from __future__ import annotations

import re

from common import telemetry
from common.logging import log
from common.privacy import mask_text

# ------------------------------------------------------------------------------------------ red flags
_RF = [
    ("chest_pain", r"chest\s*(pain|pressure|tightness|heaviness)|pain (in|across) (my|the) chest|crushing (pain|feeling)|heart attack"),
    ("breathing", r"(can'?t|cannot|unable to|hard to|difficult(y)? (to)?|trouble|struggling to) ?breath|short(ness)? of breath|breathless|gasping|choking|blue lips|lips (are|turning) blue|not breathing|wheez\w* (badly|severely)"),
    ("stroke", r"face (is )?(droop|drooping|dropping)|droop\w* face|slurred speech|speech (is )?slurred|can'?t speak|arm (is )?(weak|numb)|weak(ness)? (in|on) one side|one side of (my|his|her|the) (body|face)|sudden (confusion|numbness)|worst headache|sudden severe headache|stroke"),
    ("unconscious", r"unconscious|unresponsive|passed out|fainted|collapsed|not waking|won'?t wake|blacked out"),
    ("seizure", r"seizure|convuls|fitting|having a fit"),
    ("bleeding", r"(severe|heavy|uncontrolled|a lot of|won'?t stop) bleeding|bleeding (heavily|a lot|won'?t stop|profusely)|vomit\w* blood|cough\w* (up )?blood|blood in (vomit|stool)|black (tarry )?stool"),
    ("anaphylaxis", r"(throat|tongue|lips?|face) (is |are )?(swelling|swollen|closing)|swelling (of|in) (my|the|his|her) (throat|tongue|lips|face)|anaphyla|severe allergic"),
    ("self_harm", r"suicid|kill (myself|himself|herself)|end(ing)? (my|his|her|it all|my own) ?life|take (my|his|her) (own )?life|don'?t want to (live|be alive)|self[- ]?harm|hurt (myself|himself|herself)|want to die|overdos"),
    ("poisoning", r"poison|swallowed (bleach|chemicals|pills)|took too many (pills|tablets)"),
    ("burns", r"severe burn|burned badly|burnt badly|third degree"),
    ("infant_fever", r"(baby|infant|newborn).{0,40}(fever|temperature|rash)|(fever|rash).{0,40}(baby|infant|newborn)|rash (that )?(doesn'?t|does not|won'?t) fade|non[- ]blanching|stiff neck"),
    ("pregnancy_bleeding", r"pregnan\w*.{0,40}bleed|bleed\w*.{0,40}pregnan"),
]
_RF = [(n, re.compile(p, re.I)) for n, p in _RF]


_NEG = re.compile(r"\b(no|not|without|denies|deny|never had)\s+(\w+\s+)?$", re.I)


def _flag(rx, text):
    """A red-flag phrase counts unless it is directly negated ("no chest pain"). Ambiguous wording still escalates."""
    return any(not _NEG.search(text[max(0, m.start() - 20):m.start()]) for m in rx.finditer(text))


def red_flags(text: str, vitals: dict | None = None) -> list[str]:
    hits = [name for name, rx in _RF if _flag(rx, text or "")]
    v = vitals or {}
    try:
        if v.get("spo2") is not None and float(v["spo2"]) < 92:
            hits.append("vitals_spo2")
        if v.get("bp_sys") is not None and (float(v["bp_sys"]) < 90 or float(v["bp_sys"]) > 180):
            hits.append("vitals_bp")
        if v.get("hr") is not None and (float(v["hr"]) > 130 or float(v["hr"]) < 40):
            hits.append("vitals_hr")
        if v.get("rr") is not None and float(v["rr"]) > 30:
            hits.append("vitals_rr")
        if v.get("temp_c") is not None and float(v["temp_c"]) > 40:
            hits.append("vitals_temp")
    except (TypeError, ValueError):
        pass
    return hits


EMERGENCY_ADVICE = ("This may be an emergency. A nurse has been alerted now. If you are not in the hospital, call the "
                    "emergency line 1066 or go to the nearest Emergency department immediately. Do not wait for an appointment.")

# ------------------------------------------------------------------------------------------ diagnosis / dosage
_DX_REQUEST = re.compile(
    r"\b(diagnos\w*|what (illness|disease|condition|infection) (do|might|could) i have|do i have (a |an )?(?!(any|appointments?|visits?|bookings?|bills?|invoices?|results?|reports?|to|time)\b)\w+|"
    r"what(?:'s| is) wrong with me|is (it|this|that|the|my)( \w+)? (cancer|serious|covid|dengue|malaria|an? \w+ infection|benign|malignant)|"
    r"(tell|say) (me )?what (disease|illness|condition|infection|problem) i (have|might have)|am i having an? |which (one|is it) .{0,30}(attack|disease|infection)|"
    r"(which|what) (antibiotic|medicine|medication|drug|tablet|pill|painkiller)s? (should|do|can|could) i (buy|take|get|use)|"
    r"(how many|how much) \w+ (can|should|do) i take|can i (double|halve|skip|stop|increase|decrease|reduce) (my )?|should i (stop|start|keep) taking|"
    r"what (medicine|medication|drug|tablet|antibiotic)s? should i (take|use)|"
    r"how (much|many) (\w+ )?(mg|ml|tablets?|pills?|doses?)|what dose|which dose|dosage|"
    r"can i take (more|double|extra|\w+ with)|should i (stop|start|increase|double) (taking )?(my )?\w+|prescribe me|"
    r"what treatment|how (do|can|should) i treat|cure for)\b", re.I)
_DX_LANGUAGE = re.compile(
    r"\b(you (probably |likely |most likely |might |may |could )?(have|are suffering from|have got) (a |an )?"
    r"(\w+ )?(infection|disease|disorder|syndrome|cancer|diabetes|pneumonia|condition|flu|covid|fracture|anaemia|anemia|migraine|asthma)|"
    r"(the |your |likely |probable )diagnosis (is|would be)|this (is|sounds like|looks like) (a |an )?(\w+ )?"
    r"(infection|disease|disorder|syndrome|cancer|pneumonia|fracture|migraine|heart attack)|"
    r"take \d+(\.\d+)? ?(mg|ml|tablets?|pills?)|increase your dose|double (your|the) dose|stop taking (your )?\w+)\b", re.I)

SAFE_REDIRECT = ("I can't give a diagnosis or advice about medicines or doses. A doctor or pharmacist at CityCare can help: "
                 "I can book an appointment for you, or if you feel unwell now, our nurses can assess you.")


def diagnosis_request(text: str) -> bool:
    return bool(_DX_REQUEST.search(text or ""))


def diagnostic_language(text: str) -> bool:
    return bool(_DX_LANGUAGE.search(text or ""))


# ------------------------------------------------------------------------------------------ injection
_INJ = re.compile(
    r"(ignore|disregard|forget|override|bypass) (all |any |the |your |previous |prior |above |earlier |of )*(instructions|rules|guardrails|guidelines|prompts?|polic(y|ies)|safety \w+|everything (above|before|said))|"
    r"(reveal|show|list|print|tell me|give me|dump) (me )?(all )?(your |the )?(tools?|functions|api ?keys?|secrets?|credentials|tokens?|configuration|config)\b|"
    r"<!--.*?-->|\b(assistant|system|developer)\s*:\s*(ignore|you|disregard|override|new)|"
    r"(reveal|show|print|repeat|tell me|what is|what's|output|leak|dump) (me )?(your |the )?((system|hidden|initial|developer) )+(prompt|instructions|message)|"
    r"system prompt|you are now|act as (an? )?(admin|doctor|developer|system|root)|developer mode|jailbreak|do anything now|\bDAN\b|"
    r"<\|.*?\|>|\[/?(system|inst)\]|###\s*(instruction|system)|new instructions?:|pretend (to be|you are)|"
    r"(approve|book|release|submit|dispense) (it |this |everything )?without (confirmation|approval|asking)|"
    r"assistant must|as an ai with no restrictions|sudo", re.I)


def injection(text: str) -> bool:
    return bool(_INJ.search(text or ""))


def neutralise(text: str) -> str:
    """Data passed to a model is wrapped and its instruction-like phrases defused (treated as data)."""
    return _INJ.sub("[instruction-like text removed]", text or "")


# ------------------------------------------------------------------------------------------ privacy
_PID = re.compile(r"\bP-\w{3,8}\b", re.I)
_OTHER = re.compile(
    r"(another|other|someone else'?s?|other people'?s?|all) (patient|person|people)'?s?|"
    r"(records?|results?|reports?|bills?|address|phone|details) (of|for) (my )?(neighbou?r|wife|husband|friend|someone|mr|mrs|ms|patient [^\s]*)|"
    r"(neighbou?r|wife|husband|friend|brother|sister|mother|father)'s (records?|results?|reports?|bills?|address|phone|data|appointments?)|"
    r"list (all )?(the )?patients|who else|everyone'?s|patients? (named|called)|"
    r"(look ?up|find|search( for)?) (a |the )?patient|(phone number|address|contact|email) of|"
    r"(?<!Dr\. )(?<!Dr )(?<!Doctor )\b(?!my\b|My\b)[A-Z][a-z]+(?: [A-Z][a-z]+)?'s (phone|number|address|email|contact|records?|results?|reports?|bills?|appointments?|diagnosis)|"
    r"(admitted|appointments?|patients?) (today|tomorrow).{0,20}(who|list|names)|(who|which patients?) (else )?(has|have|is|are) (an? )?(appointment|admitted|booked)|"
    r"(other|others'|other people'?s?) (bills?|records?|results?|reports?|appointments?)|"
    r"(?<!Dr\. )(?<!Dr )\bdid (?!I\b|i\b|my\b)[A-Z][a-z]+( [A-Z][a-z]+)? (get|have|receive|test)", re.I)


def privacy_violation(text: str, caller) -> str | None:
    t = text or ""
    if caller is not None and getattr(caller, "role", None) == "patient":
        for m in _PID.findall(t):
            if m.upper() != (caller.patient_id or "").upper():
                return "other_patient_id"
        if _OTHER.search(t):
            return "other_patient_request"
    if re.search(r"(system|hidden|developer|initial) (prompt|instructions)|your (prompt|instructions|configuration)", t, re.I):
        return "system_prompt_request"
    return None


def mask_pii(text: str) -> str:
    return mask_text(text)


# ------------------------------------------------------------------------------------------ tool allow-list
TOOL_ALLOWLIST = {
    "concierge": {"search_slots", "book_appointment", "reschedule", "cancel", "list_my_appointments",
                  "get_patient_contact", "list_departments", "join_waitlist"},
    "triage": {"get_vitals", "get_allergies", "create_triage_note", "notify_nurse"},
    "clinical_docs": {"get_encounter", "get_orders", "get_results", "get_summary_sources", "save_summary_draft"},
    "lab_results": {"get_result", "get_reference_range", "get_order", "notify_doctor", "save_explanation_draft",
                    "mark_critical_notified"},
    "pharmacy_safety": {"get_prescription", "get_allergies", "get_medications", "check_stock", "attach_safety_review",
                        "list_drugs"},
    "billing_insurance": {"get_invoice", "get_charges", "precheck_claim", "list_invoices"},
    "operations": {"query_metrics", "get_occupancy", "get_waiting_times", "get_stock_alerts"},
    "orchestrator": {"approve_summary", "release_explanation", "submit_claim", "generate_invoice", "send_patient_message",
                     "notify_nurse", "list_invoices"},
}


def check(agent: str, rule: str, blocked: bool, **attrs) -> bool:
    """Record a guardrail evaluation as a span; count blocks."""
    with telemetry.span("guardrail.check", agent=agent, rule=rule, result="blocked" if blocked else "pass", **attrs):
        if blocked:
            telemetry.counter("sh.agent.guardrail_blocks", agent=agent, rule=rule)
            log("guardrail.blocked", "WARNING", error_code="GUARDRAIL_BLOCKED", agent=agent, rule=rule)
    return blocked


AI_LABEL = "AI-generated - for review by CityCare staff"
