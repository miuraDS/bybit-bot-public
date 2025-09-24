import os
import sys
import datetime
from datetime import datetime, timezone, timedelta, date
from sortedcontainers import SortedSet

from zoneinfo import ZoneInfo
from typing import Literal, List, Dict, Any
from collections import defaultdict

import requests
import json

import time
import socket
import logging
from decimal import Decimal, ROUND_DOWN, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, getcontext, InvalidOperation
from pydantic import ValidationError
getcontext().prec = 20
from typing import Optional


import numpy as np
import pandas as pd
from pathlib import Path
from typing import Union, Dict, List, Optional, Tuple, Set
from pybit.unified_trading import HTTP
from bybit_bot.clients.bybit_client import BybitClient
from bybit_bot.models import AssetLog, OrderLog, OrderResponse

from bybit_bot.config import Configs, ExchangeConfig, SymbolConfig, build_configs
from bybit_bot.data_store import DataFrames, convert_obj, load_dataframes, normalize_order_log_df, register_log
from bybit_bot.strategy.example_spot_grid import (
    calc_min_price_without_rounding_loss,
    calc_minimum_sell_price,
    check_valid_prices,
)


# Instantiate configuration for the bot runtime
configs = build_configs()


lock_file =configs.common.paths.lock_file_path

lock_timeout = timedelta(seconds=600)  # 600秒以上更新されてなければ無効とみなす

def is_lock_valid(lock_file):
    if not lock_file.exists():
        return False
    try:
        timestamp = float(lock_file.read_text().strip())
        lock_time = datetime.fromtimestamp(timestamp)
        return datetime.now() - lock_time < lock_timeout
    except:
        return False

def acquire_lock(lock_file):
    lock_file.write_text(str(time.time()))

def release_lock(lock_file):
    if lock_file.exists():
        lock_file.unlink()

logger = logging.getLogger("my_logger")
logger.setLevel(logging.INFO)

# ログファイルパス（安全性チェック付き）
log_path = Path(configs.common.paths.log_file_path)
log_path.parent.mkdir(parents=True, exist_ok=True)

# ハンドラーが重複しないようにする
if not logger.handlers:
    # コンソール出力（stdoutに明示）
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger.addHandler(console_handler)

    # ファイル出力（存在確認付き）
    file_handler = logging.FileHandler(log_path, encoding='utf-8')
    file_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger.addHandler(file_handler)

def get_usd_to_jpy():
    # USDからJPYへの為替レートを取得
    response = requests.get("https://api.frankfurter.app/latest?from=USD&to=JPY", timeout=10)
    data = response.json()
    usd_to_jpy = data["rates"]["JPY"]
    return Decimal(str(usd_to_jpy))

get_usd_to_jpy()

def safe_Decimal(value):
    try:
        if value in (None, ''):
            return Decimal('0')
        return Decimal(str(value))
    except (ValueError, TypeError, InvalidOperation):
        return Decimal('0')

def get_asset(
        client: BybitClient,
        coin_value_dict: Dict[str, Decimal],
        dfs: DataFrames,
    ) -> Tuple[DataFrames, Dict[str, Dict[str, Decimal]]]:

    walletBalance_total_dict, transferBalance_total_dict = client.get_wallet_and_transfer_balances()
    stake_dict = client.get_staking_balances()

    balance_data = {
        "walletBalance": walletBalance_total_dict,
        "transferBalance": transferBalance_total_dict,
        "stake": stake_dict
    }

    # 合計格納用の辞書
    Total_Balance_dict = defaultdict(Decimal)

    total_assets = 0
    # 処理
    for category in balance_data.values():
        for coin, amount in category.items():
            Total_Balance_dict[coin] += amount


    balance_data["Total"] = Total_Balance_dict

    # 積の総和を計算
    total_value = sum(
        Total_Balance_dict[coin] * Decimal(coin_value_dict[coin])
        for coin in Total_Balance_dict
    )

    # Decimal → float に変換した dict を作る
    assets_as_float = {k: float(v) for k, v in Total_Balance_dict.items()}

    asset_log = AssetLog(
        timestamp=pd.Timestamp.now(tz="Asia/Tokyo"),
        money=assets_as_float['USDT'],
        assets=dict(Total_Balance_dict),
        total_assets=float(total_value)
        )

    dfs.asset_log = register_log(df=dfs.asset_log, log=asset_log)

    return dfs, balance_data

def initial_buy_order(
        symbol_config: SymbolConfig,
        configs: Configs,
        dfs: DataFrames,
        *,
        client: BybitClient,
        ):
    now = pd.Timestamp.now(tz="Asia/Tokyo")  # ← ここで定義
    # ETFの分足とATRを取得
    last_close, atr = client.get_last_trade_and_atr(symbol_config)
    buy_money = symbol_config.initial_buy_money # 購入金額
    buy_price = last_close - Decimal(str(atr))*symbol_config.lower_rate_atr_buy # 買い価格の下限

    logger.info(f"last_close:{last_close}, atr:{atr}, buy_money:{buy_money}")
    Filled_buy = dfs.order_log[
    (dfs.order_log["status"] == "Filled") &
    (dfs.order_log["side"] == "BUY") &
    (dfs.order_log["symbol"] == symbol_config.symbol)
    ].sort_values("updated_timestamp", ascending=False)

    if not Filled_buy.empty:
        latest_buy_price = Filled_buy.iloc[0]["price"]*(Decimal(1)-symbol_config.margin_rate)
    else:
        latest_buy_price = buy_price

    Filled_sell = dfs.order_log[
        (dfs.order_log["status"] == "Filled") &
        (dfs.order_log["side"] == "SELL") &
        (dfs.order_log["symbol"] == symbol_config.symbol)
    ].sort_values("updated_timestamp", ascending=False)

    if not Filled_sell.empty:
        latest_sell_price = Filled_sell.iloc[0]["price"]*(Decimal(1)-symbol_config.margin_rate)
    else:
        latest_sell_price = buy_price


    buy_price = min(buy_price,
                    latest_sell_price,
                    latest_buy_price
    )

    # 買い注文
    buy_price, buy_size, transaction_money = calc_min_price_without_rounding_loss(money=buy_money,
                                                                                price=buy_price,
                                                                                buy_prices=SortedSet(),
                                                                                symbol_config=symbol_config
                                                                                )

    try:
        buy_res = client.place_order(
            symbol_config,
            price=buy_price,
            size=buy_size,
            side="BUY",
        )
        logger.info(f"エントリー買い注文->orderId:{buy_res['orderId']}, size:{buy_size}{symbol_config.symbol}, price:{buy_price}円"
)

        order_log_data = {
            "symbol": symbol_config.symbol,
            "exchange": symbol_config.exchange,
            "order_no": int(np.max(dfs.order_log["order_no"]) + 1) if not dfs.order_log.empty else 1,
            "transaction_num": 0,
            "update_num": 0,
            "order_id": buy_res["orderId"],
            "updated_timestamp": now,
            "register_timestamp": now,
            "side": "BUY",
            "principal": Decimal(str(buy_money)),
            "transaction_money": Decimal(str(transaction_money)),
            "total_amount": symbol_config.initial_buy_money,
            "initial_price": Decimal(str(buy_price)),
            "price": Decimal(str(buy_price)),
            "size": Decimal(str(buy_size)),
            "executed_size": Decimal("0"),
            "status": "WAITING"
        }
        order_log = OrderLog(**order_log_data)

        dfs.order_log = register_log(df=dfs.order_log, log=order_log)

        return dfs

    except Exception as e:
        logger.error(f"initial_buy_order_86_新規注文IDの取得に失敗しました: {e}")
        return dfs

