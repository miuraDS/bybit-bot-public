"""Configuration utilities and parameter definitions for the Bybit bot."""
from __future__ import annotations

import math
import os
from decimal import Decimal
from typing import Dict, List, Optional, Tuple

from pydantic import BaseModel, Field, PrivateAttr, field_validator

from bybit_bot.models import LogPaths

# ---------------------------------------------------------------------------
# Parameter maps (exchanges, symbols, fees, tick sizes, etc.)
# ---------------------------------------------------------------------------
SIZE_TICK_MAP: Dict[Tuple[str, str], Decimal] = {
    ("BYBIT", "XRPUSDT"): Decimal("0.01"),
}

PRICE_TICK_MAP: Dict[Tuple[str, str], Decimal] = {
    ("BYBIT", "XRPUSDT"): Decimal("0.001"),
}

MONEY_TICK_MAP: Dict[Tuple[str, str], Decimal] = {
    ("BYBIT", "XRPUSDT"): Decimal("0.000001"),
}

FEE_MAP: Dict[Tuple[str, str], Decimal] = {
    ("BYBIT", "XRPUSDT"): Decimal("0.001"),
}

MIN_ORDER_QTY_MAP: Dict[Tuple[str, str], Decimal] = {
    ("BYBIT", "XRPUSDT"): Decimal("0.44"),
}

MIN_ORDER_AMT_MAP: Dict[Tuple[str, str], Decimal] = {
    ("BYBIT", "XRPUSDT"): Decimal("5"),
}

MONEY_MAP: Dict[str, Dict[str, Decimal]] = {
    "GMO": {
        "initial_buy_money": Decimal("500"),
        "initial_sell_money": Decimal("500"),
        "wallet_hold": Decimal("50000"),
        "hold_threshold": Decimal("5000"),
    },
    "BYBIT": {
        "initial_buy_money": Decimal("10"),
        "initial_sell_money": Decimal("10"),
        "wallet_hold": Decimal("500"),
        "hold_threshold": Decimal("50"),
    },
}

CURRENCY_SYMBOLS_MAP: Dict[str, List[str]] = {
    "BYBIT": ["USDT", "BTC", "ETH", "XRP"],
}

EXCHANGES_LIST: List[str] = [
    "BYBIT",
]

SYMBOL_SETTINGS: Dict[Tuple[str, str], Dict[str, str]] = {
    ("BYBIT", "XRPUSDT"): {"base_coin": "XRP", "quote_coin": "USDT"},
}

# ---------------------------------------------------------------------------
# Configuration models
# ---------------------------------------------------------------------------


class SystemConfig(BaseModel):
    """Runtime tunables applied globally."""

    api_interval: float = 0.5


class CommonConfig(BaseModel):
    """Aggregate common configuration shared across exchanges."""

    paths: LogPaths
    system: SystemConfig


class SymbolConfig(BaseModel):
    """Per symbol configuration values sourced from Bybit metadata."""

    symbol: str
    base_coin: str
    quote_coin: str
    min_order_qty: Optional[Decimal] = None
    min_order_amt: Optional[Decimal] = None

    size_tick: Optional[Decimal] = None
    price_tick: Optional[Decimal] = None
    money_tick: Optional[Decimal] = None
    fee: Optional[Decimal] = None

    base_lower_rate: Decimal = Decimal("0.999")
    lower_rate_fee_multiplier: Decimal = Decimal("6.0")
    lower_rate: Optional[Decimal] = None

    base_margin_rate: Decimal = Decimal("0.001")
    margin_rate_fee_multiplier: Decimal = Decimal("2.5")
    margin_rate: Optional[Decimal] = None
    upper_prices_gap: Decimal = Decimal("0.0011")
    lower_prices_gap: Decimal = Decimal("0.001")

    lower_rate_atr_buy: Decimal = Decimal("0.1")
    higher_rate_atr_sell: Decimal = Decimal("0.5")
    r_anual: Decimal = Decimal("100")
    asset_anual: Decimal = Decimal("50")
    interval_min: Decimal = Decimal("0.25")
    initial_buy_money: Optional[Decimal] = None
    initial_sell_money: Optional[Decimal] = None
    far_too_high_border: Decimal = Decimal("200")
    far_too_low_border: Decimal = Decimal("30")

    _parent_exchange: Optional["ExchangeConfig"] = PrivateAttr(default=None)

    @field_validator("symbol")
    def _validate_symbol(cls, value: str, info):  # type: ignore[override]
        base_coin = info.data.get("base_coin")
        quote_coin = info.data.get("quote_coin")
        if base_coin and quote_coin and value.upper() != f"{base_coin.upper()}{quote_coin.upper()}":
            raise ValueError(f"symbol={value} と base/quote の組み合わせが一致しません")
        return value

    def set_parent_exchange(self, parent: "ExchangeConfig") -> None:
        object.__setattr__(self, "_parent_exchange", parent)

    @property
    def exchange(self) -> str:
        if self._parent_exchange is None:
            raise ValueError("親ExchangeConfigが設定されていません")
        return self._parent_exchange.exchange

    @property
    def r_per_minute(self) -> Decimal:
        minutes_per_year = Decimal(365 * 24 * 60)
        return (Decimal(1) + self.r_anual / Decimal(100)) ** (Decimal(1) / minutes_per_year) - Decimal(1)

    @property
    def asset_per_minute(self) -> Decimal:
        minutes_per_year = Decimal(365 * 24 * 60)
        return (Decimal(1) + self.asset_anual / Decimal(100)) ** (Decimal(1) / minutes_per_year) - Decimal(1)

    @property
    def required_minutes_to_exceed_gap(self) -> Decimal:
        base = float(1 + self.r_per_minute)
        target = float(1 + self.upper_prices_gap)
        if base <= 1:
            return Decimal("Infinity")
        minutes = math.log(target) / math.log(base)
        return Decimal(str(math.ceil(minutes)))

    def model_post_init(self, __context: Optional[Dict] = None) -> None:
        if not __context or "exchange" not in __context:
            return

        exchange = __context["exchange"].upper()
        symbol = self.symbol.upper()

        for attribute, mapping in (
            ("size_tick", SIZE_TICK_MAP),
            ("price_tick", PRICE_TICK_MAP),
            ("money_tick", MONEY_TICK_MAP),
            ("fee", FEE_MAP),
            ("min_order_qty", MIN_ORDER_QTY_MAP),
            ("min_order_amt", MIN_ORDER_AMT_MAP),
        ):
            value = mapping.get((exchange, symbol))
            if value is None:
                raise ValueError(f"{attribute} が定義されていません: ({exchange}, {symbol})")
            object.__setattr__(self, attribute, value)

        money_config = MONEY_MAP.get(exchange)
        if not money_config:
            raise ValueError(f"MONEY_MAP に {exchange} の設定がありません")

        for key in ("initial_buy_money", "initial_sell_money", "wallet_hold", "hold_threshold"):
            val = money_config.get(key)
            if val is None:
                raise ValueError(f"{key} が {exchange} の MONEY_MAP に定義されていません")
            object.__setattr__(self, key, val)

        if self.fee is None:
            raise ValueError("feeが設定されていません")

        lower_rate_value = min(
            self.base_lower_rate,
            self.base_lower_rate - self.lower_rate_fee_multiplier * self.fee,
        )
        object.__setattr__(self, "lower_rate", lower_rate_value)

        margin_rate_value = max(
            self.base_margin_rate,
            self.base_margin_rate + self.margin_rate_fee_multiplier * self.fee,
        )
        object.__setattr__(self, "margin_rate", margin_rate_value)

    @property
    def interval_sec(self) -> int:
        return int(self.interval_min * 60)


