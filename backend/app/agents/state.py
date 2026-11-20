"""Общее состояние всех агентов (short-term memory: MessagesState + то, что на экране у пользователя)."""
from langgraph.graph import MessagesState


class AgentState(MessagesState):
    user_id: str
    ui: dict                 # {lens, view_mode, sel_id, active_ids, intent?, text?}  — приходит с фронтенда
    route: dict              # решение supervisor: {agent, intent, reason}
    query: str               # рабочий (возможно переписанный) запрос навигатора
    rewrites: int
    retrieved: list[dict]    # найденные узлы: {id,type,name,summary,score}
    relevance: float
    missing: str
    action: dict             # GraphActionPayload.model_dump()
    answer: str
    proposal: dict           # Proposal + дубли + позиции соседей, ждёт HITL
    decision: dict           # ответ человека: {decision: approve|edit|reject, ...}
    exam: dict               # {mode, i, n, node_ids, question, expected, history}
    judge: dict              # JudgeReport.model_dump()
    result: dict             # итог записи в БД: {created: [...], relations: n}
