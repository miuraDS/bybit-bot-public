"""
This is an example strategy for demonstration purposes.
It does not contain any actual trading logic and is intended to be replaced
with a real strategy for live trading.
"""

import logging
from typing import Dict, Any

from bybit_bot.models import Order, Position, Balance

logger = logging.getLogger(__name__)

class ExampleStrategy:
    def __init__(self, config: Dict[str, Any]):
        self.config = config
        logger.info("ExampleStrategy initialized. This strategy performs no actual trades.")

    async def execute(
        self,
        market_data: Dict[str, Any],
        positions: Dict[str, Position],
        balances: Dict[str, Balance],
        open_orders: Dict[str, Order]
    ) -> None:
        """
        This method would normally contain the trading logic.
        For this example strategy, it simply logs a message.
        """
        logger.info("ExampleStrategy execute method called. No trading actions taken.")
        # In a real strategy, you would analyze market_data, positions, balances,
        # and open_orders to decide on trades.
        # Example:
        # if market_data and 'BTCUSDT' in market_data:
        #     current_price = market_data['BTCUSDT']['last_price']
        #     logger.info(f"Current BTCUSDT price: {current_price}")
        pass

    async def close_all_positions(self) -> None:
        """
        This method would normally contain logic to close all open positions.
        For this example strategy, it simply logs a message.
        """
        logger.info("ExampleStrategy close_all_positions method called. No positions closed.")
        pass
