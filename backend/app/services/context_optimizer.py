import hashlib
import re
from dataclasses import dataclass


def normalized_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().casefold()


def shingles(value: str, width: int) -> set[str]:
    words = normalized_text(value).split()
    if len(words) <= width:
        return {" ".join(words)} if words else set()
    return {" ".join(words[index:index + width]) for index in range(len(words) - width + 1)}


def overlap(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / min(len(left), len(right))


@dataclass(frozen=True)
class OptimizationResult:
    points: list
    metadata: dict


def optimize_chunks(points, settings) -> OptimizationResult:
    ranked = list(points) if any("retrieval_rank_score" in (p.payload or {}) for p in points) else sorted(points, key=lambda point: (-float(point.score), str(point.id)))
    unique = []
    fingerprints: set[str] = set()
    shingle_sets: list[set[str]] = []
    exact_removed = 0
    overlap_removed = 0
    for point in sorted(ranked, key=lambda point: (-float(point.score), str(point.id))):
        text = (point.payload or {}).get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        normalized = normalized_text(text)
        fingerprint = hashlib.sha256(normalized.encode()).hexdigest()
        if fingerprint in fingerprints:
            exact_removed += 1
            continue
        candidate_shingles = shingles(text, settings.context_shingle_words)
        if any(overlap(candidate_shingles, existing) >= settings.context_overlap_threshold
               for existing in shingle_sets):
            overlap_removed += 1
            continue
        fingerprints.add(fingerprint)
        shingle_sets.append(candidate_shingles)
        unique.append(point)

    unique.sort(key=ranked.index)

    # Greedy relevance ranking with a small same-document repetition penalty.
    remaining = list(unique)
    diversified = []
    document_counts: dict[str, int] = {}
    while remaining and len(diversified) < settings.context_max_chunks:
        best = max(
            remaining,
            key=lambda point: (
                (1 - ranked.index(point) / max(1, len(ranked))) - settings.context_document_repeat_penalty * document_counts.get(
                    str((point.payload or {}).get("document_id", "")), 0,
                ),
                -ranked.index(point),
            ),
        )
        remaining.remove(best)
        diversified.append(best)
        document_id = str((best.payload or {}).get("document_id", ""))
        document_counts[document_id] = document_counts.get(document_id, 0) + 1

    return OptimizationResult(diversified, {
        "retrieved_chunks": len(points),
        "valid_text_chunks": len(unique) + exact_removed + overlap_removed,
        "exact_duplicates_removed": exact_removed,
        "overlapping_chunks_removed": overlap_removed,
        "unique_chunks": len(unique),
        "ranked_chunks": len(diversified),
        "overlap_threshold": settings.context_overlap_threshold,
        "shingle_words": settings.context_shingle_words,
        "document_repeat_penalty": settings.context_document_repeat_penalty,
    })
