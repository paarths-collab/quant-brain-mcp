"""Small, side-effect-free guards for the local dashboard entrypoints."""
from __future__ import annotations

import ipaddress
from decimal import localcontext


def is_loopback_address(address: object) -> bool:
    """Require an explicit loopback bind; an unset address binds publicly."""
    if not isinstance(address, str):
        return False
    if address.lower() == 'localhost':
        return True
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def normalized_amount(value: str, scale: str) -> str:
    """Convert a displayed amount into the engine's plain units without floats."""
    from quant_brain.core.financial_facts import SCALE_FACTORS, parse_decimal
    if scale not in SCALE_FACTORS:
        raise ValueError('Unknown amount scale')
    with localcontext() as context:
        context.prec = 80
        amount = parse_decimal(value) * SCALE_FACTORS[scale]
    parse_decimal(amount)
    return format(amount, 'f')


def threshold_unit(fact, measure: str) -> str:
    if measure == 'pct_change':
        return 'percent change'
    return {'monetary': f'{fact.currency} ones', 'count': 'count',
            'per_share': f'{fact.currency}/share', 'percent': 'percentage points',
            'ratio': 'ratio'}[fact.kind]
