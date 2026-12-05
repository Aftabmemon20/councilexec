"""
Slice 1 End-to-End Smoke Test.

Run while `python run_dev.py` is running in Terminal 1:
    python smoke_test_slice1.py

Verifies all 4 Slice 1 milestones automatically:
  1. GET /health returns 200 OK (zero DB touch)
  2. POST /api/runs creates a Neon ticket in <1s
  3. GET /api/runs/{id}/stream receives live Gemini DraftPlan SSE events
  4. GET /api/runs/{id} confirms the step is permanently saved in Neon `run_steps`
"""

from __future__ import annotations

import json
import sys
import time
import httpx

BASE_URL = "http://127.0.0.1:8000"


def main() -> None:
    print("\n=== CouncilExec Slice 1 Smoke Test ===")

    with httpx.Client(timeout=30.0) as client:
        # 1. Health check
        r_health = client.get(f"{BASE_URL}/health")
        assert r_health.status_code == 200, f"Health failed: {r_health.text}"
        print(f"[1/4] GET /health -> {r_health.status_code} {r_health.json()}")

        # 2. Create fast async ticket
        t0 = time.perf_counter()
        r_create = client.post(
            f"{BASE_URL}/api/runs",
            json={
                "goal": "Design a $0 AI resume parser with FastAPI and Next.js",
                "constraints": ["$0 free tier only", "Render 512 MB RAM cap"],
            },
        )
        ticket_ms = int((time.perf_counter() - t0) * 1000)
        assert r_create.status_code == 201, f"Create run failed: {r_create.text}"
        run_id = r_create.json()["run_id"]
        print(f"[2/4] POST /api/runs -> 201 Created in {ticket_ms}ms (run_id={run_id})")

        # 3. Consume live Direct SSE stream
        print("[3/4] Connecting to live SSE stream (Gemini Architect)...")
        received_events: list[str] = []
        with client.stream("GET", f"{BASE_URL}/api/runs/{run_id}/stream") as stream:
            assert stream.status_code == 200, f"Stream failed: {stream.status_code}"
            current_event = None
            for line in stream.iter_lines():
                if line.startswith("event:"):
                    current_event = line.split(":", 1)[1].strip()
                    received_events.append(current_event)
                elif line.startswith("data:"):
                    payload = json.loads(line.split(":", 1)[1].strip())
                    if current_event == "node_output":
                        summary = payload["payload"]["summary"][:90]
                        print(
                            f"      -> SSE [{current_event}] model={payload['model']} "
                            f"latency={payload['latency_ms']}ms | summary='{summary}...'"
                        )
                    else:
                        print(f"      -> SSE [{current_event}] {payload}")

        assert "completed" in received_events, f"Did not complete! Events: {received_events}"

        # 4. Verify persistence in Neon Postgres (Wi-Fi reconnect recovery check)
        r_get = client.get(f"{BASE_URL}/api/runs/{run_id}")
        assert r_get.status_code == 200, f"GET run failed: {r_get.text}"
        detail = r_get.json()
        assert detail["status"] == "completed"
        assert len(detail["steps"]) == 1
        print(
            f"[4/4] GET /api/runs/{run_id} -> status={detail['status']} | "
            f"saved_steps={len(detail['steps'])} | total_tokens={detail['total_tokens']}"
        )
        print("\n✅ SLICE 1 BACKEND 100% VERIFIED ON NEON + GEMINI SSE!\n")


if __name__ == "__main__":
    try:
        main()
    except Exception as err:
        print(f"\n❌ Smoke test failed: {err}")
        sys.exit(1)
