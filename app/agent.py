from pathlib import Path
import aiosqlite
from langchain_groq import ChatGroq
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from deepagents import create_deep_agent, SubAgent
from deepagents.backends.filesystem import FilesystemBackend

from app.config import BASE_DIR, settings
from app.tools import (
    calculate_out_of_pocket_estimate,
    escalate_emergency_or_exception,
    query_open_clinic_slots,
    reserve_routine_appointment_slot,
)


def _read_kb(filename: str) -> str:
    path = Path(settings.kb_dir) / filename
    return path.read_text(encoding="utf-8") if path.exists() else ""


def build_llm() -> ChatGroq:
    return ChatGroq(
        api_key=settings.groq_api_key,
        model=settings.groq_model,
        temperature=0.0,
        max_tokens=1024,
        max_retries=1,
    )


def build_subagents() -> list[SubAgent]:
    triage_kb = _read_kb("clinical_triage_protocols.md")
    insurance_kb = _read_kb("insurance_payer_matrix.md")
    schedule_kb = _read_kb("provider_schedule_rules.md")

    return [
        SubAgent(
            name="clinical_triage_specialist",
            description="Classifies patient symptoms into Tier 1 Critical, Tier 2 Urgent, or Tier 3 Routine.",
            system_prompt=(
                f"You are a Clinical Dental Triage Specialist. Apply these exact rules:\n{triage_kb}\n\n"
                "Do not call any tools. Return ONLY 3 concise lines: "
                "1) Triage Tier, 2) Detected Red Flags, 3) Mandatory HITL Escalation (Yes/No)."
            ),
            tools=[],
        ),
        SubAgent(
            name="insurance_benefits_verifier",
            description="Checks payer network rules and computes exact out-of-pocket costs.",
            system_prompt=(
                f"You are a Dental Insurance Verifier. Apply these rules:\n{insurance_kb}\n\n"
                "Call `calculate_out_of_pocket_estimate` once, then return ONLY 3 concise lines: "
                "1) Network Status, 2) Patient Out-of-Pocket $, 3) Waiver or Prior-Auth Exception (Yes/No)."
            ),
            tools=[calculate_out_of_pocket_estimate],
        ),
        SubAgent(
            name="schedule_optimizer",
            description="Finds the optimal open SQLite chair slot for the triage tier.",
            system_prompt=(
                f"You are a Clinic Schedule Optimizer. Apply these rules:\n{schedule_kb}\n\n"
                "Call `query_open_clinic_slots` once, then return ONLY 2 concise lines: "
                "1) Recommended slot_id & time, 2) Assigned Provider."
            ),
            tools=[query_open_clinic_slots],
        ),
    ]


SUPERVISOR_SYSTEM_PROMPT = """You are the Clinical Intake & Operations Supervisor for BrightSmile Dental & Wellness.

Only call tools explicitly provided to you (`task`, `escalate_emergency_or_exception`, `reserve_routine_appointment_slot`, `write_file`). Never call `write_todos`.
Whenever calling `task`, ALWAYS include BOTH required JSON keys: `"subagent_type"` (exact name: `"clinical_triage_specialist"`, `"insurance_benefits_verifier"`, or `"schedule_optimizer"`) and `"description"`.

Execute this exact 3-step workflow:
1. **Delegate (`task`)**: Call `task` for `clinical_triage_specialist`, `insurance_benefits_verifier`, and `schedule_optimizer` to evaluate symptoms, insurance out-of-pocket cost, and open chair slots.
2. **Safety Gate (Strict Tier Rule)**:
   - ANY facial/cheek swelling, fever (>=100.4°F), uncontrolled bleeding, airway difficulty, or knocked-out tooth MUST be labeled `"Tier 1 Critical Emergency"` (never Tier 2), even if accompanied by a broken tooth.
   - Call `escalate_emergency_or_exception` ONLY if: (a) `triage_tier` is `"Tier 1 Critical Emergency"`, OR (b) payer is Out-of-Network HMO/DMO, OR (c) procedure cost is greater than $800.
   - For all clean Tier 2 or Tier 3 cases on In-Network PPO plans costing $800 or less (such as lost crown recementation with no swelling/fever), you MUST call `reserve_routine_appointment_slot` (never `escalate_emergency_or_exception`).
3. **Audit & Respond (`write_file`)**: Save a brief compliance summary to `/workspace/audit_{thread_id}.md`, then output a concise patient confirmation."""

async def create_triage_graph():
    conn = await aiosqlite.connect(settings.sqlite_db_path)
    checkpointer = AsyncSqliteSaver(conn)
    backend = FilesystemBackend(root_dir=str(BASE_DIR), virtual_mode=True)

    graph = create_deep_agent(
        model=build_llm(),
        system_prompt=SUPERVISOR_SYSTEM_PROMPT,
        tools=[reserve_routine_appointment_slot, escalate_emergency_or_exception],
        subagents=build_subagents(),
        backend=backend,
        interrupt_on={"escalate_emergency_or_exception": True},
        checkpointer=checkpointer,
        name="clinic_triage_supervisor",
    )
    return graph, conn