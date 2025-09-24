"""Shared data models for the Bybit bot."""
from __future__ import annotations

import socket
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Dict, Literal, Optional

from pydantic import BaseModel, Field, PrivateAttr


class LogPaths(BaseModel):
    """Resolve and manage filesystem locations used by the bot."""

    _database_folder: Path = PrivateAttr()
    _log_folder: Path = PrivateAttr()
    hostname: str = socket.gethostname()

    def model_post_init(self, __context: Optional[Dict] = None) -> None:
        self._database_folder = Path("database").resolve()
        self._log_folder = Path("log").resolve()
        self._database_folder.mkdir(parents=True, exist_ok=True)
        self._log_folder.mkdir(parents=True, exist_ok=True)
        self.backup_folder_path.mkdir(parents=True, exist_ok=True)

    @property
    def order_log_path(self) -> Path:
        return self._database_folder / "order_log_bybit.parquet"

    @property
    def asset_log_path(self) -> Path:
        return self._database_folder / "asset_log_bybit.parquet"

    @property
    def lock_file_path(self) -> Path:
        return self._log_folder / "lock_bybit.txt"

    @property
    def log_file_path(self) -> Path:
        return self._log_folder / "log_bybit.txt"

    @property
    def backup_folder_path(self) -> Path:
        return self._database_folder / "backups_bybit"

    @property
    def latest_backup_path(self) -> Optional[Path]:
        backups = sorted(
            self.backup_folder_path.glob("order_log_bybit*.parquet"),
            key=lambda files: files.stat().st_mtime,
            reverse=True,
        )
        return backups[0] if backups else None


class LogBase(BaseModel):
    """Base type for log records."""


class OrderLog(BaseModel):
    """Persisted order information."""

    symbol: str
    exchange: str = "GMO"
    order_no: int
    transaction_num: int
    update_num: int
    order_id: str
    updated_timestamp: datetime
    register_timestamp: datetime
    side: Literal["BUY", "SELL"]
    principal: Decimal = Field(..., ge=0)
    transaction_money: Decimal = Field(..., ge=0)
    total_amount: Decimal
    initial_price: Decimal = Field(..., ge=0)
    price: Decimal = Field(..., ge=0)
    size: Decimal = Field(..., ge=0)
    executed_size: Decimal = Field(..., ge=0)
    status: Literal[
        "New",
        "PartiallyFilled",
        "WAITING",
        "Rejected",
        "POOL",
        "Filled",
        "Cancelled",
        "UPDATED",
        "FAR_TOO_HIGH_PRICE",
        "FAR_TOO_LOW_PRICE",
    ]


class AssetLog(BaseModel):
    """Snapshot of account balances."""

    timestamp: datetime
    money: float = Field(..., ge=0)
    assets: Dict[str, float]
    total_assets: float = Field(..., ge=0)


class OrderResponse(BaseModel):
    """Normalized view of Bybit order responses."""

    orderId: str
    symbol: str
    price: Decimal
    qty: Decimal
    side: Literal["BUY", "SELL"]
    orderStatus: Literal["New", "Rejected", "Filled", "Cancelled", "PartiallyFilled"]
    leavesQty: Decimal
    cumExecQty: Decimal
    createdTime: datetime
    updatedTime: datetime
