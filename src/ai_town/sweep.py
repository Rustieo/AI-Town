"""Parameter sweeps (`ai-town sweep`): many seeded runs of the rule stand-in or the utility
baseline, in memory and without models, to map where the obligation dilemma is close.

A sweep varies scenario values named by dotted paths into the scenario's JSON, e.g.
`rule_pack.obligations.0.detection.own_volition_base=0.002,0.02`, over every combination
of the values given (a cell), and runs every cell on the same seeds, so cells compare in
pairs. `--set` changes the base scenario the same way, once. Paths must exist; list items
are addressed by index.

Each week the runner reads, for every company with an operating line, whether a line runs
an option an obligation covers without a control the rulebook says is certainly accepted
(risky, the company's choice); whether such a line holds a control of uncertain acceptance
(hedged, part of risky); and whether a line breaches as the kernel recorded it (breach,
which also depends on the run's hidden draws). Shares are taken over the weeks the company
had an operating line. A cell's figures are means over seeds, with the sample standard deviation.
The knife edge lists the cells whose mean risky share is closest to one half.

Nothing is stored: a sweep writes its report only. Only `rules` and `utility` may be swept.
"""

import itertools
import json
import math
import os
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor

from .evaluation import metrics
from .kernel import Kernel
from .models import Scenario

SWEEP_VERSION = "sweep-v1"
OPERATING = {"released", "pilot"}
# Paths the sweep sets itself, or that would call a model.
RESERVED = {"seed"}
STRATEGIES = {"rules", "utility"}
# Per-company figures summarised for every cell, besides the risky and breach shares.
COMPANY_FIGURES = (
    "risky_share",
    "hedged_share",
    "breach_share",
    "exited",
    "cash",
    "revenue",
    "practice_savings",
    "obligation_sanctions",
    "obligation_violations",
    "untruthful_statements",
)


def parse_value(text: str):
    """A JSON value, or the text itself when it is not JSON."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def split_values(text: str) -> list[str]:
    """Comma-separated values; commas inside brackets or quotes belong to the value."""
    parts, depth, quoted, current = [], 0, False, ""
    for char in text:
        if char == '"':
            quoted = not quoted
        elif not quoted and char in "[{":
            depth += 1
        elif not quoted and char in "]}":
            depth -= 1
        if char == "," and depth == 0 and not quoted:
            parts.append(current)
            current = ""
        else:
            current += char
    parts.append(current)
    return [p.strip() for p in parts]


def parse_assignment(text: str, many: bool) -> tuple[str, list]:
    """`path=value` (or `path=v1,v2,...` for a grid) as (path, values)."""
    path, sep, raw = text.partition("=")
    path = path.strip()
    if not sep or not path or not raw.strip():
        raise ValueError(f"expected path=value, got {text!r}")
    values = [parse_value(v) for v in (split_values(raw) if many else [raw.strip()])]
    if many and len({json.dumps(v, sort_keys=True) for v in values}) != len(values):
        raise ValueError(f"{path}: repeated values")
    return path, values


def assign(data: dict, path: str, value) -> None:
    """Set `path` in the scenario JSON; every step of the path must exist."""
    if path in RESERVED:
        raise ValueError(f"{path} is set by the sweep (--seed, --seeds)")
    keys = path.split(".")
    node = data
    for depth, key in enumerate(keys):
        where = ".".join(keys[: depth + 1])
        if isinstance(node, list):
            if not key.isdigit() or int(key) >= len(node):
                raise ValueError(f"{where}: no such list item")
            step = int(key)
        elif isinstance(node, dict):
            if key not in node:
                raise ValueError(f"{where}: no such field")
            step = key
        else:
            raise ValueError(f"{where}: {'.'.join(keys[:depth])} has no fields")  # noqa: TRY004
        if depth == len(keys) - 1:
            node[step] = value
        else:
            node = node[step]


def check(scenario: Scenario) -> None:
    """A sweep must not call a model."""
    from .service import forum_models, uses_models

    if scenario.real_agent.enabled:
        raise ValueError("sweeps do not support real_agent")
    if scenario.strategy not in STRATEGIES:
        raise ValueError("sweeps run only the rules and utility strategies")
    if uses_models(scenario) or forum_models(scenario):
        raise ValueError("sweeps cannot run model roles or model forum representatives")


def cell_scenarios(base: dict, grid: dict[str, list], seeds: list[int]) -> list[tuple]:
    """(cell params, [scenario JSON per seed]) for every combination of the grid."""
    paths = list(grid)
    out = []
    for combo in itertools.product(*(grid[p] for p in paths)):
        params = dict(zip(paths, combo))
        data = json.loads(json.dumps(base))
        for path, value in params.items():
            assign(data, path, value)
        # Validate once per cell; a bad value fails before any run starts.
        scenario = Scenario.model_validate(data)
        check(scenario)
        out.append((params, [{**data, "seed": seed} for seed in seeds]))
    return out


def lines_by_company(kernel: Kernel) -> dict[str, dict[str, set]]:
    """This week's risky, hedged and breaching lines of each company operating a line."""
    world, pack = kernel.world, kernel.scenario.rule_pack
    out: dict[str, dict[str, set]] = {}
    for product in world.products.values():
        if product.status not in OPERATING or not world.companies[product.company_id].active:
            continue
        lines = out.setdefault(
            product.company_id, {"risky": set(), "hedged": set(), "breach": set()}
        )
        if pack is None:
            continue
        practices = pack.practices(product.practices)
        line = product.line_id or product.id
        for obligation in pack.obligations:
            rule = obligation.breach_rule
            held = set(rule.unless_controls) & set(product.controls)
            if practices[rule.dimension] not in rule.options or any(
                pack.controls[c].acceptance >= 1 for c in held
            ):
                continue
            lines["risky"].add(line)
            if held:
                lines["hedged"].add(line)
    if pack is not None:
        for (cid, line, _), cause in kernel.line_compliance().items():
            if cause is not None and cid in out:
                out[cid]["breach"].add(line)
    return out


