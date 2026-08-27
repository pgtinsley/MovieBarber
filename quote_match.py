from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Iterable


TOKEN_RE = re.compile(r"[\w']+", re.UNICODE)


@dataclass(frozen=True)
class TimedWord:
    text: str
    start: float
    end: float

    @property
    def normalized(self) -> str:
        pieces = TOKEN_RE.findall(self.text.casefold())
        return "".join(pieces)


def normalize_tokens(text: str) -> list[str]:
    return TOKEN_RE.findall(text.casefold())


def _score(needle: list[str], candidate: list[str]) -> float:
    if not needle or not candidate:
        return 0.0
    sequence = SequenceMatcher(None, needle, candidate).ratio()
    needle_set, candidate_set = set(needle), set(candidate)
    overlap = len(needle_set & candidate_set) / max(1, len(needle_set))
    length_penalty = min(len(needle), len(candidate)) / max(len(needle), len(candidate))
    return 0.62 * sequence + 0.28 * overlap + 0.10 * length_penalty


def find_quote_matches(
    words: Iterable[TimedWord], quote: str, limit: int = 3
) -> list[dict]:
    usable = [word for word in words if word.normalized]
    transcript_tokens = [word.normalized for word in usable]
    needle = normalize_tokens(quote)
    if not usable or not needle:
        return []

    target_len = len(needle)
    min_len = max(1, int(target_len * 0.62))
    max_len = min(len(usable), max(min_len, int(target_len * 1.48) + 1))
    candidates: list[tuple[float, int, int]] = []

    for start_idx in range(len(usable)):
        for length in range(min_len, max_len + 1):
            end_idx = start_idx + length
            if end_idx > len(usable):
                break
            score = _score(needle, transcript_tokens[start_idx:end_idx])
            candidates.append((score, start_idx, end_idx))

    candidates.sort(reverse=True)
    chosen: list[tuple[float, int, int]] = []
    for score, start_idx, end_idx in candidates:
        # Suppress nearly identical overlapping windows in the top results.
        overlaps = any(
            max(start_idx, old_start) < min(end_idx, old_end)
            for _, old_start, old_end in chosen
        )
        if overlaps:
            continue
        chosen.append((score, start_idx, end_idx))
        if len(chosen) == limit:
            break

    results = []
    for score, start_idx, end_idx in chosen:
        selected = usable[start_idx:end_idx]
        results.append(
            {
                "score": round(score, 4),
                "confidence": round(score * 100),
                "start": round(selected[0].start, 3),
                "end": round(selected[-1].end, 3),
                "text": " ".join(word.text.strip() for word in selected).strip(),
            }
        )
    return results
