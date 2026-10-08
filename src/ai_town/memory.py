from .models import Company, Memory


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
