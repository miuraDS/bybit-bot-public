import logging
from bybit_bot.strategy.base import Strategy
from bybit_bot.data_store import DataFrames
from bybit_bot.config import Configs
from bybit_bot.clients.bybit_client import BybitClient

logger = logging.getLogger(__name__)

class ExampleStrategy(Strategy):
    def run(self, configs: Configs, dfs: DataFrames, client: BybitClient) -> DataFrames:
        logger.info("Running example strategy...")
        # Here you would implement your trading logic.
        # For example, fetching market data and placing orders.

        # Get prices
        try:
            coin_value_dict = client.get_prices(configs.bybit.symbol_list)
            logger.info(f"Current prices: {coin_value_dict}")
        except Exception as e:
            logger.error(f"Failed to get prices: {e}")
            return dfs

        # This is just a placeholder.
        # You should implement your own logic here.
        logger.info("Example strategy finished.")
        return dfs