def initial_sell_order(
        symbol_config: SymbolConfig,
        dfs: DataFrames,
        amount: Decimal,
        coin_value_dict: Dict[str, Decimal],
        *,
        client: BybitClient,
) -> DataFrames:
    now = pd.Timestamp.now(tz="Asia/Tokyo")
    last_close, atr = client.get_last_trade_and_atr(symbol_config)
    sell_price = last_close + Decimal(str(atr))*symbol_config.higher_rate_atr_sell

    Filled_buy = dfs.order_log[
        (dfs.order_log["status"] == "Filled") &
        (dfs.order_log["side"] == "BUY") &
        (dfs.order_log["symbol"] == symbol_config.symbol)
        ].sort_values("updated_timestamp", ascending=False)

    if not Filled_buy.empty:
        latest_buy_price = Filled_buy.iloc[0]["price"]*(Decimal(1)+symbol_config.margin_rate)
    else:
        latest_buy_price = sell_price

    Filled_sell = dfs.order_log[
        (dfs.order_log["status"] == "Filled") &
        (dfs.order_log["side"] == "SELL") &
        (dfs.order_log["symbol"] == symbol_config.symbol)
        ].sort_values("updated_timestamp", ascending=False)

    if not Filled_sell.empty:
        latest_sell_price = Filled_sell.iloc[0]["price"]*(Decimal(1)+symbol_config.margin_rate)
    else:
        latest_sell_price = sell_price

    sell_price = max(
        sell_price,
        latest_sell_price,
        latest_buy_price,
        )

    initial_sell_money = (symbol_config.initial_sell_money / coin_value_dict[symbol_config.quote_coin]).quantize(symbol_config.money_tick, rounding=ROUND_FLOOR)
    size = (initial_sell_money / sell_price).quantize(symbol_config.size_tick, rounding=ROUND_FLOOR)

    sell_order = calc_minimum_sell_price(size=size,
                                        money=initial_sell_money,
                                        y_rate=symbol_config.margin_rate,
                                        sell_prices=SortedSet(),
                                        symbol_config=symbol_config,
                                        )

    new_sell_price = sell_order["min_sell_price"]
    new_sell_size = sell_order["size"]
    transaction_money = sell_order["earned_money"]

    if new_sell_size > amount:
        logger.error(f"initial_sell_order_34_{symbol_config.symbol}数量が不足しています。必要な数量: {new_sell_size}, 現在の数量: {amount}")
        raise Exception("おそらく今は高値なので、少々待ちましょう")

    try:
        sell_res = client.place_order(
            symbol_config,
            price=new_sell_price,
            size=new_sell_size,
            side="SELL",
        )
        logger.info(
            "エントリー売り注文->orderId:%s, size:%s%s, price:%s円",
            sell_res.get("orderId"),
            new_sell_size,
            symbol_config.symbol,
            new_sell_price,
        )

        order_log_data = {
            "symbol": symbol_config.symbol,
            "exchange": symbol_config.exchange,
            "order_no": int(np.max(dfs.order_log["order_no"]) + 1) if not dfs.order_log.empty else 1,
            "transaction_num": 0,
            "update_num": 0,
            "order_id": sell_res["orderId"],
            "updated_timestamp": now,
            "register_timestamp": now,
            "side": "SELL",
            "principal": Decimal(str(symbol_config.initial_sell_money)),
            "transaction_money": Decimal(str(transaction_money)),
            "total_amount": Decimal(str(symbol_config.initial_sell_money)),
            "initial_price": Decimal(str(new_sell_price)),
            "price": Decimal(str(new_sell_price)),
            "size": Decimal(str(new_sell_size)),
            "executed_size": Decimal("0"),
            "status": "WAITING"
        }

        order_log = OrderLog(**order_log_data)

        dfs.order_log = register_log(df=dfs.order_log, log=order_log)

    except Exception as e:
        logger.error(f"initial_sell_order_45_新規注文IDの取得に失敗しました: {e}")

    return dfs

def store_sell_pool(
    order_detail: OrderResponse,
    order_last_record: OrderLog,
    symbol_config: SymbolConfig,
    dfs: DataFrames,
    sell_prices: SortedSet = SortedSet(),
    ) -> DataFrames:
    """
    売却対象のポジション情報をもとに、Exit注文（売り注文）を生成し、
    注文プール（order_pool_df）に新たな1行として追加する。

    パラメータ:
        order_detail (OrderResponse): 注文詳細（約定した注文の詳細）。
        order_last_record (OrderLog): 約定した最後の買い注文に関する情報
        order_pool_df (pd.DataFrame): 売り注文の情報を格納していくDataFrame。
    戻り値:
        pd.DataFrame: 新しい売り注文が追加された注文プールのDataFrame。
    """
    now = pd.Timestamp.now(tz="Asia/Tokyo")

    bought_money = (order_detail.price * order_detail.cumExecQty).quantize(symbol_config.money_tick, rounding=ROUND_CEILING)

    fee = (bought_money*symbol_config.fee).quantize(symbol_config.money_tick, rounding=ROUND_CEILING)
    asset_fee = (order_detail.cumExecQty * symbol_config.fee).quantize(symbol_config.size_tick, rounding=ROUND_CEILING)

    sell_order = calc_minimum_sell_price(
        size=order_detail.cumExecQty-asset_fee,
        money=bought_money,
        y_rate=symbol_config.margin_rate,
        sell_prices=sell_prices,
        symbol_config=symbol_config
    )

    sell_prices.add(sell_order["min_sell_price"])

    order_log = OrderLog(
            symbol=symbol_config.symbol,
            exchange=symbol_config.exchange,

            order_no=order_last_record.order_no,
            transaction_num=order_last_record.transaction_num + 1,
            update_num=0,
            order_id="未定",
            updated_timestamp=now,
            register_timestamp=now,
            side="SELL",

            principal=Decimal(order_last_record.principal),
            transaction_money=Decimal(sell_order["earned_money"]),
            total_amount=Decimal(order_last_record.total_amount - fee + sell_order["actual_profit"]),

            initial_price=order_detail.price,
            price=Decimal(sell_order["min_sell_price"]),
            size=Decimal(sell_order["size"]),
            executed_size=Decimal("0"),
            status="POOL"
        )

    dfs.order_log = register_log(df=dfs.order_log, log=order_log)

    return dfs, sell_prices

