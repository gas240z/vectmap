"""LLM-as-a-Judge (Урок #34): оценка ответов системы и ответов пользователя на экзамене."""
from __future__ import annotations

import logging

from langsmith import traceable

from .schemas import ExamGrade, JudgeReport

log = logging.getLogger("vectmap.agents.judge")

JUDGE_SYSTEM = (
    "Sən qraf üzrə tədris köməkçisinin cavablarının ciddi müstəqil hakimisən. Cavabı 0-dan 1-ə qədər üç metrika ilə qiymətləndir.\n"
    "groundedness — cavabın hər iddiası verilən qraf qovşaqları ilə təsdiqlənir (uydurma, kənar faktlar = mənfi).\n"
    "answer_relevance — cavab verilmiş suala həqiqətən cavab verir.\n"
    "path_completeness — cavabda marşrutun əsas qovşaqları və əlaqələri göstərilib; vacib halqalar buraxılmayıb.\n"
    "unsupported_claims-də qovşaqlara söykənməyən iddiaları sadala. Səbəbsiz tərifləmə."
)


def _nodes_block(nodes: list[dict], limit: int = 30) -> str:
    return "\n".join(f"- id={n['id']} {n['name']}: {(n.get('summary') or '')[:220]}" for n in nodes[:limit]) or "(boş)"


@traceable(name="llm_judge.response", run_type="chain", tags=["judge"])
def judge_response(llm, question: str, answer: str, retrieved: list[dict]) -> JudgeReport:
    try:
        rep = llm.with_structured_output(JudgeReport).invoke([
            ("system", JUDGE_SYSTEM),
            ("user", f"Sual: {question}\n\nCavab verənə əlçatan qraf qovşaqları:\n{_nodes_block(retrieved)}\n\nCavab:\n{answer}"),
        ])
        if rep is None:
            raise ValueError("model strukturlu cavab qaytarmadı")
        return rep
    except Exception as e:  # noqa: BLE001 — судья не должен ронять основной ответ
        log.warning("judge_response: %s", e)
        return JudgeReport(groundedness=0, answer_relevance=0, path_completeness=0,
                           rationale=f"hakim əlçatmazdır ({type(e).__name__})")


@traceable(name="llm_judge.exam", run_type="chain", tags=["judge", "exam"])
def grade_exam_answer(llm, question: str, expected: list[str], user_answer: str, nodes: list[dict]) -> ExamGrade:
    """Оценка 1–10; освоенные и требующие повторения узлы выбираются ТОЛЬКО из переданных nodes."""
    ids = {n["id"] for n in nodes}
    try:
        g: ExamGrade = llm.with_structured_output(ExamGrade).invoke([
            ("system",
             "Sən imtahançısan. Tələbənin cavabını etalon tezislərə və qovşaq təsvirlərinə görə 1–10 şkalası ilə qiymətləndir "
             "(10 — tam və dəqiq, 1 — yanlış və ya boş). mastered_node_ids-ə tələbənin düzgün izah etdiyi qovşaqları, "
             "review_node_ids-ə boşluq və ya səhv olanları yaz. Yalnız siyahıdan id istifadə et. feedback — Azərbaycan dilində "
             "2–4 cümlə: nə düzgündür, nə buraxılıb, nəyi təkrar etmək lazımdır."),
            ("user", f"Sual: {question}\nEtalon tezislər: {'; '.join(expected)}\n\nQovşaqlar:\n{_nodes_block(nodes)}\n\n"
                     f"Tələbənin cavabı:\n{user_answer}"),
        ])
    except Exception as e:  # noqa: BLE001
        log.warning("grade_exam_answer: %s", e)
        return ExamGrade(score=1, review_node_ids=list(ids), feedback=f"Qiymətləndirmək alınmadı ({type(e).__name__}). Yenidən cəhd edin.")
    g.mastered_node_ids = [i for i in g.mastered_node_ids if i in ids]
    g.review_node_ids = [i for i in g.review_node_ids if i in ids and i not in g.mastered_node_ids]
    return g
