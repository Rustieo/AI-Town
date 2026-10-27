import re

from .models import Company, Memory, RoleMemory, RoleState


def retrieve(company: Company, limit: int = 8) -> list[dict]:
    return [m.model_dump() for m in company.memories[-limit:]]


def record(
    company: Company, week: int, source_event: str, text: str, kind: str = "experience"
) -> None:
    company.memories.append(
        Memory(
            week=week,
            source_event=source_event,
            visibility=company.profile.id,
            text=text,
            kind=kind,
        )
    )


# Roles (§7.7): each role remembers only what it saw. The snapshot keeps a recent window;
# every memory names its source event, so the full stream stays in the append-only log.
ROLE_WINDOW = 60
IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z_]*-[A-Za-z0-9]+")


def role_record(
    state: RoleState, week: int, source: str, text: str, importance: float = 0.3
) -> None:
    state.memories = [
        *state.memories,
        RoleMemory(week=week, source=source, text=text, importance=importance),
    ][-ROLE_WINDOW:]
    state.memory_count += 1


def role_retrieve(state: RoleState, week: int, query: str = "", limit: int = 8) -> list[dict]:
    """Rank by recency, importance and identifiers shared with the query (cases, products,
    obligations), as in Generative Agents; the result is in time order."""
    wanted = set(IDENTIFIER.findall(query))

    def score(memory: RoleMemory) -> float:
        shared = set(IDENTIFIER.findall(memory.text)) & wanted
        return 0.98 ** (week - memory.week) + memory.importance + min(2, len(shared))

    ranked = sorted(state.memories, key=score, reverse=True)[:limit]
    return [m.model_dump() for m in sorted(ranked, key=lambda m: (m.week, state.memories.index(m)))]
