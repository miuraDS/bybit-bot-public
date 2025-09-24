"""HTTP client implementations for Bybit."""
from __future__ import annotations

import time
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Dict, Iterable, List, Optional, Tuple, Union

import requests
import pandas as pd
from pybit.unified_trading import HTTP
from zoneinfo import ZoneInfo

if TYPE_CHECKING:  # pragma: no cover - type hints only
    from logging import Logger
    from bybit_bot.config import Configs, ExchangeConfig, SymbolConfig


class BybitClient:
    """Thin wrapper around :class:`pybit.unified_trading.HTTP` with helper utilities."""

    def __init__(
        self,
        session: HTTP,
        *,
        configs: "Configs",
        exchange_config: "ExchangeConfig",
        logger: "Logger",
    ) -> None:
        self._session = session
        self._configs = configs
        self._exchange = exchange_config
        self._logger = logger

    @property
    def api_interval(self) -> float:
        return self._configs.common.system.api_interval

    def _sleep_for_rate_limit(self) -> None:
        time.sleep(self.api_interval)

    def get_prices(self, symbols: Iterable[str]) -> Dict[str, Decimal]:
        """Fetch latest prices for the provided base symbols against USDT."""
        prices: Dict[str, Decimal] = {}
        for symbol in symbols:
            if symbol.upper() == "USDT":
                prices[symbol] = Decimal(1)
                continue
            self._sleep_for_rate_limit()
            try:
                response = self._session.get_public_trade_history(
                    category="spot",
                    symbol=f"{symbol}USDT",
                    limit=1,
                )
                price = response["result"]["list"][0]["price"]
                prices[symbol] = Decimal(str(price))
                self._logger.info("bybit_current_%s_price:%sUSDT", symbol, price)
            except requests.exceptions.RequestException as exc:
                self._logger.error("get_price_failed_%s: %s", symbol, exc)
                raise
        return prices

    def get_last_trade_and_atr(self, symbol_config: "SymbolConfig") -> Tuple[Decimal, float]:
        """Return latest trade price and ATR for the given symbol."""

        retries = 1
        data = None
        last_price = None

        for attempt in range(retries + 1):
            try:
                self._sleep_for_rate_limit()
                now_jst = datetime.now(ZoneInfo("Asia/Tokyo"))
                end = int(now_jst.timestamp())
                start = end - 60 * 60 * 24

                endpoint = "https://api.bybit.com/v5/market/kline"
                params = {
                    "category": "spot",
                    "symbol": symbol_config.symbol,
                    "interval": "1",
                    "start": start * 1000,
                    "end": end * 1000,
                    "limit": 1000,
                }

                response = requests.get(endpoint, params=params, timeout=10)
                data = response.json()

                if "result" not in data or "list" not in data["result"]:
                    self._logger.error("get_klines_invalid_response: %s", response)
                    raise ValueError("Bybit APIからのKlineデータ取得に失敗しました")

                last_public_trade = self._session.get_public_trade_history(
                    category="spot",
                    symbol=symbol_config.symbol,
                    limit=1,
                )

                if last_public_trade.get("retCode") != 0:
                    raise RuntimeError(
                        f"get_public_trade_history failed: {last_public_trade}"
                    )

                last_price = last_public_trade["result"]["list"][0]["price"]
                break
            except Exception as exc:  # pragma: no cover - network flakes
                self._logger.error("get_klines_failed_%s: %s", symbol_config.symbol, exc)
                if attempt < retries:
                    self._sleep_for_rate_limit()
                    continue
                raise

        if data is None or last_price is None:  # safety net
            raise RuntimeError("Failed to retrieve kline data")

        df = pd.DataFrame(
            data["result"]["list"],
            columns=["openTime", "open", "high", "low", "close", "volume", "_turnover"],
        )
        df["openTime"] = pd.to_datetime(df["openTime"].apply(int), unit="ms", utc=True).dt.tz_convert(
            "Asia/Tokyo"
        )
        df["high"] = df["high"].astype(float)
        df["low"] = df["low"].astype(float)
        df["close"] = df["close"].astype(float)
        df["prev_close"] = df["close"].shift(1)

        df["tr"] = df.apply(
            lambda row: max(
                row["high"] - row["low"],
                abs(row["high"] - row["prev_close"]),
                abs(row["low"] - row["prev_close"]),
            ),
            axis=1,
        )
        df["atr_14"] = df["tr"].rolling(window=14).mean()
        atr = float(df["atr_14"].iloc[-1])

        return Decimal(last_price), atr

    def place_order(
        self,
        symbol_config: "SymbolConfig",
        *,
        price: Union[str, Decimal],
        size: Union[str, Decimal],
        side: str = "BUY",
        time_in_force: str = "PostOnly",
    ) -> Dict[str, Any]:
        """Submit a limit order and return the exchange payload."""

        max_retries = 1
        response: Optional[Dict[str, Any]] = None
        for attempt in range(max_retries + 1):
            try:
                self._sleep_for_rate_limit()
                response = self._session.place_order(
                    category="spot",
                    symbol=symbol_config.symbol,
                    side=side,
                    orderType="Limit",
                    qty=str(size),
                    price=str(price),
                    timeInForce=time_in_force,
                    isLeverage=0,
                    orderFilter="Order",
                )
                if response.get("retCode") != 0:
                    raise RuntimeError(f"place_order failed: {response}")
                result = response.get("result", {})
                self._logger.info(
                    "place_order_%s success orderId=%s size=%s price=%s",
                    side,
                    result.get("orderId"),
                    size,
                    price,
                )
                return result
            except Exception as exc:  # pragma: no cover - network errors
                self._logger.warning(
                    "place_order attempt %s failed for %s: %s",
                    attempt + 1,
                    symbol_config.symbol,
                    exc,
                )
                if attempt < max_retries:
                    continue
                raise

        raise RuntimeError("place_order returned no response")

    def amend_order(
        self,
        symbol_config: "SymbolConfig",
        *,
        order_id: str,
        price: Union[str, Decimal],
        size: Optional[Union[str, Decimal]] = None,
    ) -> Dict[str, Any]:
        """Amend an existing order price and optionally quantity."""

        max_retries = 1
        response: Optional[Dict[str, Any]] = None
        for attempt in range(max_retries + 1):
            try:
                self._sleep_for_rate_limit()
                payload: Dict[str, Any] = {
                    "category": "spot",
                    "symbol": symbol_config.symbol,
                    "orderId": order_id,
                    "price": str(price),
                }
                if size is not None:
                    payload["qty"] = str(size)
                response = self._session.amend_order(**payload)
                if response.get("retCode") != 0:
                    raise RuntimeError(f"amend_order failed: {response}")
                return response.get("result", {})
            except Exception as exc:
                self._logger.warning(
                    "amend_order attempt %s failed for %s: %s",
                    attempt + 1,
                    order_id,
                    exc,
                )
                if attempt < max_retries:
                    continue
                self._logger.error("amend_order exhausted retries: %s", response)
                raise

        raise RuntimeError("amend_order returned no response")

    def cancel_order(
        self,
        symbol_config: "SymbolConfig",
        *,
        order_id: str,
    ) -> Dict[str, Any]:
        """Cancel an existing order and return the API payload."""

        max_retries = 1
        response: Optional[Dict[str, Any]] = None
        for attempt in range(max_retries + 1):
            try:
                self._sleep_for_rate_limit()
                response = self._session.cancel_order(
                    category="spot",
                    symbol=symbol_config.symbol,
                    orderId=order_id,
                )
                if response.get("retCode") != 0:
                    raise RuntimeError(f"cancel_order failed: {response}")
                self._logger.info("cancel_order success orderId=%s", order_id)
                return response.get("result", {})
            except Exception as exc:
                self._logger.warning(
                    "cancel_order attempt %s failed for %s: %s",
                    attempt + 1,
                    order_id,
                    exc,
                )
                if attempt < max_retries:
                    continue
                raise

        raise RuntimeError("cancel_order returned no response")

    def get_order(self, order_id: str) -> Dict[str, Any]:
        """Return the latest state for the requested order id."""

        max_retries = 1
        for attempt in range(max_retries + 1):
            try:
                self._sleep_for_rate_limit()
                response = self._session.get_open_orders(
                    category="spot",
                    orderId=str(order_id),
                )
                if response.get("retCode") != 0:
                    raise RuntimeError(f"get_open_orders failed: {response}")
                orders = response.get("result", {}).get("list") or []
                if not orders:
                    raise RuntimeError("order not found in open orders")
                return orders[0]
            except Exception as exc:
                self._logger.error(
                    "get_order attempt %s failed for %s: %s",
                    attempt + 1,
                    order_id,
                    exc,
                )
                if attempt < max_retries:
                    continue
                raise

        raise RuntimeError("get_order returned no data")

    def get_active_orders(self, symbol_config: "SymbolConfig") -> List[Dict[str, Any]]:
        """Return open orders for the given symbol."""

        max_retries = 1
        response: Optional[Dict[str, Any]] = None
        for attempt in range(max_retries + 1):
            try:
                self._sleep_for_rate_limit()
                response = self._session.get_open_orders(
                    category="spot",
                    symbol=symbol_config.symbol,
                    openOnly=0,
                    limit=50,
                )
                if response.get("retCode") != 0:
                    raise RuntimeError(f"get_active_orders failed: {response}")
                orders = response.get("result", {}).get("list") or []
                return list(orders)
            except Exception as exc:
                self._logger.error(
                    "get_active_orders attempt %s failed for %s: %s",
                    attempt + 1,
                    symbol_config.symbol,
                    exc,
                )
                if attempt < max_retries:
                    continue
                raise

        return []

    def get_wallet_and_transfer_balances(self) -> Tuple[Dict[str, Decimal], Dict[str, Decimal]]:
        """Return wallet and transfer balances aggregated across accounts."""
        coins = self._exchange.symbol_list
        coins_str = ",".join(coins)
        wallet_balances: Dict[str, Decimal] = defaultdict(Decimal)
        transfer_balances: Dict[str, Decimal] = defaultdict(Decimal)

        for account_type in ("UNIFIED", "FUND"):
            self._sleep_for_rate_limit()
            response = self._session.get_coins_balance(
                accountType=account_type,
                coin=coins_str,
            )
            if response.get("retCode") != 0:
                self._logger.error("get_coins_balance failed: %s", response)
                raise RuntimeError("Failed to fetch wallet balances")

            for item in response.get("result", {}).get("balance", []):
                coin = item.get("coin")
                if not coin:
                    continue
                transfer_balances[coin] += Decimal(item.get("transferBalance") or "0")
                wallet_balances[coin] += Decimal(item.get("walletBalance") or "0")

        return wallet_balances, transfer_balances

    def get_staking_balances(self) -> Dict[str, Decimal]:
        """Return staking amounts per coin."""
        staking: Dict[str, Decimal] = defaultdict(Decimal)
        for coin in self._exchange.symbol_list:
            self._sleep_for_rate_limit()
            response = self._session.get_staked_position(
                category="FlexibleSaving",
                coin=coin,
            )
            if response.get("retCode") != 0:
                self._logger.error("get_staked_position failed for %s: %s", coin, response)
                staking[coin] = Decimal("0")
                continue

            items = response.get("result", {}).get("list", [])
            if not items:
                staking[coin] = Decimal("0")
                continue

            amount = items[0].get("amount")
            staking[coin] = Decimal(amount or "0")
        return staking

    # Additional HTTP helpers (orders, amendments, etc.) will be migrated here subsequently.