class ExchangeConfig(BaseModel):
    """Exchange level settings including credentials."""

    exchange: str
    pairs: Dict[str, SymbolConfig]
    symbol_list: List[str] = Field(default_factory=list)
    apiKey: str = ""
    secretKey: str = ""

    def model_post_init(self, __context: Optional[Dict] = None) -> None:
        if not __context or "exchange" not in __context:
            return

        exchange = __context["exchange"].upper()
        object.__setattr__(self, "apiKey", os.getenv(f"{exchange}_API_KEY", ""))
        object.__setattr__(self, "secretKey", os.getenv(f"{exchange}_SECRET_KEY", ""))

        symbols = CURRENCY_SYMBOLS_MAP.get(exchange)
        if symbols is None:
            raise ValueError(f"{exchange} の通貨リストが CURRENCY_SYMBOLS_MAP にありません")
        object.__setattr__(self, "symbol_list", symbols)

        for cfg in self.pairs.values():
            cfg.model_post_init({"exchange": exchange})
            cfg.set_parent_exchange(self)

    def __getattr__(self, name: str):
        key = name.upper()
        if key in self.pairs:
            return self.pairs[key]
        raise AttributeError(f"Symbol '{name}' is not configured for {self.exchange}")


class Configs(BaseModel):
    """Top level configuration container."""

    exchanges: Dict[str, ExchangeConfig]
    common: CommonConfig

    def model_post_init(self, __context: Optional[Dict] = None) -> None:  # noqa: D401
        for cfg in self.exchanges.values():
            cfg.model_post_init({"exchange": cfg.exchange})

    def __getattr__(self, name: str):
        key = name.upper()
        if key in self.exchanges:
            return self.exchanges[key]
        raise AttributeError(f"No exchange '{name}'")

    def __dir__(self):  # pragma: no cover - developer convenience
        return super().__dir__() + [key.lower() for key in self.exchanges]


def build_configs(exchanges: Optional[List[str]] = None) -> Configs:
    """Construct :class: with default mappings."""

    target_exchanges = exchanges or EXCHANGES_LIST
    exchange_configs = {
        exch: ExchangeConfig(
            exchange=exch,
            pairs={
                symbol: SymbolConfig(symbol=symbol, **params)
                for (exchange_name, symbol), params in SYMBOL_SETTINGS.items()
                if exchange_name == exch
            },
        )
        for exch in target_exchanges
    }

    common_config = CommonConfig(paths=LogPaths(), system=SystemConfig())
    configs = Configs(exchanges=exchange_configs, common=common_config)
    configs.model_post_init()
    return configs


__all__ = [
    "build_configs",
    "Configs",
    "ExchangeConfig",
    "SymbolConfig",
    "SystemConfig",
    "CommonConfig",
    "SIZE_TICK_MAP",
    "PRICE_TICK_MAP",
    "MONEY_TICK_MAP",
    "FEE_MAP",
    "MIN_ORDER_QTY_MAP",
    "MIN_ORDER_AMT_MAP",
    "MONEY_MAP",
    "CURRENCY_SYMBOLS_MAP",
]