def get_entry_buy_price(
        order_detail: OrderResponse,
        symbol_config: SymbolConfig,
        client: BybitClient,
    ) -> Decimal:
    """
    買いのエントリー価格を決定する関数（最大3回までリトライ）。

    Args:
        order_detail (Dict[str, str]): 注文の詳細情報。注文価格は 'price' キーで取得。
        trading_config (TradingConfig): トレーディング設定情報。

    Returns:
        Decimal: 決定された新規買いエントリー価格。
    """
    fallback_price = (order_detail.price * (symbol_config.lower_rate)).quantize(symbol_config.price_tick, rounding=ROUND_DOWN)

    for attempt in range(2):
        try:
            # ローソク足とATRを取得(スリープは入っている)
            last_close, atr = client.get_last_trade_and_atr(symbol_config)

            # エントリー価格候補を2通り計算し、小さい方を採用
            new_buy_price = min(
                fallback_price,
                (Decimal(str(last_close)) - Decimal(str(atr)) * symbol_config.lower_rate_atr_buy).quantize(symbol_config.price_tick, rounding=ROUND_DOWN)
            )
            return new_buy_price
        except Exception as e:
            logger.warning(f"[リトライ {attempt + 1}/3] get_entry_buy_price失敗: {e}")

    logger.error("3回のリトライに失敗しました。フォールバック価格を返します。")
    return fallback_price

def store_buy_pool(
                    order_detail: OrderResponse,
                    order_last_record: OrderLog,
                    symbol_config: SymbolConfig,
                    dfs: DataFrames,
                    buy_prices: SortedSet = SortedSet(),
                ) -> pd.DataFrame:
    """
    過去の売却記録をもとに、最適な買い注文（エントリー）情報を作成し、
    注文プール（order_pool_df）に新しい行として追加する。

    パラメータ:
        total_amount (Decimal): 次の買いに使う資金（元本＋利益）。
        order_last_record (OrderLog): 最後の売り注文情報（1行のDataFrame）。
        order_pool_df (pd.DataFrame): 注文プールを格納しているDataFrame。
        buy_prices (set): 現在の買い注文価格の候補群。
        tick (Decimal): 価格の最小刻み単位。

    戻り値:
        pd.DataFrame: 新しい買い注文を追加した注文プールのDataFrame。
    """
    # エントリー買い価格を決定
    min_buy_price = get_entry_buy_price(
        order_detail=order_detail,
        symbol_config=symbol_config,
        client=client,
        )

    if order_log.side == "BUY" and buy_prices:
        min_buy_price = (buy_prices[-1] + order_detail.price) / Decimal("2")
        if min_buy_price < buy_prices[-1]:
            return dfs, buy_prices

    now = pd.Timestamp.now(tz="Asia/Tokyo")

    fee = (order_last_record.transaction_money*symbol_config.fee).quantize(symbol_config.money_tick, rounding=ROUND_CEILING)

    new_buy_price, new_buy_size, transaction_money = calc_min_price_without_rounding_loss(
            money=order_last_record.total_amount-fee,
            price=min_buy_price,
            buy_prices=buy_prices,
            symbol_config=symbol_config,
        )

    if order_detail.side == "SELL" or (buy_prices and new_buy_price > buy_prices[-1]):
        order_log = OrderLog(
                symbol=symbol_config.symbol,
                exchange=symbol_config.exchange,
                order_no=order_last_record.order_no,
                transaction_num=order_last_record.transaction_num,
                update_num=0,
                order_id="未定",
                updated_timestamp=now,
                register_timestamp=now,
                side="BUY",
                principal=order_last_record.principal,
                transaction_money=transaction_money,
                total_amount=order_last_record.total_amount-fee,
                initial_price=new_buy_price,
                price=new_buy_price,
                size=new_buy_size,
                executed_size=Decimal("0"),
                status="POOL"
            )
        dfs.order_log = register_log(df=dfs.order_log, log=order_log)
        buy_prices.add(new_buy_price)
    return dfs, buy_prices

def store_order_pool(order_detail: OrderResponse,
                    order_last_record: OrderLog,
                    dfs: DataFrames,
                    symbol_config: SymbolConfig,
                    buy_prices: SortedSet = SortedSet(),
                    sell_prices: SortedSet = SortedSet(),
                    ):

    logger.info(f"store_order_pool_約定->order_no:{order_last_record.order_no}, orderId:{order_detail.orderId}, side:{order_detail.side}, size:{order_detail.qty}{symbol_config.symbol}, price:{order_detail.price}円")


    if order_detail.side == "BUY":
        dfs, sell_prices = store_sell_pool(
                        order_detail=order_detail,
                        order_last_record= order_last_record,
                        symbol_config=symbol_config,
                        dfs=dfs,
                        sell_prices=sell_prices
                    )


        new_buy_order_log = OrderLog(
            symbol=symbol_config.symbol,
            exchange=symbol_config.exchange,
            order_no=int(np.max(dfs.order_log["order_no"]) + 1) if not dfs.order_log.empty else 1,
            transaction_num=0,
            update_num=0,
            order_id="未定",
            updated_timestamp=pd.Timestamp.now(tz="Asia/Tokyo"),
            register_timestamp=pd.Timestamp.now(tz="Asia/Tokyo"),
            side="BUY",
            principal=symbol_config.initial_buy_money,
            transaction_money=Decimal("0"),
            total_amount=symbol_config.initial_buy_money,
            initial_price=Decimal("0"),
            price=Decimal("0"),
            size=Decimal("0"),
            executed_size=Decimal("0"),
            status="Filled"
        )

        dfs, buy_prices = store_buy_pool(
            order_detail=order_detail,
            order_last_record=new_buy_order_log,
            buy_prices=buy_prices,
            symbol_config=symbol_config,
            dfs=dfs,
            client=client,
        )
    else:
        dfs, buy_prices = store_buy_pool(
            order_detail=order_detail,
            order_last_record=order_last_record,
            buy_prices=buy_prices,
            symbol_config=symbol_config,
            dfs=dfs,
            client=client,
        )
    return dfs, sell_prices, buy_prices

