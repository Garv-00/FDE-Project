"""Which agent may call which tool: a declared, default-deny table checked in code before every tool call.

The table is the single place to review agent permissions. It sits outside the agents' prompts, so no instruction in
a document or question can widen it (prompt injection cannot add a tool). Every tool here is read-only; agents
never change data (they propose actions, a person takes them). To move to OPA or Cedar later, replace `authorize`.
"""

from services.runtime import AppError

AGENT_TOOLS: dict[str, frozenset[str]] = {
    "audit": frozenset({"case_status", "case_search"}),
    "procurement": frozenset({"po_status", "supplier_info", "sanctions_check", "contract_terms"}),
    "payments": frozenset({"payments_due", "case_search"}),
    "knowledge": frozenset({"search_documents", "policy_lookup"}),
}


def authorize(agent: str, tool: str, principal) -> None:
    if tool not in AGENT_TOOLS.get(agent, frozenset()):
        raise AppError("FORBIDDEN", f"Agent '{agent}' may not call tool '{tool}'.")
    if "read" not in principal.scopes:
        raise AppError("FORBIDDEN", "The caller may not read data.")
