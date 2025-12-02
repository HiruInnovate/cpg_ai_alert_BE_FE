import json
import os
import re
from datetime import datetime
from typing import TypedDict, Optional, Any, List

from langgraph.constants import END
from langgraph.graph import StateGraph

from backend.agents.impact_analysis_agent import run_impact_agent
from backend.agents.rca_agent import run_rca_agent, load_guardrails
from backend.agents.common_tools import get_shipment_details, get_logistics_performance, \
    search_external_context
from backend.orchestrators.alert_rca_impact_graph import build_flow
from backend.services.llm_factory import create_chat_model
from backend.services.logger_config import get_logger

logger = get_logger(__name__)

CHAT_HISTORY_PATH = "backend/data/json_store/chat_history.json"


# --- State Type Definition --- #
class ChatState(TypedDict, total=False):
    user_id: str
    history: List[dict]  # previous chat messages
    last_user_message: str  # latest user question
    decision: dict  # { action: str, arguments: dict, rationale: str }
    tool_output: Any  # raw output from tool or agent
    final_response: str  # human-readable answer to send
    guardrail_passed: bool
    error: Optional[str]


# --- Utility functions --- #
def load_chat_history(user_id: str) -> List[dict]:
    try:
        if os.path.exists(CHAT_HISTORY_PATH):
            with open(CHAT_HISTORY_PATH, "r", encoding="utf8") as f:
                data = json.load(f)
            return data.get(user_id, [])
    except Exception as e:
        logger.error(f"[CHAT_HISTORY] load error: {e}", exc_info=True)
    return []


def save_chat_history(user_id: str, history: List[dict]):
    try:
        os.makedirs(os.path.dirname(CHAT_HISTORY_PATH), exist_ok=True)
        data = {}
        if os.path.exists(CHAT_HISTORY_PATH):
            with open(CHAT_HISTORY_PATH, "r", encoding="utf8") as f:
                data = json.load(f)
        data[user_id] = history
        with open(CHAT_HISTORY_PATH, "w", encoding="utf8") as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        logger.error(f"[CHAT_HISTORY] save error: {e}", exc_info=True)


def passes_guardrails(query: str) -> bool:
    guard = load_guardrails()
    banned = guard.get("banned_phrases", [])
    irrelevant = ["song", "movie", "joke", "recipe", "sports"]

    if any(bp.lower() in query.lower() for bp in banned):
        logger.warning(f"[GUARDRAIL] Query contains banned phrase: {query}")
        return False
    if any(sig in query.lower() for sig in irrelevant):
        logger.info(f"[GUARDRAIL] Query appears irrelevant: {query}")
        return False
    return True


def extract_shipment_id(query: str) -> Optional[str]:
    match = re.search(r"(SHP\d+)", query, re.IGNORECASE)
    return match.group(1) if match else None


def extract_carrier_name(query: str) -> Optional[str]:
    # simplistic — customize with your carriers list
    match = re.search(r"\b(DTDC|FedEx|BlueDart|DHL|EcomExpress)\b", query, re.IGNORECASE)
    return match.group(1) if match else None


def format_to_human(action: str, data: Any, user_query: str = "") -> str:
    """
    Converts structured JSON agent output into a natural-language
    chat message using the LLM for fluent phrasing.
    """

    try:
        # --- Step 1: Normalize data ---
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except Exception:
                # If data is plain text, just return as-is
                return data

        # --- Step 2: Build a concise context summary for the LLM ---
        if action == "shipment_details":
            rec = data[0] if isinstance(data, list) else data
            context_summary = (
                f"Shipment ID: {rec.get('shipment_id', 'unknown')}\n"
                f"Location: {rec.get('location', 'unknown')}\n"
                f"Carrier: {rec.get('carrier', 'N/A')}\n"
                f"Remarks: {rec.get('remarks', 'No remarks')}"
            )

        elif action == "rca_analysis":
            causes = data.get("causes", [])
            cause_text = "; ".join([f"{c.get('label')}: {c.get('explanation')}" for c in causes])
            context_summary = (
                f"RCA Summary: {data.get('summary', '')}\n"
                f"Causes: {cause_text}\n"
                f"Recommendations: {', '.join([r.get('action') for r in data.get('recommendations', [])])}"
            )

        elif action == "impact_analysis":
            imp = data.get("impact_summary", "")
            total = data.get("total", {}).get("overall", 0)
            assumptions = data.get("assumptions", [])
            context_summary = (
                f"Impact Summary: {imp}\n"
                f"Total Financial Impact: ₹{total:,}\n"
                f"Assumptions: {', '.join(assumptions)}"
            )

        elif action == "carrier_performance":
            context_summary = f"Carrier performance details:\n{json.dumps(data, indent=2)}"

        elif action == "external_context":
            context_summary = f"External data snippets:\n{data}"

        else:
            context_summary = json.dumps(data, indent=2)

        # --- Step 3: Ask the LLM to phrase a human-friendly answer ---
        llm = create_chat_model(temperature=0.1)

        system_prompt = (
            "You are an assistant that summarizes supply chain insights conversationally. "
            "Rewrite the provided structured data into a short, natural chat reply "
            "that clearly answers the user's question while maintaining accuracy and context."
        )

        user_prompt = f"""
User Query:
{user_query or '(no user query provided)'}

Action Type: {action}
Structured Data:
{context_summary}

Your task: Respond conversationally as a reply, like in a business chat.
Keep it concise (3-5 sentences max), factual, and professional.
Do not invent new data beyond what’s given.
        """

        llm_response = llm.invoke([
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ])

        # Return model's natural language response
        if hasattr(llm_response, "content"):
            return llm_response.content.strip()
        elif isinstance(llm_response, str):
            return llm_response.strip()
        else:
            return json.dumps(llm_response, indent=2)

    except Exception as e:
        logger.error(f"[FORMAT] LLM-based formatting failed for {action}: {e}", exc_info=True)
        return "I encountered an issue formatting this response, but the raw data is available."


