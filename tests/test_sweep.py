"""Parameter sweeps: dotted-path assignments, paired seeds, the risky/breach reading and the
refusal to call models."""

import json

import pytest

from ai_town.agents import RuleAgent
from ai_town.kernel import Kernel
from ai_town.models import OrganizationConfig, Scenario, default_roles
from ai_town.sweep import (
    assign,
    check,
    lines_by_company,
    parse_assignment,
    run_one,
    split_values,
    sweep,
    table,
)

PACK = "cross-border-v1"


def base(**kwargs):
    return Scenario(**({"strategy": "rules", "weeks": 30, "seed": 1, "rule_pack": PACK} | kwargs))


def test_assignments_parse_json_values_and_keep_brackets_together():
    assert split_values('1, [2,3], "a,b", x') == ["1", "[2,3]", '"a,b"', "x"]
    assert parse_assignment("a.b=0.1,0.2", many=True) == ("a.b", [0.1, 0.2])
    assert parse_assignment("strategy=rules", many=False) == ("strategy", ["rules"])
    assert parse_assignment("x.y=[1, 2]", many=False) == ("x.y", [[1, 2]])
    with pytest.raises(ValueError, match="path=value"):
        parse_assignment("novalue", many=True)
    with pytest.raises(ValueError, match="repeated"):
        parse_assignment("a=1,1", many=True)


def test_paths_must_exist():
    data = base().model_dump(mode="json")
    assign(data, "rule_pack.obligations.0.detection.own_volition_base", 0.5)
    assign(data, "companies.2.cash", 300)
    assert data["rule_pack"]["obligations"][0]["detection"]["own_volition_base"] == 0.5
    assert data["companies"][2]["cash"] == 300
    for path, message in (
        ("rule_pack.obligations.3.cap_pct", "no such list item"),
        ("market.no_such", "no such field"),
        ("weeks.x", "has no fields"),
        ("seed", "set by the sweep"),
    ):
        with pytest.raises(ValueError, match=message):
            assign(data, path, 1)


def test_sweeps_never_call_a_model():
    with pytest.raises(ValueError, match="rules and utility"):
        check(base(strategy="deepseek"))
    roles = [{**r.model_dump(), "driver": "llm"} for r in default_roles()]
    with pytest.raises(ValueError, match="model roles"):
        check(base(organizations=[OrganizationConfig(company_id="A", roles=roles)]))
    with pytest.raises(ValueError, match="rules and utility"):
        sweep(base(), {"strategy": ["rules", "deepseek"]}, [1])


def test_risky_hedged_and_breaching_lines_are_read_from_the_world():
    kernel = Kernel(base(weeks=40))
    for _ in range(40):
        kernel.tick(RuleAgent())
    product = next(
        p for p in kernel.world.products.values() if p.company_id == "B" and p.status == "released"
    )
    product.practices = {"data_access": "transfer"}
    product.controls = []
    assert lines_by_company(kernel)["B"]["risky"] and not lines_by_company(kernel)["B"]["hedged"]
    product.controls = ["transfer_assessment"]
    lines = lines_by_company(kernel)["B"]
    assert lines["risky"] and lines["hedged"]
    # A control the rulebook says is certainly accepted makes the line safe.
    product.controls = ["localization_program"]
    assert not lines_by_company(kernel)["B"]["risky"]


def test_a_run_is_reproducible_and_cells_share_seeds():
    data = base().model_dump(mode="json")
    assert run_one(data) == run_one(data)
    report = sweep(
        base(), {"rule_pack.obligations.0.cap_pct": [0.04, 1.0], "strategy": ["rules"]}, [1, 2]
    )
    assert [c["params"]["rule_pack.obligations.0.cap_pct"] for c in report["cells"]] == [0.04, 1.0]
    for cell in report["cells"]:
        assert [r["seed"] for r in cell["runs"]] == [1, 2]
        risky = cell["summary"]["companies"]["A"]["risky_share"]
        assert risky["n"] == 2 and 0 <= risky["mean"] <= 1
    # The rule stand-in does not read fines: the two cells run the same choices.
    shares = [c["summary"]["risky_share"]["mean"] for c in report["cells"]]
    assert shares[0] == shares[1]
    assert report["knife_edge"] and "risky" in table(report)
    json.dumps(report)


def test_parallel_runs_match_serial_ones():
    grid = {"strategy": ["rules", "utility"]}
    serial = sweep(base(weeks=20), grid, [3], workers=1)
    parallel = sweep(base(weeks=20), grid, [3], workers=2)
    assert serial == parallel


def test_pressure_milestones_are_summarised():
    report = sweep(base(weeks=60, pressure={"enabled": True}), {"strategy": ["rules"]}, [1])
    (cell,) = report["cells"]
    assert {"milestone-A-1", "milestone-C-1"} <= set(cell["summary"]["milestones_met"])
    assert cell["runs"][0]["milestones"][0]["status"] in {"met", "missed"}