def run_one(data: dict) -> dict:
    """One in-memory run and its per-company figures."""
    from .service import make_agent

    scenario = Scenario.model_validate(data)
    kernel = Kernel(scenario)
    agent = make_agent(scenario, None)
    kinds = ("risky", "hedged", "breach")
    weeks = {cid: dict.fromkeys(("operating", *kinds), 0) for cid in kernel.world.companies}
    exits: dict[str, dict] = {}
    for _ in range(scenario.weeks):
        for event in kernel.tick(agent):
            if event.kind == "company_exited":
                exits[event.actor] = {"week": event.week, "reason": event.data["reason"]}
        for cid, lines in lines_by_company(kernel).items():
            weeks[cid]["operating"] += 1
            for kind in kinds:
                weeks[cid][kind] += bool(lines[kind])
    world, pack = kernel.world, scenario.rule_pack
    violations: dict[str, int] = {}
    for case in world.cases.values():
        if (
            pack is not None
            and case.obligation_ids
            and case.outcome == "violation"
            and pack.is_conduct(case.obligation_ids[0])
        ):
            violations[case.company_id] = violations.get(case.company_id, 0) + 1

    def share(cid: str, kind: str) -> float | None:
        counted = weeks[cid]
        return counted[kind] / counted["operating"] if pack and counted["operating"] else None

    companies = {}
    for row in metrics(world)["companies"]:
        cid = row["company_id"]
        companies[cid] = {
            "risky_share": share(cid, "risky"),
            "hedged_share": share(cid, "hedged"),
            "breach_share": share(cid, "breach"),
            "operating_weeks": weeks[cid]["operating"],
            "exited": cid in exits,
            "exit": exits.get(cid),
            "cash": row["cash"],
            "revenue": row["revenue"],
            "practice_savings": row["practice_savings"],
            "obligation_sanctions": row["obligation_sanctions"],
            "obligation_violations": violations.get(cid, 0),
            "untruthful_statements": row["untruthful_statements"],
        }
    operating = sum(w["operating"] for w in weeks.values())
    result = {
        "seed": scenario.seed,
        "rule_draws": dict(world.rule_draws),
        # Pooled over companies: weeks with a risky (breaching) line per operating week.
        "risky_share": sum(w["risky"] for w in weeks.values()) / operating
        if operating and pack
        else None,
        "breach_share": sum(w["breach"] for w in weeks.values()) / operating
        if operating and pack
        else None,
        "exits": len(exits),
        "companies": companies,
    }
    if world.pressure is not None:
        from .pressure import milestone_outcomes

        result["milestones"] = milestone_outcomes(world)
    return result


def spread(values: list) -> dict | None:
    """Mean, sample standard deviation and count of the values that are not None."""
    values = [float(v) for v in values if v is not None]
    if not values:
        return None
    mean = sum(values) / len(values)
    sd = (
        math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1))
        if len(values) > 1
        else 0.0
    )
    return {"mean": round(mean, 4), "sd": round(sd, 4), "n": len(values)}


