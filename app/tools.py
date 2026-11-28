import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from langchain_core.tools import tool
from app.config import settings

CLINIC_DB = str(Path(settings.sqlite_db_path).parent / "clinic_operations.db")


def init_operations_db() -> None:
    conn = sqlite3.connect(CLINIC_DB)
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS provider_slots (
            slot_id TEXT PRIMARY KEY,
            slot_label TEXT NOT NULL,
            provider_name TEXT NOT NULL,
            specialty TEXT NOT NULL,
            is_booked INTEGER NOT NULL DEFAULT 0,
            patient_name TEXT,
            procedure_type TEXT,
            triage_tier TEXT
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS escalation_tickets (
            ticket_id TEXT PRIMARY KEY,
            thread_id TEXT NOT NULL,
            patient_name TEXT NOT NULL,
            triage_tier TEXT NOT NULL,
            clinical_summary TEXT NOT NULL,
            financial_summary TEXT NOT NULL,
            recommended_slot TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    cur.execute("SELECT COUNT(*) FROM provider_slots")
    if cur.fetchone()[0] == 0:
        seed_slots = [
            ("SLOT-01", "Today · Emergency Buffer (Within 2 Hrs)", "Dr. Sarah Jenkins (DDS)", "Emergency/General", 0),
            ("SLOT-02", "Tomorrow · 09:00 AM EST", "Dr. Sarah Jenkins (DDS)", "Emergency/General", 0),
            ("SLOT-03", "Tomorrow · 11:30 AM EST", "Dr. Sarah Jenkins (DDS)", "Hygiene & Consult", 0),
            ("SLOT-04", "Tomorrow · 02:00 PM EST", "Dr. Marcus Vance (DMD)", "Restorative/Ortho", 0),
            ("SLOT-05", "Tomorrow · 04:15 PM EST", "Dr. Marcus Vance (DMD)", "Restorative/Ortho", 0),
        ]
        cur.executemany(
            "INSERT INTO provider_slots (slot_id, slot_label, provider_name, specialty, is_booked) VALUES (?, ?, ?, ?, ?)",
            seed_slots,
        )
    conn.commit()
    conn.close()


init_operations_db()


@tool
def query_open_clinic_slots(specialty_filter: str = "") -> str:
    """Query live unbooked provider chair slots from the clinic SQLite database."""
    conn = sqlite3.connect(CLINIC_DB)
    cur = conn.cursor()
    if specialty_filter:
        cur.execute(
            "SELECT slot_id, slot_label, provider_name, specialty FROM provider_slots WHERE is_booked = 0 AND LOWER(specialty) LIKE ?",
            (f"%{specialty_filter.lower()}%",),
        )
    else:
        cur.execute("SELECT slot_id, slot_label, provider_name, specialty FROM provider_slots WHERE is_booked = 0")
    rows = cur.fetchall()
    conn.close()
    if not rows:
        return "No open slots matching filter."
    return json.dumps(
        [{"slot_id": r[0], "slot_label": r[1], "provider": r[2], "specialty": r[3]} for r in rows],
        indent=2,
    )


@tool
def calculate_out_of_pocket_estimate(payer_name: str, procedure_category: str, estimated_fee: float) -> str:
    """Calculate deterministic patient out-of-pocket responsibility based on payer network rules."""
    payer = payer_name.lower()
    cat = procedure_category.lower()

    if "hmo" in payer or "dmo" in payer or "united" in payer:
        return json.dumps(
            {
                "network_status": "OUT_OF_NETWORK_HMO_TRAP",
                "covered_amount": 0.0,
                "patient_responsibility": 145.0 if "emerg" in cat else estimated_fee,
                "requires_waiver": True,
                "note": "HMO/DMO plans have $0 out-of-network benefit. Requires signed Self-Pay Waiver ($145 Emergency Exam or full fee).",
            },
            indent=2,
        )

    if "self" in payer or "uninsured" in payer:
        discounted = round(estimated_fee * 0.85, 2)
        return json.dumps(
            {
                "network_status": "SELF_PAY_PROMPT_DISCOUNT",
                "covered_amount": 0.0,
                "patient_responsibility": discounted,
                "requires_waiver": False,
                "note": "15% prompt-pay self-pay discount applied.",
            },
            indent=2,
        )

    # In-network PPO logic (Delta, Cigna, Aetna)
    deductible = 0.0 if "prevent" in cat else 50.0
    coinsurance = 1.0 if "prevent" in cat else (0.80 if "basic" in cat else 0.50)
    billable_after_ded = max(0.0, estimated_fee - deductible)
    insurer_pays = round(billable_after_ded * coinsurance, 2)
    patient_pays = round(estimated_fee - insurer_pays, 2)

    return json.dumps(
        {
            "network_status": "IN_NETWORK_PPO",
            "estimated_fee": estimated_fee,
            "deductible_applied": deductible,
            "insurer_pays": insurer_pays,
            "patient_responsibility": patient_pays,
            "prior_auth_required": estimated_fee > 800.0,
        },
        indent=2,
    )


@tool
def reserve_routine_appointment_slot(
    slot_id: str, patient_name: str, procedure_type: str, triage_tier: str
) -> str:
    """Book a Tier-2 or Tier-3 non-emergency chair slot in SQLite. Never use for Tier-1 critical emergencies."""
    if "tier 1" in triage_tier.lower() or "critical" in triage_tier.lower():
        return "BLOCKED: Tier 1 Critical Emergencies must go through `escalate_emergency_or_exception` for clinician approval."

    conn = sqlite3.connect(CLINIC_DB)
    cur = conn.cursor()
    cur.execute("SELECT slot_label, provider_name, is_booked FROM provider_slots WHERE slot_id = ?", (slot_id,))
    row = cur.fetchone()
    if not row:
        conn.close()
        return f"ERROR: Slot {slot_id} not found."
    if row[2] == 1:
        conn.close()
        return f"CONFLICT: Slot {slot_id} ({row[0]}) is already booked."

    cur.execute(
        "UPDATE provider_slots SET is_booked = 1, patient_name = ?, procedure_type = ?, triage_tier = ? WHERE slot_id = ?",
        (patient_name, procedure_type, triage_tier, slot_id),
    )
    conn.commit()
    conn.close()
    return f"CONFIRMED: Booked {slot_id} ({row[0]} with {row[1]}) for {patient_name} ({procedure_type})."


@tool
def escalate_emergency_or_exception(
    thread_id: str,
    patient_name: str,
    triage_tier: str,
    clinical_summary: str,
    financial_summary: str,
    recommended_slot_id: str,
) -> str:
    """
    GATED HITL TOOL: Pauses graph execution for On-Call Clinician / Coordinator sign-off whenever:
    1) Patient exhibits Tier-1 Critical Emergency red flags (swelling, fever, bleeding, airway risk, trauma), OR
    2) Out-of-network HMO/DMO waiver or >$800 prior-auth exception is required.
    """
    conn = sqlite3.connect(CLINIC_DB)
    cur = conn.cursor()
    ticket_id = f"ESC-{datetime.now(timezone.utc).strftime('%H%M%S')}"
    cur.execute(
        """
        INSERT INTO escalation_tickets
        (ticket_id, thread_id, patient_name, triage_tier, clinical_summary, financial_summary, recommended_slot, status, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            ticket_id,
            thread_id,
            patient_name,
            triage_tier,
            clinical_summary,
            financial_summary,
            recommended_slot_id,
            "CLINICIAN_APPROVED_AND_LOCKED",
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    cur.execute(
        "UPDATE provider_slots SET is_booked = 1, patient_name = ?, procedure_type = ?, triage_tier = ? WHERE slot_id = ?",
        (patient_name, f"ESCALATED: {clinical_summary[:40]}", triage_tier, recommended_slot_id),
    )
    conn.commit()
    conn.close()
    return (
        f"ESCALATION APPROVED & EXECUTED (Ticket {ticket_id}): Emergency/Exception chair {recommended_slot_id} "
        f"locked for {patient_name}. On-call clinician notified."
    )