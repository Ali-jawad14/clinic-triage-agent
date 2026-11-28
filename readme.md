# Autonomous Clinical Triage & HITL Orchestration Engine (`clinic-triage-agent`)

A multi-agent clinical intake and operations orchestration backend built with **LangGraph**, **DeepAgents**, **FastAPI**, **Groq**, and **SQLite**.

## Architecture
- **Supervisor & Subagent Delegation (`app/agent.py`):** Coordinates three specialized subagents (`clinical_triage_specialist`, `insurance_benefits_verifier`, and `schedule_optimizer`) grounded in clinic policy Markdown knowledge bases (`clinic_kb/`).
- **Deterministic Safety Gates & HITL Interrupts:** Enforces strict Tier-1 clinical red-flag rules (facial swelling, fever >= 100.4°F, uncontrolled bleeding) and out-of-network HMO/DMO self-pay waivers, pausing execution via `HumanInTheLoopMiddleware` until clinician approval.
- **Dual SQLite Persistence (`app/tools.py`, `app/main.py`):**
  - `clinic_triage.db`: Asynchronous LangGraph state checkpointing (`AsyncSqliteSaver`) across interrupt/resume cycles.
  - `clinic_operations.db`: Deterministic chair slot locking (`provider_slots`) and clinician escalation ticketing (`escalation_tickets`).

## Quickstart
```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000