# --- Graph Node Definitions --- #

def node_receive(state: ChatState) -> ChatState:
    # Entry node: verify guardrails
    msg = state["last_user_message"]
    ok = passes_guardrails(msg)
    state["guardrail_passed"] = ok
    if not ok:
        state["final_response"] = "Sorry, I cannot help with that request."
        state["decision"] = {"action": "rejected", "arguments": {}, "rationale": "guardrail triggered"}
        return state
    return state


def node_decide(state: ChatState) -> ChatState:
    # Ask LLM which action to take
    history = state.get("history", [])
    recent = "\n".join(f"{m['role']}: {m['message']}" for m in history[-5:])
    prompt = f"""
You are the routing assistant for a supply-chain inquiry system.  
Available actions: shipment_details, carrier_performance, rca_analysis, impact_analysis, external_context, small_talk.
impact_analysis - needs input arguments alert id
 
Recent chat: 
{recent}

User asks: "{state['last_user_message']}"

Respond in only valid JSON without any markdown or ``` or ```json :
{{"action": "<action>", "arguments": {{<args dict>}}, "rationale": "<why chosen>"}}
    """
    llm = create_chat_model(temperature=0.2)
    resp = llm.invoke(prompt)
    logger.info("Decide Node Response:: ", resp)
    try:
        parsed = json.loads(getattr(resp, "content", str(resp)))
    except Exception as e:
        logger.error(f"[CHAT_GRAPH] Could not parse LLM decision: {e}")
        parsed = {"action": "small_talk", "arguments": {}, "rationale": "parse error"}

    state["decision"] = parsed
    return state


def node_call_tool(state: ChatState) -> ChatState:
    dec = state.get("decision", {})
    action = dec.get("action")
    args = dec.get("arguments", {})

    try:
        if action == "shipment_details":
            sid = args.get("shipment_id") or extract_shipment_id(state["last_user_message"])
            out = get_shipment_details(sid)

        elif action == "carrier_performance":
            cname = args.get("carrier_name") or args.get("carrier") or extract_carrier_name(state["last_user_message"])
            out = get_logistics_performance(cname)

        elif action == "rca_analysis":
            alert = args.get("alert") or {"alert_id": args.get("alert_id", "UNKNOWN")}
            out = run_rca_agent(alert).get("final_json", {})

        elif action == "impact_analysis":
            alert = args.get("alert") or {"alert_id": args.get("alert_id", "UNKNOWN")}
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
            out = flow.invoke(initial_state)

        elif action == "external_context":
            out = search_external_context(state["last_user_message"])

        else:
            out = {"message": "No action taken."}

        state["tool_output"] = out
        return state

    except Exception as e:
        logger.error(f"[CHAT_GRAPH] Error executing action '{action}': {e}", exc_info=True)
        state["error"] = str(e)
        return state


def node_format_response(state: ChatState) -> ChatState:
    dec = state.get("decision", {})
    action = dec.get("action")
    raw = state.get("tool_output")
    formatted = format_to_human(action, raw)
    state["final_response"] = formatted
    return state


def node_end(state: ChatState) -> ChatState:
    # Update history, persist, then return
    user_id = state.get("user_id")
    if user_id:
        hist = state.get("history", [])
        hist.append(
            {"role": "assistant", "message": state.get("final_response", ""), "time": datetime.now().isoformat()})
        save_chat_history(user_id, hist)
    return state


# --- Build Graph --- #

def build_chat_flow():
    g = StateGraph(ChatState)

    # --- Define nodes ---
    g.add_node("receive", node_receive)
    g.add_node("decide", node_decide)
    g.add_node("call_tool", node_call_tool)
    g.add_node("format", node_format_response)
    g.add_node("end", node_end)

    # --- Entry point ---

    g.set_entry_point("receive")

    # --- Conditional transition after guardrail check ---
    def route_after_receive(state: ChatState) -> str:
        if state.get("guardrail_passed", False):
            return "decide"
        else:
            return "format"

    g.add_conditional_edges(
        "receive",
        route_after_receive,
        {
            "decide": "decide",
            "format": "format",
        },
    )

    # --- Linear flow for main reasoning path ---
    g.add_edge("decide", "call_tool")
    g.add_edge("call_tool", "format")
    g.add_edge("format", "end")

    # --- Terminal node ---
    g.add_edge("end", END)

    return g.compile()
