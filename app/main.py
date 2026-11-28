import json
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from groq import BadRequestError
from langgraph.types import Command

from app.agent import create_triage_graph
from app.config import settings
from app.schemas import HumanReviewDecision, TriageIntakeRequest, TriageResponse
from app.tools import CLINIC_DB


@asynccontextmanager
async def lifespan(app: FastAPI):
    graph, conn = await create_triage_graph()
    app.state.graph = graph
    app.state.db_conn = conn
    yield
    await conn.close()


app = FastAPI(
    title="Autonomous Clinic Triage & HITL Orchestration Engine",
    version="1.0.0",
    lifespan=lifespan,
)


def _extract_interrupts(state_snapshot) -> list[dict]:
    interrupts = []
    for task in getattr(state_snapshot, "tasks", []) or []:
        for intr in getattr(task, "interrupts", []) or []:
            interrupts.append({"id": getattr(intr, "id", None), "value": getattr(intr, "value", None)})
    return interrupts


def _list_audit_files() -> list[str]:
    ws = Path(settings.workspace_dir)
    return sorted([f.name for f in ws.glob("*.md")])


@app.get("/health")
async def health():
    return {"status": "ok", "model": settings.groq_model, "checkpointer": settings.sqlite_db_path}


@app.post("/triage", response_model=TriageResponse)
async def run_triage(req: TriageIntakeRequest):
    graph = app.state.graph
    active_config = {"configurable": {"thread_id": req.thread_id}, "recursion_limit": 25}

    user_prompt = (
        f"Thread ID: {req.thread_id}\n"
        f"Patient Name: {req.patient_name}\n"
        f"Contact Info: {req.contact_info}\n"
        f"Inbound Request: {req.message}"
    )

    try:
        result = await graph.ainvoke(
            {"messages": [{"role": "user", "content": user_prompt}]},
            config=active_config,
        )
    except BadRequestError:
        # Retry once on a fresh checkpoint thread if Groq's 20B model emits malformed tool-call JSON
        active_config = {"configurable": {"thread_id": f"{req.thread_id}-r1"}, "recursion_limit": 25}
        try:
            result = await graph.ainvoke(
                {"messages": [{"role": "user", "content": user_prompt}]},
                config=active_config,
            )
        except Exception as retry_exc:
            raise HTTPException(status_code=500, detail=f"{type(retry_exc).__name__}: {retry_exc}") from retry_exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"{type(exc).__name__}: {exc}") from exc

    snapshot = await graph.aget_state(active_config)
    interrupts = _extract_interrupts(snapshot)
    last_msg = (result["messages"][-1].content if result.get("messages") else "") or ""

    # Recover if the 20B model stopped with an empty turn right after subagent delegation
    if not interrupts and not last_msg.strip():
        try:
            result = await graph.ainvoke(
                {
                    "messages": [
                        {
                            "role": "user",
                            "content": "Continue immediately to Step 2: call `escalate_emergency_or_exception` or `reserve_routine_appointment_slot` now.",
                        }
                    ]
                },
                config=active_config,
            )
        except Exception as nudge_exc:
            raise HTTPException(status_code=500, detail=f"{type(nudge_exc).__name__}: {nudge_exc}") from nudge_exc

        snapshot = await graph.aget_state(active_config)
        interrupts = _extract_interrupts(snapshot)
        last_msg = (result["messages"][-1].content if result.get("messages") else "") or ""

    if interrupts:
        return TriageResponse(
            thread_id=active_config["configurable"]["thread_id"],
            status="interrupted_for_approval",
            todos=result.get("todos", []),
            interrupt_payload=interrupts,
            audit_files=_list_audit_files(),
        )

    return TriageResponse(
        thread_id=active_config["configurable"]["thread_id"],
        status="completed",
        final_response=last_msg,
        todos=result.get("todos", []),
        audit_files=_list_audit_files(),
    )


