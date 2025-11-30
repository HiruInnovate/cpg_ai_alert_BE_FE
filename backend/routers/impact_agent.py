from fastapi import APIRouter
from backend.agents.impact_analysis_agent import run_impact_agent
from backend.services.logger_config import get_logger

router = APIRouter()
logger = get_logger(__name__)


@router.post("/run")
def run_impact(request: dict):
    """Run the Impact Assessment Agent after RCA."""
    try:
        alert = request.get("alert", {})
        rca_result = request.get("rca", {})
        res = run_impact_agent(alert, rca_result, max_steps=8)
        return {"status": "success", "impact": res}
    except Exception as e:
        logger.error(f"Impact Agent failed: {e}", exc_info=True)
        return {"status": "error", "message": str(e)}