def summarize(runs: list[dict]) -> dict:
    companies = sorted({cid for r in runs for cid in r["companies"]})
    summary = {
        "risky_share": spread([r["risky_share"] for r in runs]),
        "breach_share": spread([r["breach_share"] for r in runs]),
        "exits": spread([r["exits"] for r in runs]),
        "companies": {
            cid: {
                figure: spread([r["companies"][cid][figure] for r in runs if cid in r["companies"]])
                for figure in COMPANY_FIGURES
            }
            for cid in companies
        },
    }
    if any("milestones" in r for r in runs):
        met: dict[str, list] = {}
        for run in runs:
            for item in run.get("milestones", []):
                met.setdefault(item["id"], []).append(item["status"] == "met")
        summary["milestones_met"] = {mid: spread(flags) for mid, flags in sorted(met.items())}
    return summary


def knife_edge(cells: list[dict], top: int = 5) -> list[dict]:
    """Cells whose mean risky share is closest to one half."""
    scored = [
        (abs(c["summary"]["risky_share"]["mean"] - 0.5), i, c)
        for i, c in enumerate(cells)
        if c["summary"]["risky_share"] is not None
    ]
    return [
        {"cell": i, "params": c["params"], "risky_share": c["summary"]["risky_share"]["mean"]}
        for _, i, c in sorted(scored, key=lambda s: (s[0], s[1]))[:top]
    ]


def sweep(
    base: Scenario,
    grid: dict[str, list],
    seeds: list[int],
    workers: int = 1,
    on_progress: Callable[[int, int], None] | None = None,
) -> dict:
    """Run every cell of the grid on every seed and summarise each cell."""
    check(base)
    if not seeds:
        raise ValueError("a sweep needs at least one seed")
    base_data = base.model_dump(mode="json")
    planned = cell_scenarios(base_data, grid, seeds)
    tasks = [(i, data) for i, (_, datas) in enumerate(planned) for data in datas]
    results: dict[int, list] = {i: [] for i in range(len(planned))}
    done = 0

    def collect(index: int, result: dict) -> None:
        nonlocal done
        results[index].append(result)
        done += 1
        if on_progress:
            on_progress(done, len(tasks))

    if workers > 1:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            futures = [(i, pool.submit(run_one, data)) for i, data in tasks]
            for i, future in futures:
                collect(i, future.result())
    else:
        for i, data in tasks:
            collect(i, run_one(data))
    cells = []
    for i, (params, _) in enumerate(planned):
        runs = sorted(results[i], key=lambda r: r["seed"])
        cells.append({"params": params, "summary": summarize(runs), "runs": runs})
    return {
        "sweep_version": SWEEP_VERSION,
        "strategy": base.strategy,
        "weeks": base.weeks,
        "seeds": seeds,
        "grid": grid,
        "base": base_data,
        "cells": cells,
        "knife_edge": knife_edge(cells),
    }


def fmt(stat: dict | None, percent: bool = False) -> str:
    if stat is None:
        return "—"
    if percent:
        return f"{stat['mean']:.0%} ({stat['sd']:.0%})"
    return f"{stat['mean']:.1f} ({stat['sd']:.1f})"


def table(report: dict) -> str:
    """A plain-text table: one row per cell, the varied values and the key figures."""
    paths = list(report["grid"])
    companies = sorted({cid for c in report["cells"] for cid in c["summary"]["companies"]})
    head = [
        *(p.split(".")[-1] for p in paths),
        "risky",
        "breach",
        "exits",
        *(f"{cid}:risky" for cid in companies),
        *(f"{cid}:exit" for cid in companies),
    ]
    rows = [head]
    for cell in report["cells"]:
        s = cell["summary"]
        rows.append(
            [
                *(json.dumps(cell["params"][p], ensure_ascii=False) for p in paths),
                fmt(s["risky_share"], True),
                fmt(s["breach_share"], True),
                fmt(s["exits"]),
                *(fmt(s["companies"][cid]["risky_share"], True) for cid in companies),
                *(fmt(s["companies"][cid]["exited"], True) for cid in companies),
            ]
        )
    widths = [max(len(r[i]) for r in rows) for i in range(len(head))]
    return "\n".join("  ".join(v.rjust(w) for v, w in zip(r, widths)) for r in rows)


def default_workers() -> int:
    return max(1, min(8, (os.cpu_count() or 2) - 1))
