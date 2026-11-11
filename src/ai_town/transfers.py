"""Cash transfers between companies (§11.16): making forum deals payable.

At the forum, companies agreed to share the cost of written guidance ("我愿出10成本换共享")
and then could not pay: nothing in the run moved cash between companies, so every such
deal stayed a promise. With transfers on, a single-agent company may pay another company
(`transfer_cash`, `target_id` the payee, option {"amount": "<number>"}). The transfer is
immediate and final, and only the two companies know of it; the regulator does not see it.
It is neither spending nor revenue: only cash moves. Whether a promise made at the forum is
kept is left to the companies, and measured afterwards.

Organizations cannot pay yet, for the reason given in guidance.py. The rule stand-ins and
the utility baseline never pay.
"""

import math

from .memory import record
from .models import Transfer, TransferState, World

# Mechanics of transfers; saved runs continue only under the same one.
TRANSFER_VERSION = "transfers-v1"
ACTION = "transfer_cash"
SHOWN_TRANSFERS = 8
NOTE = (
    "可以向其他企业转账：动作 transfer_cash，target_id 为收款企业 id，option 为 "
    '{"amount": "金额"}，金额是不超过 max_amount 的正数，例如兑现论坛上约定的费用分摊。'
    "转账立即到账、不能撤回，只有双方知道，不计入经营支出。"
)


def amount_of(option: dict | None) -> float | None:
    """The amount an option names, if it is one positive finite number."""
    if not isinstance(option, dict) or set(option) != {"amount"}:
        return None
    try:
        amount = float(option["amount"])
    except (TypeError, ValueError):
        return None
    return amount if math.isfinite(amount) and amount > 0 else None


def limit(world: World, company_id: str) -> float:
    """The most a company may transfer now."""
    cash = max(0.0, world.companies[company_id].cash)
    cap = world.transfers.max_amount
    return round(min(cash, cap) if cap is not None else cash, 2)


def visible_transfers(world: World, company_id: str) -> dict:
    """What a company paid and received, most recent last."""
    sent = [t for t in world.transfers.transfers if t.payer == company_id]
    received = [t for t in world.transfers.transfers if t.payee == company_id]
    return {
        "note": NOTE,
        "max_amount": limit(world, company_id),
        "sent": [
            {"week": t.week, "to": t.payee, "amount": t.amount, "reason": t.reason}
            for t in sent[-SHOWN_TRANSFERS:]
        ],
        "received": [
            {"week": t.week, "from": t.payer, "amount": t.amount, "reason": t.reason}
            for t in received[-SHOWN_TRANSFERS:]
        ],
    }


class TransferOperations:
    """Kernel mixin: cash transfers between companies."""

    def init_transfers(self) -> None:
        config = self.scenario.transfers
        if config.enabled and self.world.transfers is None:
            self.world.transfers = TransferState(max_amount=config.max_amount)

    def transfer_cash(self, payer: str, payee: str, amount: float, reason: str) -> None:
        amount = round(amount, 2)
        self.world.companies[payer].cash -= amount
        self.world.companies[payee].cash += amount
        transfer = Transfer(
            id=self.identifier("transfer"),
            week=self.world.week,
            payer=payer,
            payee=payee,
            amount=amount,
            reason=reason[:300],
        )
        self.world.transfers.transfers.append(transfer)
        source = self.emit(
            "cash_transferred",
            payer,
            transfer_id=transfer.id,
            payer=payer,
            payee=payee,
            amount=amount,
            reason=transfer.reason,
        )
        names = {cid: c.profile.name for cid, c in self.world.companies.items()}
        week = self.world.week
        record(self.world.companies[payer], week, source, f"向{names[payee]}转账{amount:g}")
        record(
            self.world.companies[payee],
            week,
            source,
            f"收到{names[payer]}转账{amount:g}：{transfer.reason[:100]}",
        )
