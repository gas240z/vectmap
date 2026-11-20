"""Pydantic-контракты агентов (Урок #29: Structured Output). Фронтенд исполняет их без разбора текста."""
from typing import Literal

from pydantic import BaseModel, Field

# режимы раскладки из graph.js: MODES
ViewMode = Literal["network", "orbit", "clusters", "flow", "holdings", "vectors"]
CameraPreset = Literal["overview", "focus", "fly_along", "top_down"]
Intent = Literal["navigate", "curate", "exam", "cheatsheet", "chat"]


class GraphActionPayload(BaseModel):
    """Что агент делает на 3D-сцене пользователя. id — это entities.id (число)."""

    focused_nodes: list[int] = Field(default_factory=list, description="id узлов, на которые навести камеру")
    highlighted_path: list[int] = Field(
        default_factory=list, description="упорядоченный маршрут рассуждения: id узлов от начала к концу")
    suggested_view_mode: ViewMode = "network"
    confidence_score: float = Field(0.5, ge=0, le=1, description="уверенность в ответе, 0..1")


class ViewportCommand(BaseModel):
    mode: ViewMode | None = None
    focus_node_ids: list[int] = Field(default_factory=list)
    highlight_edges: list[tuple[int, int]] = Field(default_factory=list)
    camera_preset: CameraPreset = "focus"


class SearchFilters(BaseModel):
    lens: str | None = Field(None, description="название среза (вкладка слева), например «Основы ML»")
    entity_types: list[str] | None = Field(None, description="ключи типов: method, concept, tool, course, note…")
    min_similarity: float = 0.0


class Route(BaseModel):
    """Решение Supervisor'а."""

    agent: Literal["navigator", "curator", "examiner"]
    intent: Intent
    reason: str = Field(description="одно предложение: почему выбран этот агент")


class GradeResult(BaseModel):
    relevant_ids: list[int] = Field(description="id найденных узлов, реально относящихся к вопросу")
    score: float = Field(ge=0, le=1, description="насколько найденное покрывает вопрос")
    missing: str = Field("", description="чего не хватает, если score низкий")


class ProposedEntity(BaseModel):
    name: str
    type: str = Field(description="ключ типа из domain.json")
    summary: str = Field(description="2–3 предложения, самодостаточное описание")
    meta: dict = Field(default_factory=dict)


class ProposedRelation(BaseModel):
    src: str = Field(description="name предлагаемой сущности или существующей записи")
    dst: str
    kind: str = Field(description="ключ вида связи из domain.json")


class Proposal(BaseModel):
    """Содержимое «призрачного узла»: ждёт Approve / Edit / Reject."""

    entities: list[ProposedEntity] = Field(default_factory=list)
    relations: list[ProposedRelation] = Field(default_factory=list)


class ExamQuestion(BaseModel):
    question: str
    target_node_ids: list[int]
    expected_points: list[str] = Field(description="ключевые тезисы эталонного ответа")


class ExamGrade(BaseModel):
    score: int = Field(ge=1, le=10)
    mastered_node_ids: list[int] = Field(default_factory=list)
    review_node_ids: list[int] = Field(default_factory=list)
    feedback: str


class JudgeReport(BaseModel):
    """LLM-as-a-Judge для ответов системы (Урок #34). Шкала 0..1."""

    groundedness: float = Field(ge=0, le=1, description="ответ опирается только на найденные узлы")
    answer_relevance: float = Field(ge=0, le=1)
    path_completeness: float = Field(ge=0, le=1, description="полнота маршрута и связей по теме")
    unsupported_claims: list[str] = Field(default_factory=list)
    rationale: str = ""