def get_change_no_active_orderId(
        dfs: DataFrames,
        symbol_config: SymbolConfig,
        client: BybitClient,
        ) -> Tuple[Dict[str, str], DataFrames]:
    """
    データベース上の有効な注文IDと、現在の実際の有効な注文IDとの差分を資産別に取得する。

    Args:
        dfs (DataFrames): order_log（注文履歴）を含むデータフレームの集合。BaseModel を継承している。

    Returns:
        Tuple[Set[str], Set[str], DataFrames]:
            - order_ids: データベース上で「ORDERED」「WAITING」状態の注文IDの集合
            - diff_order_ids: 上記のうち、現在のAPI上の有効注文IDに存在しないIDの集合
            - dfs: 必要に応じて `order_log` が更新された DataFrames オブジェクト
    """

    order_ids_set = set(
        dfs.order_log.loc[
            (dfs.order_log["status"].isin(["New", "WAITING"])) &
            (dfs.order_log["symbol"] == symbol_config.symbol),
            "order_id"
            ]
        )

    current_order_ids_set = set()
    diff_order_ids_set = set()

    try:
        active_orders_data = client.get_active_orders(symbol_config)
        for order_data in active_orders_data:
            active_order = orderRes_to_OrderResponse(order_data)
            current_order_ids_set.add(active_order.orderId)

            if active_order.orderId not in order_ids_set:
                dfs = register_order_log(active_order, dfs, symbol_config)

        diff_order_ids_set = order_ids_set - current_order_ids_set
        return diff_order_ids_set, dfs

    except Exception as e:
        logger.error(f"get_change_no_active_orderId_42_有効な注文取得に失敗しました: {e}")
        raise

def chunk_to_comma_strings(lst, chunk_size=10):
    """
    入力のリストまたはセットを指定されたサイズごとのチャンク（部分列）に分割し、
    各チャンク内の要素をカンマ区切りの文字列に変換して返す。

    例:
        lst = {"a", "b", "c", "d", "e"}
        chunk_size = 2
        → ["a,b", "c,d", "e"] （順序は不定。順序が必要なら set ではなく list を渡してください）

    パラメータ:
        lst (list or set): 分割対象の文字列コレクション。
        chunk_size (int): 各チャンクのサイズ。デフォルトは10。

    戻り値:
        list: 各チャンクをカンマで結合した文字列のリスト。
    """
    if isinstance(lst, set):
        lst = list(lst)

    return [",".join(lst[i:i+chunk_size]) for i in range(0, len(lst), chunk_size)]

def register_order_log(active_order: OrderResponse, dfs: DataFrames, symbol_config: SymbolConfig) -> DataFrames:

    utc_str = active_order.createdTime
    dt_utc = pd.to_datetime(utc_str, utc=True)
    dt_jst = dt_utc.tz_convert("Asia/Tokyo")

    price = Decimal(str(active_order.price))
    size = Decimal(str(active_order.qty))
    money = price * size

    if active_order.side == "BUY":
        money = money.quantize(symbol_config.money_tick, rounding=ROUND_CEILING)
        principal = money

    elif active_order.side == "SELL":
        money = money.quantize(symbol_config.money_tick, rounding=ROUND_FLOOR)
        principal = money

    order_log = OrderLog(
        symbol=symbol_config.symbol,
        exchange=symbol_config.exchange,
        order_no=np.max(dfs.order_log["order_no"]) + 1 if not dfs.order_log.empty else 1,
        transaction_num=0,
        update_num=0,
        order_id=str(active_order.orderId),
        updated_timestamp=dt_jst,
        register_timestamp=dt_jst,
        side=active_order.side,
        principal=principal,
        transaction_money=money,
        total_amount=money,
        initial_price=price,
        price=price,
        size=size,
        executed_size=0,
        status=active_order.orderStatus
    )

    dfs.order_log = register_log(df=dfs.order_log, log=order_log)

    return dfs

def get_most_recent_record(dfs: DataFrames, order_id: str) -> pd.DataFrame:
    """
    指定された order_id に対応する注文ログのうち、最新のレコードを取得する。

    Parameters:
        order_log_df (pd.DataFrame): 注文ログのデータフレーム。
        少なくとも 'order_id' および 'update_num' カラムを含む必要がある。
        order_id (str): 対象となる注文ID（数値または文字列形式）。

    Returns:
        OrderLog: 対象 order_id に該当し、かつ update_num が最大のレコード（1行のDataFrame）。
    """

    dfs.order_log["order_id"] = dfs.order_log["order_id"].astype("string")

    filtered = dfs.order_log[dfs.order_log["order_id"] == str(order_id)]
    filtered = filtered.loc[filtered["update_num"].idxmax()].to_frame().T

    if len(filtered) != 1:
        logger.error(f"get_most_recent_record_29_該当の最新レコードが1行ではありません。order_id: {order_id}")
        raise Exception(f"該当の最新レコードが1行ではありません。order_id: {order_id}")

    try:
        log = OrderLog(**filtered.iloc[0].to_dict())
    except IndexError:
        logger.error("get_most_recent_record_31_order_recordが空で、1行目が存在しません")
        raise Exception("order_recordが空で、1行目が存在しません")

    return log

def extract_order_summary(dfs: DataFrames, symbol_config: SymbolConfig) -> Tuple[pd.DataFrame, list, pd.DataFrame, list]:
    """
    注文ログデータ（dfs.order_log）から、指定条件に基づいた4種類の結果を抽出する。

    戻り値:
        Tuple:
            - buy_pool_top10 (DataFrame): BUYでPOOLかつpriceが上位10件に入るレコード
            - buy_order_ids_desc (List): BUYで上位10件に入らないWAITING/Newのorder_id（降順）
            - sell_pool_bottom10 (DataFrame): SELLでPOOLかつpriceが下位10件に入るレコード
            - sell_order_ids_asc (List): SELLで下位10件に入らないWAITING/Newのorder_id（昇順）
    """
    statuses = ["POOL", "WAITING", "New"]
    dfs.order_log = normalize_order_log_df(dfs.order_log)

    df = dfs.order_log[
        (dfs.order_log["status"].isin(statuses)) &
        (dfs.order_log["symbol"] == symbol_config.symbol)
    ].copy()

    df["price_decimal"] = df["price"].apply(Decimal)

    buy_df = df[df["side"] == "BUY"]
    top10_buy_prices = (
    buy_df.sort_values("price_decimal", ascending=False)
        .loc[:, "price_decimal"]
        .head(10)
        .unique()
)

    buy_pool_top10 = buy_df[
        (buy_df["price_decimal"].isin(top10_buy_prices)) &
        (buy_df["status"] == "POOL")
    ].sort_values("price_decimal", ascending=False)

    buy_waiting_ordered_not_top10 = buy_df[
        (~buy_df["price_decimal"].isin(top10_buy_prices)) &
        (buy_df["status"].isin(["WAITING", "New"]))
    ]
    buy_order_ids_desc = (
        buy_waiting_ordered_not_top10
        .sort_values("price_decimal", ascending=True)["order_id"]
        .tolist()
    )

    sell_df = df[df["side"] == "SELL"]
    bottom10_sell_prices = (
    sell_df.sort_values("price_decimal", ascending=True)
        .loc[:, "price_decimal"]
        .head(10)
        .unique()
)

    sell_pool_bottom10 = sell_df[
        (sell_df["price_decimal"].isin(bottom10_sell_prices)) &
        (sell_df["status"] == "POOL")
    ].sort_values("price_decimal", ascending=True)

    sell_waiting_ordered_not_bottom10 = sell_df[
        (~sell_df["price_decimal"].isin(bottom10_sell_prices)) &
        (sell_df["status"].isin(["WAITING", "New"]))
    ]
    sell_order_ids_asc = (
        sell_waiting_ordered_not_bottom10
        .sort_values("price_decimal", ascending=False)["order_id"]
        .tolist()
    )

    return buy_pool_top10, buy_order_ids_desc, sell_pool_bottom10, sell_order_ids_asc

