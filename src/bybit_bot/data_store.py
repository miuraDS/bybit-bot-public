"""Data loading and persistence helpers for the Bybit bot."""
from __future__ import annotations

import json
import logging
from decimal import Decimal

import pandas as pd
from pydantic import BaseModel, ValidationError

from bybit_bot.config import Configs
from bybit_bot.models import LogBase, OrderLog

logger = logging.getLogger(__name__)


class DataFrames(BaseModel):
    """Container holding runtime DataFrame snapshots."""

    order_log: pd.DataFrame
    asset_log: pd.DataFrame

    model_config = {"arbitrary_types_allowed": True}


def load_dataframes(configs: Configs) -> DataFrames:
    """Load persisted order and asset logs, returning empty frames when missing."""

    order_path = configs.common.paths.order_log_path
    asset_path = configs.common.paths.asset_log_path

    if order_path.exists():
        order_log_df = pd.read_parquet(order_path)
        if order_log_df.empty:
            order_log_df = _empty_order_log_frame()
    else:
        order_log_df = _empty_order_log_frame()

    if asset_path.exists():
        asset_log_df = pd.read_parquet(asset_path)
    else:
        asset_log_df = pd.DataFrame(columns=["timestamp", "money", "assets", "total_assets"])

    return DataFrames(order_log=order_log_df, asset_log=asset_log_df)


def normalize_order_log_df(df: pd.DataFrame) -> pd.DataFrame:
    """Return DataFrame validated against :class:`OrderLog` schema."""

    cleaned_records = []

    for index, row in df.iterrows():
        try:
            order_log = OrderLog(
                symbol=str(row["symbol"]),
                exchange=str(row["exchange"]),
                order_no=int(row["order_no"]),
                transaction_num=int(row["transaction_num"]),
                update_num=int(row["update_num"]),
                order_id=str(row["order_id"]),
                updated_timestamp=pd.to_datetime(row["updated_timestamp"]),
                register_timestamp=pd.to_datetime(row["register_timestamp"]),
                side=str(row["side"]),
                principal=Decimal(str(row["principal"])),
                transaction_money=Decimal(str(row["transaction_money"])),
                total_amount=Decimal(str(row["total_amount"])),
                initial_price=Decimal(str(row["initial_price"])),
                price=Decimal(str(row["price"])),
                size=Decimal(str(row["size"])),
                executed_size=Decimal(str(row["executed_size"])),
                status=str(row["status"]),
            )
            cleaned_records.append(order_log.model_dump())
        except (ValidationError, KeyError, ValueError) as exc:
            logger.warning("skip row index=%s due to %s", index, exc)

    if cleaned_records:
        return pd.DataFrame(cleaned_records)
    return pd.DataFrame(
        columns=[
            "symbol",
            "exchange",
            "order_no",
            "transaction_num",
            "update_num",
            "order_id",
            "updated_timestamp",
            "register_timestamp",
            "side",
            "principal",
            "transaction_money",
            "total_amount",
            "initial_price",
            "price",
            "size",
            "executed_size",
            "status",
        ]
    )


def register_log(df: pd.DataFrame, log: LogBase) -> pd.DataFrame:
    """Append a Pydantic log entry to the given DataFrame."""

    new_row = pd.DataFrame([log.model_dump()])
    logger.info("register order: %s", new_row.to_dict(orient="records")[0])
    return pd.concat([df, new_row], ignore_index=True)


def convert_obj(value):
    """Serialize objects containing Decimal or dict values for parquet writes."""

    if isinstance(value, dict):
        return json.dumps(value, default=str)
    if isinstance(value, Decimal):
        return str(value)
    return str(value)


def _empty_order_log_frame() -> pd.DataFrame:
    return pd.DataFrame(
        columns=[
            "order_no",
            "transaction_num",
            "update_num",
            "order_id",
            "updated_timestamp",
            "register_timestamp",
            "side",
            "principal",
            "transaction_money",
            "total_amount",
            "initial_price",
            "price",
            "size",
            "executed_size",
            "status",
        ]
    )


__all__ = [
    "DataFrames",
    "load_dataframes",
    "normalize_order_log_df",
    "register_log",
    "convert_obj",
]
