import json
import os
import re
from datetime import datetime
from typing import Any, Dict, List

from dotenv import load_dotenv
from langchain.tools import tool
from langchain_classic.agents.format_scratchpad import format_log_to_str
from langchain_classic.agents.output_parsers import ReActSingleInputOutputParser
from langchain_core.agents import AgentFinish, AgentAction
from langchain_core.prompts import PromptTemplate
from langchain_core.tools import Tool, render_text_description

from backend.services.llm_factory import create_chat_model
from backend.services.logger_config import get_logger
from backend.services.storage import load_json

from typing import Optional
import asyncio
from backend.services.ws_emitter import WebSocketEmitter
from backend.util.error import error_response

# Load environment & logger
load_dotenv()
logger = get_logger(__name__)

BASE_DIR = os.path.dirname(os.path.dirname(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "config", "guardrails.json")  # 👈 Guardrail config
SHIPMENTS_PATH = os.path.join(BASE_DIR, "data/json_store/shipments.json")
LOGISTICS_PATH = os.path.join(BASE_DIR, "data/json_store/logistics_performance.json")
CHROMA_DIR = os.path.join(BASE_DIR, "data/vector_db")
RAGAS_STORE = os.path.join(BASE_DIR, "data/json_store/agent_ragas_records.json")

ALERTS_DATA_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data/json_store/alerts.json")

LLM_NAME = os.getenv("AZURE_CHAT_MODEL")


# Utility to record agent runs
def record_agent_run_for_ragas(agent_name, alert, question, contexts, answer):
    try:
        os.makedirs(os.path.dirname(RAGAS_STORE), exist_ok=True)
        data = json.load(open(RAGAS_STORE, "r", encoding="utf8")) if os.path.exists(RAGAS_STORE) else []
        data.append({
            "timestamp": datetime.now().isoformat(),
            "agent_name": agent_name,
            "alert_id": alert.get("alert_id"),
            "question": question,
            "contexts": contexts,
            "generated_answer": answer
        })
        json.dump(data, open(RAGAS_STORE, "w"), indent=2)
        logger.info(f"[RAGAS_RECORD] Logged {agent_name} for alert {alert.get('alert_id')}")
    except Exception as e:
        logger.error(f"[RAGAS_RECORD] Error saving: {e}", exc_info=True)


# ---------------------------
# Load Guardrails Dynamically
# ---------------------------
def load_guardrails() -> Dict[str, Any]:
    """Load configurable guardrails."""
    try:
        if os.path.exists(CONFIG_PATH):
            with open(CONFIG_PATH, "r", encoding="utf8") as f:
                guard = json.load(f)
            return guard
        else:
            logger.warning("[GUARDRAIL] Missing config, loading defaults")
            return {
                "banned_phrases": ["blame vendor", "ignore delay"],
                "min_confidence_for_auto_action": 70,
                "business_rules": [
                    "Ensure recommendations are grounded in shipment or logistics data.",
                    "Never hallucinate unsupported causes."
                ]
            }
    except Exception as e:
        logger.error(f"[GUARDRAIL] Load failed: {e}")
        return {}


# -----------------------
# Tools (langchain @tool decorated callables)
# -----------------------

@tool
def get_shipment_details(shipment_id: str) -> str:
    """
    Tool: get_shipment_details(shipment_id)

    Purpose:
        Return the shipment event record(s) for the given shipment_id from shipments.json.

    Behavior:
      - Normalizes the input and data values (strip + lower) for robust matching.
      - Tries exact match on common keys first (shipment_id, shipmentId, shipment).
      - If no exact match, tries partial substring matches (contains / endswith / startswith).
      - Logs sample records and match diagnostics for debugging.

    Input:
        shipment_id (str) e.g. "SHP1023"

    Output:
        JSON string of matching shipment records or "NOT_FOUND" / error message.
    """
    try:
        q = str(shipment_id).strip()
        logger.info(f"[TOOL][get_shipment_details] Lookup shipment_id='{q}'")

        if not os.path.exists(SHIPMENTS_PATH):
            msg = "ERROR: shipments.json not found"
            logger.info(f"Path searched for ::: {SHIPMENTS_PATH}")
            logger.error(msg)
            return msg

        with open(SHIPMENTS_PATH, "r", encoding="utf8") as f:
            data = json.load(f)

        logger.info(f"[TOOL][get_shipment_details] Loaded {len(data)} shipment records")
        # show a couple of sample records for debugging
        for i, rec in enumerate(data[:5]):
            logger.info(
                f"[TOOL][get_shipment_details] sample[{i}] keys={list(rec.keys())} values_snippet={str(list(rec.values())[:3])}")

        # helper to extract candidate id strings from a record
        def _extract_ids(rec: dict) -> List[str]:
            candidates = []
            for k in ("shipment_id", "shipmentId", "shipment", "id"):
                if k in rec and rec[k] is not None:
                    candidates.append(str(rec[k]))
            # also consider nested fields or fields present in metadata
            # fall back to any string field that looks like an SHP id (contains 'SHP' or startswith letter+digits)
            for k, v in rec.items():
                if isinstance(v, str) and v and k not in ("remarks", "location", "timestamp"):
                    candidates.append(v)

            logger.info(f"Candidates :: {candidates}")
            # normalize candidates
            return list({c.strip() for c in candidates if c is not None})

        # normalized query
        q_norm = q.lower()

        # 1) exact normalized match on common keys
        matches = []
        for rec in data:
            ids = _extract_ids(rec)
            for cid in ids:
                if cid and cid.strip().lower() in q_norm:
                    matches.append(rec)
                    break

        # 2) If none found, try partial matches (contains / endswith / startswith)
        if not matches:
            for rec in data:
                ids = _extract_ids(rec)
                joined = " ".join(ids).lower()
                if q_norm in joined or joined.endswith(q_norm) or joined.startswith(q_norm):
                    matches.append(rec)

        # 3) If still none, try numeric match if query is numeric and data may store ints
        if not matches and q.isdigit():
            for rec in data:
                ids = _extract_ids(rec)
                for cid in ids:
                    if cid.isdigit() and cid == q:
                        matches.append(rec)
                        break

        logger.info(f"[TOOL][get_shipment_details] Matches found: {len(matches)}")
        logger.debug(f"[TOOL][get_shipment_details] Matches snippet keys: {[list(m.keys()) for m in matches[:3]]}")

        if not matches:
            logger.info(f"[TOOL][get_shipment_details] No record found for '{shipment_id}'")
            return "NOT_FOUND"

        # Return JSON: single object if 1 match else list
        return json.dumps(matches if len(matches) > 1 else matches[0], default=str, indent=2)

    except Exception as e:
        logger.error(f"[TOOL][get_shipment_details] Error: {e}", exc_info=True)
        return f"ERROR: {e}"


@tool
def get_logistics_performance(carrier_name: str) -> str:
    """
    Tool: get_logistics_performance(carrier_name)

    Purpose:
        Return the carrier-level performance summary from logistics_performance.json.
    Input:
        carrier_name (str) e.g. "DTDC"
    Output:
        JSON string summary (KPIs and common delay reasons) or "NOT_FOUND" / error message.
    """
    try:
        carrier_name = str(carrier_name).strip().replace('"', '')
        logger.info(f"[TOOL][get_logistics_performance] Lookup carrier={carrier_name}")
        if not os.path.exists(LOGISTICS_PATH):
            msg = "ERROR: logistics_performance.json not found"
            logger.error(msg)
            return msg
        with open(LOGISTICS_PATH, "r", encoding="utf8") as f:
            data = json.load(f)
        for item in data:
            if str(item.get("carrier_name", "")).strip().lower() == str(carrier_name).strip().lower():
                logger.debug(f"[TOOL][get_logistics_performance] Found carrier entry for {carrier_name}")
                return json.dumps(item, default=str, indent=2)
        logger.info(f"[TOOL][get_logistics_performance] Carrier {carrier_name} NOT_FOUND")
        return "NOT_FOUND"
    except Exception as e:
        logger.error(f"[TOOL][get_logistics_performance] Error: {e}", exc_info=True)
        return f"ERROR: {e}"


@tool
def search_external_context(query: str) -> str:
    """
    Tool: search_external_context(query)

    Purpose:
        Search vector DB namespaces ('news_data', 'social_data', etc.) for relevant snippets.
    Input:
        query (str) - natural language query
    Output:
        newline-separated list of "[namespace:source] snippet..." strings,
        or "NO_RELEVANT_CONTEXT_FOUND" / error
    """
    try:
        logger.info(f"[TOOL][search_external_context] Running vector search for query: {query[:120]}")

        from langchain_chroma import Chroma
        from backend.services.llm_factory import create_embedding_model

        emb = create_embedding_model()  # ✅ uses your Azure/OpenAI factory
        namespaces = ["news_data", "social_data", "logistics_data", "misc_data"]
        results = []

        for ns in namespaces:
            try:
                vectordb = Chroma(
                    persist_directory="data/vector_db",
                    embedding_function=emb,
                    collection_name=ns
                )
                retriever = vectordb.as_retriever(search_kwargs={"k": 3})

                # ✅ Support both old (.get_relevant_documents) and new (.invoke)
                if hasattr(retriever, "get_relevant_documents"):
                    docs = retriever.get_relevant_documents(query)
                else:
                    docs = retriever.invoke(query)

                for d in docs:
                    snippet = (d.page_content or "")[:600].replace("\n", " ")
                    src = d.metadata.get("source", d.metadata.get("source_id", "unknown")) \
                        if getattr(d, "metadata", None) else "unknown"
                    results.append(f"[{ns}:{src}] {snippet}")

            except Exception as e_ns:
                logger.warning(f"[TOOL][search_external_context] Namespace '{ns}' search error: {e_ns}")
                continue

        if not results:
            logger.info("[TOOL][search_external_context] No relevant context found")
            return "NO_RELEVANT_CONTEXT_FOUND"

        logger.debug(f"[TOOL][search_external_context] Retrieved {len(results)} snippets")
        return "\n".join(results)

    except Exception as e:
        logger.error(f"[TOOL][search_external_context] Error: {e}", exc_info=True)
        return f"ERROR: {e}"


@tool
def get_alert_from_alert_id(alert_id: str) -> str:
    """
    Tool: get_alert_from_alert_id(alert_id)

    Purpose:
        Retrieve detailed information for a specific alert ID from the `alerts.json` store.

    Behavior:
        - Loads the alerts dataset from `data/json_store/alerts.json`.
        - Searches for the alert matching the provided `alert_id` (case-insensitive).
        - If found, returns the alert record as a JSON string.
        - If not found, returns `"NOT_FOUND"`.

    Example Input:
        "ALRT_1023"

    Example Output:
        {
          "alert_id": "ALRT_1023",
          "title": "Delay in Semiconductor Shipment",
          "severity": "critical",
          "status": "active",
          "description": "Shipment SHP1009 delayed due to customs clearance issues",
          "created_at": "2025-11-28T09:45:00Z"
        }

    Notes:
        - The tool is used by agents (e.g., chat, RCA, or impact agents) when a user asks questions
          like "Show me details of alert ALRT_1023" or "What happened with alert 74928?".
        - Matching is done case-insensitively on the alert_id field.
    """
    try:
        alert_id = str(alert_id).strip().replace("\"", "")
        if not alert_id:
            return "ERROR: No alert_id provided."

        if not os.path.exists(ALERTS_DATA_PATH):
            return f"ERROR: Alerts file not found at {ALERTS_DATA_PATH}"

        alerts = load_json(ALERTS_DATA_PATH)
        logger.info(f"[TOOL][get_alert_from_alert_id] Searching for alert_id='{alert_id}' in {len(alerts)} alerts")

        # Case-insensitive match
        for alert in alerts:
            if str(alert.get("alert_id", "")).strip().lower() == alert_id.lower():
                logger.info(f"[TOOL][get_alert_from_alert_id] Found match for {alert_id}")
                return json.dumps(alert, indent=2, default=str)

        logger.info(f"[TOOL][get_alert_from_alert_id] Alert {alert_id} not found.")
        return "NOT_FOUND"

    except Exception as e:
        logger.error(f"[TOOL][get_alert_from_alert_id] Error: {e}", exc_info=True)
        return f"ERROR: {e}"


# -----------------------
# Utility: find tool by name (used by the ReAct loop)
# -----------------------
def find_tool_by_name(tools: List[Tool], tool_name: str) -> Tool:
    for tool in tools:
        if tool.name == tool_name:
            return tool
    raise ValueError(f"Tool with name '{tool_name}' not found")


# ---------------------------
# Build RCA Agent
# ---------------------------
def build_rca_agent_instance(tools: List[Tool], llm_model=LLM_NAME, temperature=0.2):
    guard = load_guardrails()  # 👈 Inject latest configuration

    guardrail_prompt = f"""
⚙️ **Supply Chain Guardrails & Compliance:**
- Minimum confidence for recommendations: {guard.get('min_confidence_for_auto_action', 70)}%
- Banned phrases: {', '.join(guard.get('banned_phrases', []))}
- Business rules:
  {"; ".join(guard.get('business_rules', []))}

Ensure all reasoning, causes, and recommendations strictly comply with these guardrails.
If an action violates a rule, explicitly mention "⚠️ REJECTED_BY_GUARDRAIL" and propose an alternative.
"""

    # Updated ReAct prompt
    template = """
    You are a Supply Chain Root Cause Analysis (RCA) expert.
    You are investigating an alert about shipment disruption.

    You have access to the following tools:
    {tools}

    {guardrail_prompt}
    When you use a tool, please follow this format:

    Question: the input alert details or question
    Thought: think about what to check next
    Action: one of [{tool_names}]
    Action Input: the input to the tool
    Observation: result of the tool
    ... (repeat Thought/Action/Action Input/Observation as required)
    Thought: I now know the root cause
    Final Answer: Provide an elaborate answer in only JSON object with keys:
      - causes: list of {{label, explanation}}
      - confidence: float (0-1)
      - summary: brief 1-2 line summary
      - recommendations: list of suggested actions {{id, action, eta_hours, confidence_est}}
      - evidence: list of references (snippet identifiers or short quotes)

    Be thorough and ground reasoning to the tool observations.
    When you are done, strictly end your reasoning and print exactly:
    Final Answer: (followed immediately by valid JSON only — no markdown, no commentary, no prose)

    Begin!

    Question: {input}
    Thought: {agent_scratchpad}
    """

    prompt = PromptTemplate.from_template(template=template).partial(
        tools=render_text_description(tools),
        guardrail_prompt=guardrail_prompt,
        tool_names=", ".join([t.name for t in tools])
    )

    llm = create_chat_model(model=LLM_NAME, temperature=0.1, is_agent=True)

    return (
            {
                "input": lambda x: x["input"],
                "agent_scratchpad": lambda x: format_log_to_str(x["agent_scratchpad"]),
            }
            | prompt
            | llm
            | ReActSingleInputOutputParser()
    )


# ---------------------------
# RCA Runner
# ---------------------------
def run_rca_agent(alert: Dict[str, Any], max_steps=8, llm_model=LLM_NAME, temperature=0.2, tools=None, session_id: Optional[str] = None):
    """Main RCA run loop with guardrail injection."""

    emitter = WebSocketEmitter(session_id)
    asyncio.run(emitter.start("RCA_Agent"))

    run_trace, agent_scratchpad, retrieved_contexts = [], [], []
    final_text, final_json, raw_agent_return = "", None, None
    tools = tools or [get_shipment_details, get_logistics_performance, search_external_context, get_alert_from_alert_id]

    try:
        agent = build_rca_agent_instance(tools, llm_model=llm_model, temperature=temperature)
        question = f"What is the cause of this alert and recommendations to mitigate? {json.dumps(alert)}"

        steps = 0
        while steps < max_steps:
            asyncio.run(emitter.thought(f"Reasoning step {steps + 1}"))

            try:
                agent_step = agent.invoke({"input": question, "agent_scratchpad": agent_scratchpad})
            except Exception as e:
                return error_response("Agent invocation failed", str(e))

            if isinstance(agent_step, AgentAction):
                tool_name, tool_input = agent_step.tool, agent_step.tool_input
                try:
                    tool_obj = next(t for t in tools if t.name == tool_name)
                    observation = tool_obj.func(str(tool_input))

                    asyncio.run(emitter.observation(agent_step.tool, observation))

                except Exception as e:
                    observation = f"ERROR: {e}"

                run_trace.append({
                    "step": steps + 1,
                    "tool": tool_name,
                    "tool_input": tool_input,
                    "observation": observation
                })
                agent_scratchpad.append((agent_step, observation))
                retrieved_contexts.append(str(observation))
                steps += 1
                continue

            if isinstance(agent_step, AgentFinish):
                final_text = agent_step.return_values.get("output", "")
                try:
                    match = re.search(r'(\{.*\}|\[.*\])', final_text, re.DOTALL)
                    if match:
                        final_json = json.loads(match.group(0))
                except Exception as e:
                    return error_response("Failed to parse final output", str(e))

                record_agent_run_for_ragas(
                    agent_name="RCA_Agent",
                    alert=alert,
                    question=question,
                    contexts=retrieved_contexts,
                    answer=final_text
                )
                asyncio.run(emitter.finish("RCA_Agent"))

                return {
                    "error": False,
                    "steps": run_trace,
                    "final_answer": final_text,
                    "final_json": final_json,
                    "logs": format_log_to_str(agent_scratchpad),
                }

        asyncio.run(emitter.finish("RCA_Agent"))
        return error_response("Max reasoning steps reached")

    except Exception as e:
        logger.error(f"[RCA_AGENT] Fatal error: {e}", exc_info=True)
        return error_response("Unhandled RCA Agent failure", str(e))


# def run_rca_agent(alert: dict, max_steps=6, session_id: Optional[str] = None):
#     emitter = WebSocketEmitter(session_id)
#     asyncio.run(emitter.start("RCA_Agent"))
#
#     # existing code
#     run_trace, agent_scratchpad, retrieved_contexts = [], [], []
#     tools = [get_shipment_details, get_logistics_performance, search_external_context, get_alert_from_alert_id]
#
#     try:
#         agent = build_rca_agent_instance(tools)
#         question = f"What is the cause of this alert and recommendations to mitigate? {json.dumps(alert)}"
#
#         steps = 0
#         while steps < max_steps:
#             asyncio.run(emitter.thought(f"Reasoning step {steps + 1}"))
#             agent_step = agent.invoke({"input": question, "agent_scratchpad": agent_scratchpad})
#
#             if isinstance(agent_step, AgentAction):
#                 asyncio.run(emitter.action(agent_step.tool, agent_step.tool_input))
#                 tool_obj = next(t for t in tools if t.name == agent_step.tool)
#                 observation = tool_obj.func(str(agent_step.tool_input))
#                 asyncio.run(emitter.observation(agent_step.tool, observation))
#
#                 run_trace.append({"step": steps + 1, "tool": agent_step.tool, "observation": observation})
#                 steps += 1
#                 continue
#
#             if isinstance(agent_step, AgentFinish):
#                 final_output = agent_step.return_values.get("output", "")
#                 asyncio.run(emitter.result({"output": final_output}))
#                 asyncio.run(emitter.finish("RCA_Agent"))
#                 return {"steps": run_trace, "final_answer": final_output}
#
#         asyncio.run(emitter.finish("RCA_Agent"))
#         return {"steps": run_trace}
#
#     except Exception as e:
#         asyncio.run(emitter.error(str(e)))
#         return {"error": str(e)}