def ms_to_jst_datetime(ms: str) -> datetime:
    jst = timezone(timedelta(hours=9))
    return datetime.fromtimestamp(int(ms) / 1000, tz=jst)

def orderRes_to_OrderResponse(order_detail: Dict[str, Any]) -> OrderResponse:
    """
    辞書形式の注文詳細をOrderResponseオブジェクトに変換する関数。

    Args:
        order_detail (Dict[str, Any]): 注文詳細の辞書。

    Returns:
        OrderResponse: 注文詳細を含むOrderResponseオブジェクト。
    """
    return OrderResponse(
        orderId=order_detail["orderId"],
        symbol=order_detail["symbol"],
        price=Decimal(order_detail["price"]),
        qty=Decimal(order_detail["qty"]),
        side=order_detail["side"].upper(),
        orderStatus=order_detail["orderStatus"],
        leavesQty=Decimal(order_detail["leavesQty"]),
        cumExecQty=Decimal(order_detail["cumExecQty"]),
        createdTime=ms_to_jst_datetime(order_detail["createdTime"]),
        updatedTime=ms_to_jst_datetime(order_detail["updatedTime"]),
    )

def select_and_change_order(
    dfs: DataFrames,
    symbol_config: SymbolConfig,
    client: BybitClient,
) -> Tuple[DataFrames, List[str]]:
    """
    注文履歴から最新の約定注文を取得し、DataFrame として返す。

    Parameters:
        dfs (DataFrames): 注文履歴を含むデータフレームの集合。BaseModel を継承している。

    Returns:
        dfs(DataFrames): 注文履歴のデータフレーム。
    """

    buy_pool_top10, buy_ids_desc, sell_pool_bottom10, sell_ids_asc = extract_order_summary(dfs=dfs, symbol_config=symbol_config)


    if buy_ids_desc+sell_ids_asc:
        logger.info(f"select_and_change_order_22_注文入れ替えのための注文キャンセル")
    for cancel_id in buy_ids_desc + sell_ids_asc:
        try:
            order_data = client.get_order(str(cancel_id))
            order_detail = orderRes_to_OrderResponse(order_data)
        except Exception as e:
            logger.error(f"select_and_change_order_27_注文情報の取得に失敗しました: {e}")
            continue
        if order_detail.orderStatus != "New":
            continue
        try:
            client.cancel_order(symbol_config, order_id=order_detail.orderId)
            dfs.order_log.loc[dfs.order_log["order_id"] == order_detail.orderId, "status"] = "CANCELED"
            dfs.order_log.loc[dfs.order_log["order_id"] == str(order_detail.orderId), "executed_size"] = order_detail.cumExecQty
            dfs.order_log.loc[dfs.order_log["order_id"] == order_detail.orderId, "status"] = "POOL"
        except Exception as e:
            logger.error(f"select_and_change_order_49_キャンセルに失敗しました: {e}")
            continue

    dfs = place_selected_orders(
        dfs=dfs,
        selected_pool_df=buy_pool_top10,
        symbol_config=symbol_config,
        client=client,
    )

    dfs = place_selected_orders(
        dfs=dfs,
        selected_pool_df=sell_pool_bottom10,
        symbol_config=symbol_config,
        client=client,
    )

    ordered_id_lst = dfs.order_log[
                                dfs.order_log["status"].isin(["WAITING", "New"]) &
                                (dfs.order_log["symbol"] == symbol_config.symbol)
                            ]["order_id"].tolist()

    return dfs, ordered_id_lst

def place_selected_orders(
    dfs: DataFrames,
    selected_pool_df: pd.DataFrame,
    symbol_config: SymbolConfig,
    *,
    client: BybitClient,
) -> DataFrames:
    """
    指定された注文データ（POOL状態）から最大 order_num 件の注文を発注する。

    Args:
        dfs (DataFrames): order_log や asset_log を保持・更新する構造体。
        selected_pool_df (pd.DataFrame): 発注対象となるPOOL注文レコード（1件以上想定）。
        config (TradingConfig): APIキー、シンボル、市場設定、取引戦略設定などを含む設定オブジェクト。
        order_num (int): 実行する注文の最大件数。

    Returns:
        DataFrames: ステータス更新後の dfs（主に order_log が変更される）。
    """
    res = None
    for order_log in selected_pool_df.itertuples():
        try:
            logger.info(f"place_selected_orders_21{order_log.side}の約定に近い入れ替え注文開始")
            res = client.place_order(
                symbol_config,
                price=Decimal(str(order_log.price)),
                size=Decimal(str(order_log.size)),
                side=str(order_log.side),
            )
            idx = order_log.Index
            dfs.order_log.at[idx, "order_id"] = res["orderId"]
            dfs.order_log.at[idx, "status"] = "WAITING"

        except Exception as e:
            logger.error(f"select_and_change_order_41_{order_log.side}注文に失敗しました: {e}")
            logger.error(f"select_and_change_order_42_res:{res}{e}")
            continue

    return dfs

