# backend/routers/impact_agent.py
from fastapi import APIRouter, HTTPException

from backend.orchestrators.alert_rca_impact_graph import build_flow
from backend.services.logger_config import get_logger

router = APIRouter()
logger = get_logger(__name__)


@router.post("/run")
def run_full_impact_analysis(request: dict):
    """
    Run the full multi-agent orchestration pipeline:
    RCA → Impact → (future communication agent).
    This endpoint uses the LangGraph flow.
    """
    try:
        alert = request.get("alert", {})
        if not alert:
            raise HTTPException(status_code=400, detail="Missing 'alert' in request body")

        # --- Build and execute the LangGraph ---
        logger.info(f"[ORCHESTRATOR] Starting flow for alert: {alert.get('shipment_id', 'unknown')}")
        flow = build_flow()

        # Initial state passed to the graph
        initial_state = {
            "alert": alert,
            "rca": None,
            "impact": None,
            "recommendations": None,
            "comm_result": None,
            "traces": [],
            "logs": []
        }

        # Execute the graph synchronously
        result_state = flow.invoke(initial_state)

        logger.info("[ORCHESTRATOR] Flow completed successfully.")
        return {
            "status": "success",
            "message": "RCA + Impact analysis completed",
            "alert_id": alert.get("alert_id"),
            "data": {
                "rca": result_state.get("rca"),
                "impact": result_state.get("impact"),
                "traces": result_state.get("traces"),
                "logs": result_state.get("logs")
            }
        }

    except Exception as e:
        logger.error(f"[ORCHESTRATOR] Flow execution failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Impact orchestration failed: {str(e)}")
