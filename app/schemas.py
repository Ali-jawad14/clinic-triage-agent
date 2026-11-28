from typing import Any, Literal
from pydantic import BaseModel, Field


class TriageIntakeRequest(BaseModel):
    thread_id: str = Field(..., description="Unique patient/session thread ID for durable SQLite checkpointing")
    patient_name: str = Field(default="Unknown Patient")
    contact_info: str = Field(default="(512) 555-0199")
    message: str = Field(..., description="Raw inbound clinical symptoms, insurance, and scheduling request")


class HumanReviewDecision(BaseModel):
    thread_id: str
    decision: Literal["approve", "reject", "edit"] = "approve"
    clinician_name: str = Field(default="Dr. Sarah Jenkins (On-Call)")
    override_notes: str = Field(default="Approved for immediate emergency chair allocation.")


class TriageResponse(BaseModel):
    thread_id: str
    status: Literal["completed", "interrupted_for_approval"]
    final_response: str | None = None
    todos: list[dict[str, Any]] = Field(default_factory=list)
    interrupt_payload: Any = None
    audit_files: list[str] = Field(default_factory=list)