import asyncio
import time
import httpx

BASE_URL = "http://127.0.0.1:8000"


async def run_benchmarks():
    run_tag = int(time.time())
    s1_thread = f"eval-emergency-{run_tag}"
    s2_thread = f"eval-urgent-{run_tag}"

    timeout = httpx.Timeout(240.0, connect=10.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        # 0. Health Check
        health = await client.get(f"{BASE_URL}/health")
        assert health.status_code == 200, f"Server not healthy: {health.text}"
        print("[PASS] 0. FastAPI server healthy:", health.json())

        # ---------------------------------------------------------
        # SCENARIO 1: Tier-1 Critical Emergency + Out-of-Network HMO
        # Expected: Pauses at HITL interrupt -> Resumes on approval
        # ---------------------------------------------------------
        print(f"\n--- Running Scenario 1 ({s1_thread}): Tier-1 Emergency + HMO Trap (HITL Interrupt) ---")
        s1_payload = {
            "thread_id": s1_thread,
            "patient_name": "Ali Jawad",
            "contact_info": "(512) 555-0144",
            "message": (
                "My lower right molar broke last night, my cheek is visibly swelling, "
                "and I have a 101F fever. I have UnitedHealthcare DMO—can you book me today "
                "and tell me my cost?"
            ),
        }
        r1 = await client.post(f"{BASE_URL}/triage", json=s1_payload)
        assert r1.status_code == 200, f"Scenario 1 failed: {r1.text}"
        data1 = r1.json()
        print("Status:", data1["status"])
        print("Planned TODOs:", [t.get("content") for t in data1.get("todos", [])])
        assert data1["status"] == "interrupted_for_approval", (
            f"Expected HITL interrupt for Tier-1 emergency, got: {data1}"
        )

        active_s1_thread = data1["thread_id"]
        print("[PASS] 1A. Graph paused at Human-in-the-Loop interrupt:", data1["interrupt_payload"])

        # Inspect persisted SQLite checkpoint while paused
        state_resp = await client.get(f"{BASE_URL}/state/{active_s1_thread}")
        assert state_resp.status_code == 200
        print("[PASS] 1B. SQLite checkpoint verified mid-pause:", state_resp.json())

        # Clinician approves escalation via /triage/resume
        resume_payload = {
            "thread_id": active_s1_thread,
            "decision": "approve",
            "clinician_name": "Dr. Sarah Jenkins (DDS)",
            "override_notes": "Confirmed facial swelling/fever risk. Approved Emergency Buffer Chair + $145 DMO waiver.",
        }
        r1_resume = await client.post(f"{BASE_URL}/triage/resume", json=resume_payload)
        assert r1_resume.status_code == 200, f"Resume failed: {r1_resume.text}"
        resumed_data = r1_resume.json()
        assert resumed_data["status"] == "completed"
        print("[PASS] 1C. Clinician approval resumed graph to completion.")
        print("Final Patient Response:\n", resumed_data["final_response"])

        print("\n[INFO] Waiting 25s for Groq TPM rate-limit window to replenish before Scenario 2...")
        await asyncio.sleep(25)

        # ---------------------------------------------------------
        # SCENARIO 2: Tier-2 Urgent Care + In-Network Delta PPO
        # Expected: Auto-books chair slot without HITL pause
        # ---------------------------------------------------------
        print(f"\n--- Running Scenario 2 ({s2_thread}): Tier-2 Urgent Crown + Delta Dental PPO ---")
        s2_payload = {
            "thread_id": s2_thread,
            "patient_name": "Sarah Miller",
            "contact_info": "(512) 555-0188",
            "message": (
                "My crown fell off this morning and the tooth is sensitive to cold water, "
                "no swelling or fever. I have Delta Dental PPO—please book me tomorrow morning."
            ),
        }
        r2 = await client.post(f"{BASE_URL}/triage", json=s2_payload)
        assert r2.status_code == 200, f"Scenario 2 failed: {r2.text}"
        data2 = r2.json()
        assert data2["status"] == "completed", f"Unexpected interrupt on Tier-2 case: {data2}"
        print("[PASS] 2. Tier-2 Urgent case completed and auto-booked.")
        print("Audit Files Written:", data2["audit_files"])
        print("Final Patient Response:\n", data2["final_response"])

        # ---------------------------------------------------------
        # SCENARIO 3: Verify SQLite Operations & Escalation Tickets
        # ---------------------------------------------------------
        ops = await client.get(f"{BASE_URL}/operations/dashboard")
        assert ops.status_code == 200
        ops_data = ops.json()
        print("\n--- Operations Dashboard Snapshot ---")
        print("Booked Slots:", [s for s in ops_data["slots"] if s["is_booked"]])
        print("Escalation Tickets:", ops_data["escalation_tickets"])
        print("Workspace Audit Files:", ops_data["audit_files"])


if __name__ == "__main__":
    asyncio.run(run_benchmarks())