@app.post("/triage/resume", response_model=TriageResponse)
async def resume_triage(decision: HumanReviewDecision):
    graph = app.state.graph
    config = {"configurable": {"thread_id": decision.thread_id}, "recursion_limit": 25}

    snapshot = await graph.aget_state(config)
    if not snapshot.next:
        raise HTTPException(status_code=400, detail=f"Thread '{decision.thread_id}' is not paused at an interrupt.")

    resume_payload = {
        "decisions": [
            {
                "type": decision.decision,
                "message": f"Reviewed by {decision.clinician_name}: {decision.override_notes}",
            }
        ]
    }

    try:
        result = await graph.ainvoke(Command(resume=resume_payload), config=config)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"{type(exc).__name__}: {exc}") from exc

    post_snapshot = await graph.aget_state(config)
    interrupts = _extract_interrupts(post_snapshot)

    if interrupts:
        return TriageResponse(
            thread_id=decision.thread_id,
            status="interrupted_for_approval",
            todos=result.get("todos", []),
            interrupt_payload=interrupts,
            audit_files=_list_audit_files(),
        )

    last_msg = result["messages"][-1].content if result.get("messages") else ""
    return TriageResponse(
        thread_id=decision.thread_id,
        status="completed",
        final_response=last_msg,
        todos=result.get("todos", []),
        audit_files=_list_audit_files(),
    )


@app.post("/triage/stream")
async def stream_triage(req: TriageIntakeRequest):
    """Streams live LangGraph + deepagents tool calls, subagent handoffs, and HITL interrupts via SSE."""
    graph = app.state.graph
    config = {"configurable": {"thread_id": req.thread_id}, "recursion_limit": 25}
    user_prompt = (
        f"Thread ID: {req.thread_id}\n"
        f"Patient Name: {req.patient_name}\n"
        f"Contact Info: {req.contact_info}\n"
        f"Inbound Request: {req.message}"
    )

    async def event_generator():
        async for event in graph.astream_events(
            {"messages": [{"role": "user", "content": user_prompt}]},
            config=config,
            version="v2",
        ):
            kind = event.get("event")
            name = event.get("name", "")
            if kind in ("on_tool_start", "on_tool_end"):
                payload = json.dumps({"event": kind, "tool": name})
                yield f"data: {payload}\n\n"
        snapshot = await graph.aget_state(config)
        interrupts = _extract_interrupts(snapshot)
        yield f"data: {json.dumps({'event': 'done', 'interrupted': bool(interrupts), 'interrupts': interrupts})}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.get("/state/{thread_id}")
async def inspect_thread_state(thread_id: str):
    graph = app.state.graph
    config = {"configurable": {"thread_id": thread_id}}
    snapshot = await graph.aget_state(config)
    if not snapshot.values:
        raise HTTPException(status_code=404, detail="Thread not found in SQLite checkpointer.")
    return {
        "thread_id": thread_id,
        "next_nodes": list(snapshot.next),
        "todos": snapshot.values.get("todos", []),
        "interrupts": _extract_interrupts(snapshot),
        "message_count": len(snapshot.values.get("messages", [])),
    }


@app.get("/operations/dashboard")
async def operations_dashboard():
    """Inspect live SQLite chair locks and clinician escalation tickets."""
    conn = sqlite3.connect(CLINIC_DB)
    cur = conn.cursor()
    cur.execute(
        "SELECT slot_id, slot_label, provider_name, is_booked, patient_name, procedure_type, triage_tier FROM provider_slots"
    )
    slots = [
        {
            "slot_id": r[0],
            "slot_label": r[1],
            "provider": r[2],
            "is_booked": bool(r[3]),
            "patient_name": r[4],
            "procedure_type": r[5],
            "triage_tier": r[6],
        }
        for r in cur.fetchall()
    ]
    cur.execute(
        "SELECT ticket_id, thread_id, patient_name, triage_tier, clinical_summary, financial_summary, status FROM escalation_tickets"
    )
    tickets = [
        {
            "ticket_id": r[0],
            "thread_id": r[1],
            "patient_name": r[2],
            "triage_tier": r[3],
            "clinical_summary": r[4],
            "financial_summary": r[5],
            "status": r[6],
        }
        for r in cur.fetchall()
    ]
    conn.close()
    return {"slots": slots, "escalation_tickets": tickets, "audit_files": _list_audit_files()}