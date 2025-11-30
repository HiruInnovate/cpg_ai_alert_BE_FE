from fastapi import APIRouter
from backend.agents.rca_agent import run_rca_agent
from backend.services.logger_config import get_logger

router = APIRouter()
logger = get_logger(__name__)


@router.post("/run")
def run_rca(alert: dict):
    """Run the RCA Agent on a given alert."""
    try:
        logger.info(f"Running RCA for alert {alert.get('alert_id')}")
        res = run_rca_agent(alert, max_steps=6)
        return {"status": "success", "rca": res}
    except Exception as e:
        logger.error(f"RCA Agent failed: {e}", exc_info=True)
        return {"status": "error", "message": str(e)}
