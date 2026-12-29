"""Offline simulation. Real balances and charges belong to the server."""

from dataclasses import replace
from decimal import Decimal

from karmesh_contracts.account import Account


class DemoGateway:
    # Fixed usage makes the example reproducible regardless of prompt length.
    usage = ((1000, 100), (2000, 300))

    def __init__(self) -> None:
        self.account = Account(
            "demo-text", "demo-v1", Decimal("2.50"), Decimal(10), Decimal(1)
        )

    def chat(self, prompt: str) -> tuple[str, Decimal]:
        if not prompt.strip():
            raise ValueError("Empty message")
        account = self.account
        cost = (
            sum(
                incoming * account.input_per_million
                + outgoing * account.output_per_million
                for incoming, outgoing in self.usage
            )
            / 1_000_000
        )
        if cost > account.available_usd:
            raise ValueError("Insufficient demo credit. Restart to reset.")
        self.account = replace(account, available_usd=account.available_usd - cost)
        return "Demo reply: your message stayed on this device.", cost