def revision_pool_order(dfs: DataFrames, symbol_config: SymbolConfig, sell_prices: SortedSet = SortedSet(), buy_prices: SortedSet = SortedSet()) -> DataFrames:

    now = pd.Timestamp.now(tz="Asia/Tokyo")
    gap_minutes = float(symbol_config.required_minutes_to_exceed_gap)

    filtered_df = dfs.order_log[
        (dfs.order_log["status"].isin(["POOL", "FAR_TOO_LOW_PRICE", "FAR_TOO_LOW_PRICE"])) &
        (dfs.order_log["symbol"] == symbol_config.symbol) &
        ((now - dfs.order_log["updated_timestamp"]) > pd.Timedelta(minutes=gap_minutes))
    ]

    for order_record in filtered_df.itertuples():
        index = order_record.Index
        try:
            order_record = OrderLog(
                symbol=symbol_config.symbol,
                exchange=symbol_config.exchange,
                order_no=order_record.order_no,
                transaction_num=order_record.transaction_num,
                update_num=order_record.update_num,
                order_id=order_record.order_id,
                updated_timestamp=order_record.updated_timestamp,
                register_timestamp=order_record.register_timestamp,
                side=order_record.side,
                principal=Decimal(str(order_record.principal)),
                transaction_money=Decimal(str(order_record.transaction_money)),
                total_amount=Decimal(str(order_record.total_amount)),
                initial_price=Decimal(str(order_record.initial_price)),
                price=Decimal(str(order_record.price)),
                size=Decimal(str(order_record.size)),
                executed_size=Decimal(str(order_record.executed_size)),
                status=order_record.status
            )
        except ValidationError as e:
            print(f"変換エラー: {e}")
            continue
        diff = now - order_record.register_timestamp

        diff_minutes = Decimal(str(diff.total_seconds())) / Decimal("60")

        cahange_price_flg = False

        new_profit_margin_sell = ((Decimal(1) + symbol_config.r_per_minute) ** diff_minutes)
        new_profit_margin_sell = new_profit_margin_sell + symbol_config.margin_rate_fee_multiplier*symbol_config.fee
        if order_record.side == "SELL" and order_record.initial_price*new_profit_margin_sell > order_record.price:

            new_sell = calc_minimum_sell_price(
                    size=order_record.size,
                    money=(order_record.initial_price*order_record.size).quantize(symbol_config.money_tick, rounding=ROUND_CEILING),
                    y_rate=new_profit_margin_sell - Decimal(1),
                    sell_prices=sell_prices,
                    symbol_config=symbol_config,
                    )

            new_total_amount = order_record.total_amount + new_sell["earned_money"] - order_record.transaction_money
            new_price = new_sell["min_sell_price"]
            new_size = order_record.size
            cahange_price_flg = True
            new_transaction_money = new_sell["earned_money"]
            sell_prices.add(new_sell["min_sell_price"])
            sell_prices.discard(order_record.price)
        elif order_record.side == "BUY":
            new_price_buy = order_record.initial_price * (Decimal(1) + symbol_config.asset_per_minute) ** diff_minutes
            new_price_buy = new_price_buy.quantize(symbol_config.price_tick, rounding=ROUND_FLOOR)

            new_price, new_size, new_transaction_money = calc_min_price_without_rounding_loss(
                money=order_record.total_amount,
                price=new_price_buy,
                buy_prices=buy_prices,
                symbol_config=symbol_config,
                )

            if new_price > order_record.price:
                cahange_price_flg = True
                new_total_amount = order_record.total_amount
                buy_prices.add(new_price)
                buy_prices.discard(order_record.price)

        if cahange_price_flg:
            dfs.order_log.loc[index, [
            "update_num",
            "updated_timestamp",
            "transaction_money",
            "total_amount",
            "price",
            "size"
        ]] = [
            order_record.update_num + 1,
            now,
            new_transaction_money,
            new_total_amount,
            new_price,
            new_size
        ]
            logger.info(f"revision_pool_order_107_POOLの注文の価格を変更しました。order_no: {order_record.order_no},side: {order_record.side}, update_num: {order_record.update_num}->{order_record.update_num + 1},  price: {order_record.price} → {new_price}, size: {order_record.size} → {new_size}, transaction_money: {order_record.transaction_money} → {new_transaction_money}, total_amount: {order_record.total_amount} → {new_total_amount}")
    return dfs

def get_order_prices(dfs: DataFrames, symbol_config: SymbolConfig) -> Tuple[SortedSet, SortedSet]:
    """
    注文ログから現在の売り注文価格と買い注文価格を取得する。

    Args:
        dfs (DataFrames): 注文ログを含むデータフレームの集合。BaseModel を継承している。

    Returns:
        Tuple[set, set]: 売り注文価格のセットと買い注文価格のセット。
    """
    filtered_df = dfs.order_log[
    (dfs.order_log["status"].isin(["New", "WAITING", "POOL"])) &
    (dfs.order_log["symbol"] == symbol_config.symbol)
    ]
    sell_prices = SortedSet(
        filtered_df[filtered_df["side"] == "SELL"]["price"].unique()
    ) if "SELL" in filtered_df["side"].values else SortedSet()
    buy_prices = SortedSet(
        filtered_df[filtered_df["side"] == "BUY"]["price"].unique()
    ) if "BUY" in filtered_df["side"].values else SortedSet()

    return sell_prices, buy_prices

def store_order_pool_expired(order_detail: OrderResponse,
                    order_last_record: OrderLog,
                    dfs: DataFrames,
                    symbol_config: SymbolConfig,
                    ):

    logger.info(f"store_order_pool_expired_注文がPost-Onlyで拒否->order_no:{order_last_record.order_no}, orderId:{order_detail.orderId}, side:{order_detail.side}, size:{order_detail.qty}{symbol_config.symbol}, price:{order_detail.price}円")
    order_detail.cumExecQty = order_last_record.size
    if order_detail.side == "BUY":

        dfs, buy_prices = store_buy_pool(
                        order_detail=order_detail,
                        order_last_record=order_last_record,
                        buy_prices=SortedSet(),
                        symbol_config=symbol_config,
                        dfs=dfs,
                        client=client,
                        )
    else:
        order_last_record.transaction_num -= 1
        dfs, sell_prices = store_sell_pool(
                        order_detail=order_detail,
                        order_last_record= order_last_record,
                        symbol_config=symbol_config,
                        dfs=dfs,
                        sell_prices=SortedSet(),
                    )
    return dfs

