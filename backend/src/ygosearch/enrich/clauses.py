"""Split a card's text into clauses (one effect each), by rules on Konami's standard wording.

What the real text looks like (snapshot v147.60, measured 3 Nov 2026):
- Effects are sentences. Line breaks only separate an Extra Deck material line and bullet lists.
- Extra Deck monsters start with a material line ("2+ Effect Monsters") with no end punctuation.
- Bullets with their own ":" are separate effects (Scarm); bullets without one are a list inside
  the previous effect (Ash Blossom). A sentence ending in ";" or ":" right before bullets is a
  shared header (Cosmic Blazar Dragon's cost) and is repeated in front of each bullet clause.
- "You can only use ... once per turn" sentences are limits, not effects: "this effect" belongs to
  the previous clause; "each"/"1 of these" effects and "activate 1 ..." apply to the whole card.
- Periods inside quotes ("B.E.S."), brackets and after "min."/"max." don't end a sentence.

Cards the rules can't split cleanly get reasons in `needs_llm` (the LLM fallback, step 1 of
Phase 3 in docs/PLAN.md).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

EXTRA_DECK = {"fusion", "synchro", "xyz", "link", "fusion_pendulum", "synchro_pendulum",
              "xyz_pendulum"}  # fmt: skip
FLAVOR_ONLY = {"normal", "normal_pendulum"}  # the monster part is flavor text, not effects

_LIMIT = re.compile(r"^You can only (use|activate|Special Summon|Summon|control|apply)\b", re.I)
_LIMIT_PREVIOUS = re.compile(r"\b(this|the) effect of\b|\bthis way\b", re.I)
_ABBREVIATION = re.compile(r"\b(min|max)\.$", re.I)


@dataclass
class Clause:
    text: str
    section: str  # "monster" | "pendulum"
    limit: str | None = None  # a limit sentence about this clause only ("this effect")


@dataclass
class SplitCard:
    materials: str | None = None
    clauses: list[Clause] = field(default_factory=list)
    card_limits: list[str] = field(default_factory=list)  # limits over several clauses / the card
    needs_llm: list[str] = field(default_factory=list)  # why the rules aren't trusted here


def sentences(line: str) -> list[str]:
    """Split one line at ". " outside quotes and brackets; "min."/"max." don't end a sentence."""
    out, start, depth, in_quote = [], 0, 0, False
    for i, ch in enumerate(line):
        if ch == '"':
            in_quote = not in_quote
        elif ch == "(" and not in_quote:
            depth += 1
        elif ch == ")" and not in_quote:
            depth = max(0, depth - 1)
            end = i + 1
            # "(Transfer its materials to this card.)" is a sentence of its own
            if depth == 0 and line[i - 1] == "." and (end == len(line) or line[end] == " "):
                out.append(line[start:end].strip())
                start = end
        elif ch == "." and not in_quote and depth == 0:
            end = i + 1
            at_break = end == len(line) or line[end] == " "
            if at_break and not _ABBREVIATION.search(line[start:end]):
                out.append(line[start:end].strip())
                start = end
    rest = line[start:].strip()
    if rest:
        out.append(rest)
    return [s for s in out if s]


def _balanced(text: str) -> bool:
    return text.count('"') % 2 == 0 and text.count("(") == text.count(")")


def split_section(text: str, section: str, frame_type: str, result: SplitCard) -> None:
    lines = [ln.strip() for ln in text.replace("\r\n", "\n").split("\n") if ln.strip()]
    if not lines:
        return
    if not _balanced(text):
        result.needs_llm.append(f"{section}: unbalanced quotes or brackets")
    first = lines[0]
    if section == "monster" and frame_type in EXTRA_DECK and first[-1] not in ".;:":
        result.materials = first
        lines = lines[1:]

    clauses: list[Clause] = []
    i = 0
    while i < len(lines):
        if lines[i].startswith("●"):
            bullets = []
            while i < len(lines) and lines[i].startswith("●"):
                bullets.append(lines[i].lstrip("● ").strip())
                i += 1
            _attach_bullets(bullets, clauses, section, result)
            continue
        for s in sentences(lines[i]):
            if _LIMIT.match(s):
                if _LIMIT_PREVIOUS.search(s) and clauses and clauses[-1].limit is None:
                    clauses[-1].limit = s
                else:
                    result.card_limits.append(s)
            elif s.startswith("(") and s.endswith(")") and clauses:
                clauses[-1].text += " " + s  # a note on the previous effect
            else:
                clauses.append(Clause(s, section))
        i += 1
    result.clauses.extend(clauses)


def _attach_bullets(
    bullets: list[str], clauses: list[Clause], section: str, result: SplitCard
) -> None:
    # An effect of its own has a condition (":"), a cost (";" as in "You can X; Y") or starts
    # with "You can"; a list item ("Add a card from the Deck to the hand.") has none of these.
    own = [":" in b or ";" in b or b.startswith("You can") for b in bullets]
    header = clauses[-1] if clauses and clauses[-1].text[-1] in ";:" else None
    if all(own):  # separate effects; a header (shared cost/choice) goes in front of each
        if header:
            clauses.pop()
        for b in bullets:
            clauses.append(Clause(f"{header.text} {b}" if header else b, section))
    elif not any(own) and clauses:  # a list inside the previous effect
        clauses[-1].text += " " + " ".join(f"● {b}" for b in bullets)
    else:
        result.needs_llm.append(f"{section}: bullets mix own effects and list items")
        clauses.extend(Clause(b, section) for b in bullets)


def split_card(raw: dict[str, Any]) -> SplitCard:
    """Clauses for one raw API card. Pendulum parts come from the API's own fields."""
    frame = raw.get("frameType") or ""
    result = SplitCard()
    if "pend_desc" in raw or "monster_desc" in raw:
        split_section(raw.get("pend_desc") or "", "pendulum", frame, result)
        monster = raw.get("monster_desc") or ""
    else:
        monster = raw.get("desc") or ""
    if frame not in FLAVOR_ONLY:
        split_section(monster, "monster", frame, result)
    # Extra Deck monsters with only a material line (Aqua Dragon) have no effects: that's fine.
    if not result.clauses and frame not in FLAVOR_ONLY and result.materials is None:
        result.needs_llm.append("no clauses found")
    return result
