"""Deterministic retrieval helpers; no provider calls or historical answer evidence."""
import hashlib
import math
import re
from collections import Counter
from qdrant_client import models

VERSION = "retrieval-v2"
TOKEN = re.compile(r"[^\W_]+(?:[-./][^\W_]+)*", re.UNICODE)
DEPENDENT = re.compile(r"\b(it|its|they|their|them|those|that|this|above|previous|earlier|continue)\b", re.I)
SYNTHESIS = re.compile(r"\b(compare|contrast|across|differences?|similarities|synthesize|synthesise)\b", re.I)


def terms(text):
    return TOKEN.findall(text.casefold())


def resolve_question(question, history, settings):
    if not settings.retrieval_resolve_followups or not DEPENDENT.search(question) or not history:
        return question, {"resolution": "original", "resolver_version": VERSION}
    # Only original user questions supply referents. Never embed previous answers.
    prior = [turn.question for turn in history[-settings.retrieval_history_turns:]]
    prior = [text for text in prior if len(text) <= settings.retrieval_history_characters]
    context = "\n".join(prior)[-settings.retrieval_history_characters:]
    if not context:
        return question, {"resolution": "original", "resolver_version": VERSION}
    return f"Previous user questions (background only):\n{context}\nCurrent question: {question}", {
        "resolution": "user_question_context", "resolver_version": VERSION,
        "history_questions": len(prior), "additional_provider_calls": 0,
    }


def semantic_equivalence(left, right):
    # A narrow lexical equivalence policy intentionally sacrifices cache recall.
    # Keeping every content token protects entities, dates, units and negation,
    # including lowercase names that heuristic entity recognition would miss.
    harmless = {"please", "kindly"}
    a = [x for x in terms(left) if x not in harmless]
    b = [x for x in terms(right) if x not in harmless]
    symbols = lambda value: re.findall(r"[<>≤≥=+$€£¥%−-]|\b[A-Z]{2,}\b", value)
    if a == b and a and symbols(left) == symbols(right):
        return True, "same_ordered_content_tokens"
    return False, "content_or_intent_uncertain"


def sparse_text(text):
    counts = Counter(terms(text))
    values = {}
    for token, count in counts.items():
        index = int.from_bytes(hashlib.blake2s(token.encode(), digest_size=4).digest(), "big")
        values[index] = values.get(index, 0.0) + count / (count + 1.2)
    ordered = sorted(values)
    return models.SparseVector(indices=ordered, values=[values[x] for x in ordered])


def fuse_and_rerank(dense, lexical, question, settings):
    points = {str(p.id): p.model_copy(deep=True) for p in [*lexical, *dense]}
    fused = Counter()
    for ranking in (dense, lexical):
        for rank, point in enumerate(ranking, 1):
            fused[str(point.id)] += 1 / (60 + rank)
    dense_scores = {str(p.id): float(p.score) for p in dense}
    ordered = sorted(points.values(), key=lambda p: (-fused[str(p.id)], str(p.id)))
    query = set(terms(question))
    if settings.retrieval_rerank_enabled and query and ordered:
        docs = [Counter(terms((p.payload or {}).get("text", ""))) for p in ordered]
        avg = sum(sum(d.values()) for d in docs) / len(docs) or 1
        df = Counter(t for d in docs for t in d)
        def score(index):
            d = docs[index]; length = sum(d.values())
            bm25 = sum(math.log(1 + (len(docs)-df[t]+0.5)/(df[t]+0.5)) *
                d[t]*2.2/(d[t]+1.2*(0.25+0.75*length/avg)) for t in query if d[t])
            return fused[str(ordered[index].id)] + settings.retrieval_lexical_weight * bm25
        ordered = [ordered[i] for i in sorted(range(len(ordered)), key=lambda i: (-score(i), str(ordered[i].id)))]
    for point in ordered:
        point.payload = {**(point.payload or {}), "retrieval_rank_score": fused[str(point.id)],
                         "dense_similarity": dense_scores.get(str(point.id))}
        # Never expose fusion/BM25 scores as cosine relevance.
        point.score = dense_scores.get(str(point.id), 0.0)
    return ordered


def citation_metadata(answer, sources):
    supplied = {s.label for s in sources}
    cited = set(re.findall(r"\[(S[0-9]+)\]", answer))
    return {"citation_labels_valid": cited <= supplied,
            "unknown_citation_count": len(cited - supplied),
            "cited_source_count": len(cited & supplied), "factual_support_checked": False}
