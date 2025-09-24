"""Default pair and exchange definitions for Bybit bot."""
from __future__ import annotations

from decimal import Decimal
from typing import Dict, Iterable, List, Tuple, Union

PairKey = Tuple[str, str]
Number = Union[str, float, int, Decimal]


def to_decimal(value: Number) -> Decimal:
    """Convert a numeric-like value to ``Decimal`` without losing precision."""
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


DEFAULT_PAIR_DEFINITIONS: Dict[PairKey, Dict[str, Number]] = {
    ("BYBIT", "BTCUSDT"): {
        "base_coin": "BTC",
        "quote_coin": "USDT",
        "size_tick": "0.000001",
        "price_tick": "0.1",
        "money_tick": "0.0000001",
        "fee": "0.001",
        "min_order_qty": "0.000011",
        "min_order_amt": "5",
    },
    ("BYBIT", "ETHUSDT"): {
        "base_coin": "ETH",
        "quote_coin": "USDT",
        "size_tick": "0.00001",
        "price_tick": "0.01",
        "money_tick": "0.0000001",
        "fee": "0.001",
        "min_order_qty": "0.00029",
        "min_order_amt": "5",
    },
    ("BYBIT", "ETHBTC"): {
        "base_coin": "ETH",
        "quote_coin": "BTC",
        "size_tick": "0.00001",
        "price_tick": "0.000001",
        "money_tick": "0.00000000001",
        "fee": "0.001",
        "min_order_qty": "0.00029",
        "min_order_amt": "0.00005",
    },
    ("BYBIT", "XRPUSDT"): {
        "base_coin": "XRP",
        "quote_coin": "USDT",
        "size_tick": "0.01",
        "price_tick": "0.001",
        "money_tick": "0.000001",
        "fee": "0.001",
        "min_order_qty": "0.44",
        "min_order_amt": "5",
    },
}


DEFAULT_EXCHANGE_SETTINGS: Dict[str, Dict[str, Union[Dict[str, Number], List[str]]]] = {
    "BYBIT": {
        "money": {
            "initial_buy_money": "10",
            "initial_sell_money": "10",
            "wallet_hold": "500",
            "hold_threshold": "50",
        },
        "currencies": ["USDT", "BTC", "ETH", "XRP"],
    },
    "GMO": {
        "money": {
            "initial_buy_money": "500",
            "initial_sell_money": "500",
            "wallet_hold": "50000",
            "hold_threshold": "5000",
        },
        "currencies": ["JPY", "BTC", "ETH", "XRP", "SOL"],
    },
}


def normalise_pair_key(exchange: str, symbol: str) -> PairKey:
    return exchange.upper(), symbol.upper()


def merge_pair_definitions(*definitions: Dict[PairKey, Dict[str, Number]]) -> Dict[PairKey, Dict[str, Number]]:
    """Combine multiple definition dictionaries into a single mapping."""
    merged: Dict[PairKey, Dict[str, Number]] = {}
    for definition in definitions:
        for (exchange, symbol), params in definition.items():
            merged[normalise_pair_key(exchange, symbol)] = params
    return merged


def select_pairs(definitions: Dict[PairKey, Dict[str, Number]], enabled: Dict[str, Iterable[str]] | None) -> Dict[PairKey, Dict[str, Number]]:
    """Filter pair definitions using an ``enabled`` mapping."""
    if not enabled:
        return definitions
    enabled_upper = {exch.upper(): {sym.upper() for sym in symbols} for exch, symbols in enabled.items()}
    selected: Dict[PairKey, Dict[str, Number]] = {}
    for (exchange, symbol), params in definitions.items():
        allowed = enabled_upper.get(exchange)
        if allowed is None or symbol in allowed:
            selected[(exchange, symbol)] = params
    return selected
