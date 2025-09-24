from abc import ABC, abstractmethod
from bybit_bot.data_store import DataFrames
from bybit_bot.config import Configs
from bybit_bot.clients.bybit_client import BybitClient

class Strategy(ABC):
    @abstractmethod
    def run(self, configs: Configs, dfs: DataFrames, client: BybitClient) -> DataFrames:
        pass
