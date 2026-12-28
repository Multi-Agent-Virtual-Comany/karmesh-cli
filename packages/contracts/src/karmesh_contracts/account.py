"""Read-only view of the account returned by the gateway."""
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Account:
    model: str
    price_version: str
    input_per_million: Decimal
    output_per_million: Decimal
    available_usd: Decimal
