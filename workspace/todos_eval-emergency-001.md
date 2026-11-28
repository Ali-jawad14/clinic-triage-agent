# To-Do List for Thread eval-emergency-001

## 1. Clinical Symptom Triage
- [ ] Spawn `clinical_triage_specialist` subagent to evaluate symptoms against `/clinic_kb/clinical_triage_protocols.md` and assign triage tier (Tier 1, 2, or 3).

## 2. Insurance & Out-of-Pocket Verification
- [ ] Spawn `insurance_benefits_verifier` subagent to verify UnitedHealthcare DMO network status, any required waivers, and compute exact out‑of‑pocket cost for the urgent dental procedure.

## 3. Provider Slot Lookup
- [ ] Spawn `schedule_optimizer` subagent to query live chair availability and suggest the optimal open `slot_id` for an urgent appointment today.

## 4. Decision & Action
- [ ] If triage result is **Tier 1 Critical Emergency** **OR** insurance requires an out‑of‑network DMO waiver / prior‑auth > $800, call `escalate_emergency_or_exception` with clinical summary, financial summary, patient name, recommended slot, thread ID, and triage tier.
- [ ] Otherwise, call `reserve_routine_appointment_slot` with patient name, procedure type, chosen slot, and triage tier.

## 5. Audit Documentation
- [ ] Write compliance summary to `/workspace/audit_eval-emergency-001.md` documenting:
  - Clinical tier and justification (cite protocol section).
  - Insurance policy citations and cost breakdown.
  - Slot recommendation and final action (escalation vs reservation).
  - Timestamp and any HITL escalation details.

## 6. Patient Response
- [ ] Draft a clear, empathetic message to Ali Jawad confirming the next steps, explaining any escalation, and providing cost information if available.