def main(configs, dfs, session, client):

    dfs.order_log = normalize_order_log_df(dfs.order_log)
    logger.info("main開始")

    now = pd.Timestamp.now(tz="Asia/Tokyo")

    try:
        coin_value_dict = client.get_prices(configs.bybit.symbol_list)
        dfs, assets_dict = get_asset(
                                    client=client,
                                    coin_value_dict=coin_value_dict,
                                    dfs=dfs,
                                    )
    except Exception as e:
        logger.error(f"19_資産残高の取得に失敗しました: {e}")
        return dfs

    dfs=check_valid_prices(dfs=dfs, configs=configs, coin_value_dict=coin_value_dict)

    for i, symbol_config in enumerate(configs.bybit.pairs.values()):

        try:
            diff_order_ids_set, dfs = get_change_no_active_orderId(
                dfs=dfs,
                symbol_config=symbol_config,
                client=client,
            )

        except Exception as e:
            if i < len(configs.bybit.pairs) - 1:
                logger.error(f"main_26_有効な注文取得に失敗しました: {e}")
                continue
            else:
                logger.error(f"main_26_有効な注文取得に失敗しました: {e}")
                return dfs

        condition = (
                dfs.order_log["status"].isin(["New", "WAITING"]) &
                (dfs.order_log["symbol"] == symbol_config.symbol)
            )


        existence_buy_order = (dfs.order_log.loc[condition, "side"] == "BUY").any()
        existence_sell_order = (dfs.order_log.loc[condition, "side"] == "SELL").any()

        total_sell_size = dfs.order_log.loc[
                (dfs.order_log["status"] == "POOL") &
                (dfs.order_log["side"] == "SELL") &
                (dfs.order_log["symbol"] == symbol_config.symbol),
                "size"
            ].sum()

        if symbol_config.quote_coin == "USDT":
            margin_sell_hold = symbol_config.initial_sell_money
            margin_buy_hold = symbol_config.initial_buy_money
        else:
            margin_sell_hold = symbol_config.initial_sell_money * Decimal("10")
            margin_buy_hold = symbol_config.initial_buy_money * Decimal("10")

        if (
            not existence_sell_order
            and assets_dict["transferBalance"][symbol_config.base_coin] - total_sell_size >= symbol_config.min_order_qty
            and assets_dict["transferBalance"][symbol_config.base_coin] * coin_value_dict[symbol_config.base_coin] / coin_value_dict[symbol_config.quote_coin] >= symbol_config.min_order_amt
            and assets_dict["transferBalance"][symbol_config.base_coin] * coin_value_dict[symbol_config.base_coin] >= margin_sell_hold
            ):
            try:
                dfs = initial_sell_order(
                    symbol_config=symbol_config,
                    dfs=dfs,
                    amount=assets_dict["transferBalance"][symbol_config.base_coin],
                    coin_value_dict=coin_value_dict,
                    client=client,
                )
            except Exception as e:
                logger.error(f"main_35_初期売り注文に失敗しました: {e}")


        if (
            not existence_buy_order
            and assets_dict["transferBalance"][symbol_config.quote_coin] >= symbol_config.min_order_amt
            ):
            dfs = initial_buy_order(
                symbol_config=symbol_config,
                configs=configs,
                dfs=dfs,
                client=client,
            )


        sell_prices, buy_prices = get_order_prices(dfs=dfs, symbol_config=symbol_config)
        if diff_order_ids_set:

            for diff_order_id in diff_order_ids_set:
                try:
                    order_data = client.get_order(str(diff_order_id))
                    order_detail = orderRes_to_OrderResponse(order_data)
                except Exception as e:
                    logger.error(f"73_約定した注文の詳細取得に失敗しました: {e}")
                    continue

                order_last_record = get_most_recent_record(dfs, order_detail.orderId)

                if order_detail.orderStatus == "New" or order_detail.orderStatus == "PartiallyFilled":
                    continue
                elif order_detail.orderStatus == "Filled":

                    dfs, sell_prices, buy_prices = store_order_pool(
                        order_detail=order_detail,
                        order_last_record=order_last_record,
                        symbol_config=symbol_config,
                        dfs=dfs,
                        buy_prices=buy_prices,
                        sell_prices=sell_prices,
                    )

                elif order_detail.orderStatus == "Rejected":
                    dfs = store_order_pool_expired(
                            order_detail=order_detail,
                            order_last_record=order_last_record,
                            dfs=dfs,
                            symbol_config=symbol_config,
                            )

                else:
                    logger.error(f"約定していないのに取引が停止：{order_detail}")


                now = pd.Timestamp.now(tz="Asia/Tokyo")
                dfs.order_log.loc[
                        (dfs.order_log["order_id"] == order_detail.orderId) &
                        (dfs.order_log["update_num"] == order_last_record.update_num),
                        ["updated_timestamp", "executed_size", "status"]
                    ] = [now, order_detail.cumExecQty, order_detail.orderStatus]


        dfs, current_order_ids = select_and_change_order(
            dfs=dfs,
            symbol_config=symbol_config,
            client=client,
        )
        for current_order_id in current_order_ids:
            try:
                order_data = client.get_order(str(current_order_id))
                order_detail = orderRes_to_OrderResponse(order_data)
            except Exception as e:
                logger.error(f"main_122_注文情報の取得に失敗しました: {e}")
                logger.error(f"main_123_current_order_ids_chunk: {current_order_id}")
                continue

            if order_detail.orderStatus != "New" and order_detail.orderStatus != "PartiallyFilled":
                continue
            try:
                order_record = get_most_recent_record(dfs, order_detail.orderId)
            except Exception as e:
                logger.error(f"main_274_最新のレコード取得に失敗しました: {e}")
                continue

            left_size = order_record.size - order_detail.cumExecQty

            now = pd.Timestamp.now(tz="Asia/Tokyo")
            diff = now - order_record.register_timestamp

            diff_minutes = Decimal(str(diff.total_seconds())) / Decimal("60")


            new_profit_margin_sell = ((Decimal(1) + symbol_config.r_per_minute) ** diff_minutes )

            change_order_flg = False

            if (left_size >= symbol_config.min_order_qty
                and order_record.side == "SELL"
                and order_record.initial_price*new_profit_margin_sell > order_record.price
                ):

                new_transaction_money = order_record.transaction_money - order_detail.cumExecQty * order_record.price
                new_transaction_money = new_transaction_money.quantize(symbol_config.money_tick, rounding=ROUND_FLOOR)

                new_sell = calc_minimum_sell_price(
                    size=left_size,
                    money=(order_record.initial_price * left_size).quantize(symbol_config.money_tick, rounding=ROUND_DOWN),
                    y_rate=new_profit_margin_sell- Decimal(1),
                    sell_prices=sell_prices,
                    symbol_config=symbol_config,
                    )

                new_total_amount = order_record.total_amount + new_sell["earned_money"] - new_transaction_money
                new_transaction_money = new_sell["earned_money"]

                try:
                    new_sell_res = client.amend_order(
                        symbol_config,
                        order_id=current_order_id,
                        price=new_sell["min_sell_price"],
                    )
                except Exception as e:
                    logger.error(f"main_234_注文の変更に失敗しました: {e}")
                    continue

                new_order_id = str(new_sell_res.get("orderId", current_order_id))

                change_order_flg = True

                sell_prices.add(new_sell['min_sell_price'])
                sell_prices.discard(order_record.price)

                new_price = new_sell['min_sell_price']
                new_size = left_size
                logger.info(f"main351_売り価格変更->orderId:{new_sell_res['orderId']},order_no:{order_record.order_no},往復回数：{order_record.transaction_num} size:{left_size}{symbol_config.symbol}, price:{order_record.price}->{new_price}円, 元手＋リターン:{order_record.total_amount}->{new_total_amount}円")


            elif left_size > symbol_config.min_order_qty and order_record.side == "BUY":
                new_price_buy = order_record.initial_price * (Decimal(1) + symbol_config.asset_per_minute) ** diff_minutes
                new_price_buy = new_price_buy.quantize(symbol_config.price_tick, rounding=ROUND_FLOOR)

                new_transaction_money_decimal = order_record.total_amount - order_detail.cumExecQty * order_record.price

                new_transaction_money = new_transaction_money_decimal.quantize(symbol_config.money_tick, rounding=ROUND_FLOOR)

                new_price_buy, new_size, new_transaction_money = calc_min_price_without_rounding_loss(
                    money=new_transaction_money,
                    price=new_price_buy,
                    buy_prices=buy_prices,
                    symbol_config=symbol_config,
                    )
                if new_price_buy > order_record.price:
                    if left_size < new_size:
                        change_qty = True
                        new_size = order_record.size - left_size + new_size
                    else:
                        change_qty = False
                        new_size = order_record.size
                    try:
                        amend_kwargs = {
                            "order_id": current_order_id,
                            "price": new_price_buy,
                        }
                        if change_qty:
                            amend_kwargs["size"] = new_size
                        new_buy_res = client.amend_order(symbol_config, **amend_kwargs)
                    except Exception as e:
                        logger.error(f"main_323_注文の変更に失敗しました: {e}")
                        continue

                    new_order_id = str(new_buy_res.get("orderId", current_order_id))
                    change_order_flg = True
                    new_total_amount = order_record.total_amount
                    buy_prices.add(new_price_buy)
                    buy_prices.discard(order_record.price)
                    logger.info(f"main337_買い価格変更->order_no:{order_record.order_no}, orderId:{new_buy_res['orderId']}, 往復回数：{order_record.transaction_num}, size:{order_record.size}->{new_size}{symbol_config.symbol}, price:{order_record.price}->{new_price_buy}円, transaction_money:{order_record.transaction_money}->{new_transaction_money}円, 元手＋リターン:{order_record.total_amount}->{new_total_amount}円")
                    new_price = new_price_buy

            if change_order_flg:

                dfs.order_log.loc[
                    (dfs.order_log["order_id"] == order_detail.orderId),
                    ["executed_size", "status"]
                ] = [order_detail.cumExecQty, "UPDATED"]

                now = pd.Timestamp.now(tz="Asia/Tokyo")
                order_log = OrderLog(
                    symbol=symbol_config.symbol,
                    exchange=symbol_config.exchange,
                    order_no=order_record.order_no,
                    transaction_num=order_record.transaction_num,
                    order_id=new_order_id,
                    update_num=order_record.update_num + 1,
                    updated_timestamp=now,
                    register_timestamp=order_record.register_timestamp,
                    side=order_record.side,
                    principal=order_record.principal,
                    transaction_money=new_transaction_money,
                    total_amount=new_total_amount,
                    initial_price=order_record.initial_price,
                    price=new_price,
                    size=new_size,
                    executed_size=Decimal("0"),
                    status="WAITING"
                )

                dfs.order_log = register_log(df=dfs.order_log, log=order_log)

    dfs = revision_pool_order(dfs=dfs, symbol_config=symbol_config, sell_prices=sell_prices, buy_prices=buy_prices)

    for col in dfs.asset_log.select_dtypes(include="object").columns:
        dfs.asset_log[col] = dfs.asset_log[col].apply(convert_obj)

    df_asset_log_converted = dfs.asset_log.copy()


    for col in dfs.asset_log.select_dtypes(include="object").columns:
        dfs.asset_log[col] = dfs.asset_log[col].astype(str)

    df_asset_log_converted.to_parquet(configs.common.paths.asset_log_path, index=False)


    dfs.order_log.to_parquet(configs.common.paths.order_log_path, index=False)
    dfs.asset_log.to_parquet(configs.common.paths.asset_log_path, index=False)

    return dfs

