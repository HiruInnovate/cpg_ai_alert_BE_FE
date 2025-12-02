# backend/routers/chat_agent_router.py
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from backend.orchestrators.langgraph_chat_graph import build_chat_flow, load_chat_history
from backend.services.logger_config import get_logger

router = APIRouter()
logger = get_logger(__name__)

chat_flow = build_chat_flow()


class ChatRequest(BaseModel):
    user_id: str
    message: str


@router.post("/query")
async def chat_query(req: ChatRequest):
    state = {
        "user_id": req.user_id,
        "history": load_chat_history(req.user_id),
        "last_user_message": req.message,
    }
    new_state = chat_flow.invoke(state)
    response = {
        "status": "success" if "final_response" in new_state else "error",
        "message": new_state.get("final_response", "Sorry, something went wrong."),
        "action": new_state.get("decision", {}).get("action"),
    }
    return response
