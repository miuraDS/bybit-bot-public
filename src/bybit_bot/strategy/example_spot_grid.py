"""
This module provides dummy implementations for spot grid strategy calculations.
These functions are placeholders for the actual trading algorithm, which is kept private.
"""

from decimal import Decimal, ROUND_DOWN, ROUND_CEILING, ROUND_FLOOR
from sortedcontainers import SortedSet
from typing import Tuple, Dict, Any

import logging

logger = logging.getLogger(__name__)


def calc_min_price_without_rounding_loss(
    money: Decimal,
    price: Decimal,
    buy_prices: SortedSet,
    symbol_config: Any, # Using Any to avoid circular dependency with config.py for this dummy
) -> Tuple[Decimal, Decimal, Decimal]:
    """
    Dummy implementation for calculating minimum buy price without rounding loss.
    Returns placeholder values.
    """
    logger.info("Using dummy calc_min_price_without_rounding_loss. No actual calculation performed.")
    # Return some sensible defaults or raise an error if actual calculation is critical
    dummy_price = price * Decimal("0.99")
    dummy_size = (money / dummy_price).quantize(symbol_config.size_tick, rounding=ROUND_FLOOR)
    dummy_transaction_money = dummy_price * dummy_size
    return dummy_price, dummy_size, dummy_transaction_money


def calc_minimum_sell_price(
    size: Decimal,
    money: Decimal,
    y_rate: Decimal,
    sell_prices: SortedSet,
    symbol_config: Any, # Using Any to avoid circular dependency with config.py for this dummy
) -> Dict[str, Decimal]:
    """
    Dummy implementation for calculating minimum sell price.
    Returns placeholder values.
    """
    logger.info("Using dummy calc_minimum_sell_price. No actual calculation performed.")
    # Return some sensible defaults
    dummy_min_sell_price = money / size * (Decimal("1") + y_rate)
    dummy_min_sell_price = dummy_min_sell_price.quantize(symbol_config.price_tick, rounding=ROUND_CEILING)
    dummy_earned_money = dummy_min_sell_price * size
    return {"min_sell_price": dummy_min_sell_price, "size": size, "earned_money": dummy_earned_money}


def check_valid_prices(dfs: Any, configs: Any, coin_value_dict: Dict[str, Decimal]) -> Any:
    """
    Dummy implementation for checking if order prices are within valid range.
    Always returns the input dfs without modification.
    """
    logger.info("Using dummy check_valid_prices. Prices are assumed valid.")
    return dfs