if __name__ == "__main__":
    try:
        if is_lock_valid(lock_file=lock_file):
            print("他のPCが処理中と判断。終了します。")
        else:
            print("このPCで処理を実行します。")
            acquire_lock(lock_file=lock_file)
            last_save_timestamp = datetime.min.replace(tzinfo=ZoneInfo("Asia/Tokyo"))
            MAX_AGE_SECONDS = 60 * 60 * 24 * 2
            session = HTTP(
                    testnet=False,
                    api_key=configs.bybit.apiKey,
                    api_secret=configs.bybit.secretKey,
                )
            client = BybitClient(
                session=session,
                configs=configs,
                exchange_config=configs.bybit,
                logger=logger,
            )
            while True:

                now_jst = datetime.now(ZoneInfo("Asia/Tokyo"))
                timestamp = now_jst.strftime("%Y%m%d_%H%M%S")
                dfs = load_dataframes(configs=configs)
                print("実行中…")
                dfs = main(configs=configs, dfs=dfs, session=session, client=client)
                if not is_lock_valid(lock_file=lock_file):
                    print("ファイルが削除されたので、処理を終了します。")
                    break
                acquire_lock(lock_file=lock_file)
                logger.info(f"処理完了")

                if (now_jst - last_save_timestamp).total_seconds() >= 600:
                    order_backup = configs.common.paths.backup_folder_path / f"order_log_{timestamp}.parquet"
                    asset_backup = configs.common.paths.backup_folder_path / f"asset_log_{timestamp}.parquet"


                    df_asset_log_converted = dfs.asset_log.copy()

                    if "assets" in df_asset_log_converted.columns:
                        df_asset_log_converted["assets"] = df_asset_log_converted["assets"].apply(
                            lambda x: json.dumps(x) if isinstance(x, dict) else (x if pd.isna(x) else str(x))
                        )

                    for col in ["money", "total_assets"]:
                        if col in df_asset_log_converted.columns:
                            df_asset_log_converted[col] = pd.to_numeric(df_asset_log_converted[col], errors="coerce")

                    df_asset_log_converted.to_parquet(asset_backup, index=False)

                    dfs.order_log.to_parquet(order_backup, index=False)

                    for f in configs.common.paths.backup_folder_path.glob("*.parquet"):
                        if f.stat().st_mtime < time.time() - MAX_AGE_SECONDS:
                            f.unlink()


                    last_save_timestamp = now_jst
                    logger.info(f"バックアップ保存完了: {order_backup}, {asset_backup}")

    finally:
        release_lock(lock_file=lock_file)
        for col in dfs.order_log.select_dtypes(include="object").columns:
            dfs.order_log[col] = dfs.order_log[col].astype(str)



        for col in dfs.asset_log.select_dtypes(include="object").columns:
            dfs.asset_log[col] = dfs.asset_log[col].apply(convert_obj)

        dfs.order_log.to_parquet(configs.common.paths.order_log_path, index=False)
        dfs.asset_log.to_parquet(configs.common.paths.asset_log_path, index=False)