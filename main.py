#!/usr/bin/env python3
"""
Nifty50 ATM Straddle VWAP Algo Trading Bot

Sells ATM straddle when the combined straddle price crosses above VWAP
and then comes back below it. Stoploss of Rs 2000, EOD exit at 15:15.
"""

import argparse
import logging
import time
from datetime import datetime

import requests

import config
from auth import authenticate
from api import JainamAPI
from websocket_client import MarketDataWS
from strategy import StraddleStrategy, State

logger = logging.getLogger(__name__)

# NSE index quote URL (for getting Nifty50 spot price)
NSE_INDEX_URL = "https://www.nseindia.com/api/allIndices"


def get_nifty_spot() -> float:
    """Fetch the current Nifty50 spot price from NSE."""
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "application/json",
    }
    session = requests.Session()
    # NSE requires a prior page visit for cookies
    session.get("https://www.nseindia.com", headers=headers, timeout=10)
    resp = session.get(NSE_INDEX_URL, headers=headers, timeout=10)
    resp.raise_for_status()
    data = resp.json()
    for idx in data.get("data", []):
        if idx.get("index") == "NIFTY 50":
            return float(idx["last"])
    raise RuntimeError("Could not find NIFTY 50 in NSE index data")


def wait_until(target_time_str: str):
    """Wait until HH:MM time today. Returns immediately if already past."""
    h, m = map(int, target_time_str.split(":"))
    while True:
        now = datetime.now()
        if now.hour > h or (now.hour == h and now.minute >= m):
            return
        remaining = (h - now.hour) * 3600 + (m - now.minute) * 60 - now.second
        logger.info("Waiting for %s... (%.0f seconds remaining)", target_time_str, remaining)
        time.sleep(min(remaining, 30))


def main():
    parser = argparse.ArgumentParser(description="Nifty50 ATM Straddle VWAP Bot")
    parser.add_argument("--paper", action="store_true", help="Paper trading mode (log orders, don't execute)")
    parser.add_argument("--spot", type=float, help="Override Nifty spot price (skip NSE fetch)")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(f"algo_{datetime.now().strftime('%Y%m%d')}.log"),
        ],
    )

    # --- Step 1: Authenticate ---
    logger.info("=== Starting ATM Straddle VWAP Bot ===")
    session = authenticate()
    user_id = session["user_id"]
    user_session = session["user_session"]
    susertoken = session["susertoken"]
    act_id = session["act_id"]
    logger.info("Authenticated as %s", user_id)

    # --- Step 2: Initialize API ---
    api = JainamAPI(user_session, user_id)

    if args.paper:
        logger.info("*** PAPER TRADING MODE — orders will be logged but not executed ***")
        _real_place = api.place_order
        _real_sqoff = api.square_off

        def _mock_place(*a, **kw):
            logger.info("[PAPER] place_order(%s, %s)", a, kw)
            return {"status": "paper", "norenordno": "PAPER-001"}

        def _mock_sqoff(*a, **kw):
            logger.info("[PAPER] square_off(%s, %s)", a, kw)
            return {"status": "paper"}

        api.place_order = _mock_place
        api.square_off = _mock_sqoff

    # --- Step 3: Get Nifty spot and find ATM options ---
    if args.spot:
        spot = args.spot
        logger.info("Using overridden spot price: %.2f", spot)
    else:
        spot = get_nifty_spot()
        logger.info("Nifty50 spot price: %.2f", spot)

    atm = api.find_atm_options(spot)
    ce_contract = atm["ce"]
    pe_contract = atm["pe"]
    logger.info("ATM Strike: %d, Expiry: %s", atm["strike"], atm["expiry"])
    logger.info("CE: %s (token %s)", ce_contract["trading_symbol"], ce_contract["token"])
    logger.info("PE: %s (token %s)", pe_contract["trading_symbol"], pe_contract["token"])

    # --- Step 4: Initialize strategy ---
    strategy = StraddleStrategy(api, ce_contract, pe_contract)

    # --- Step 5: Connect WebSocket ---
    ws = MarketDataWS(user_id, susertoken, act_id)

    def on_tick(token, ltp):
        strategy.on_tick(token, ltp)

    ws.on_tick = on_tick
    ws.connect()

    # Subscribe to CE and PE tokens
    ce_token = f"{config.EXCHANGE}|{ce_contract['token']}"
    pe_token = f"{config.EXCHANGE}|{pe_contract['token']}"
    ws.subscribe([ce_token, pe_token])

    # --- Step 6: Wait for entry time ---
    logger.info("Waiting for entry time %s...", config.ENTRY_TIME)
    wait_until(config.ENTRY_TIME)
    logger.info("Entry time reached — starting strategy")
    strategy.start()

    # --- Step 7: Event loop ---
    try:
        while strategy.state != State.EXITED:
            time.sleep(1)
            strategy.check_eod_exit()

            # Log periodic status
            if strategy.straddle_price > 0 and int(time.time()) % 30 == 0:
                logger.info(
                    "Status: state=%s straddle=%.2f vwap=%.2f ce=%.2f pe=%.2f",
                    strategy.state.value,
                    strategy.straddle_price,
                    strategy.vwap,
                    strategy.ce_ltp,
                    strategy.pe_ltp,
                )

    except KeyboardInterrupt:
        logger.info("Interrupted by user")
        if strategy.state == State.IN_POSITION:
            logger.info("Exiting open position on interrupt...")
            strategy._exit_position("MANUAL")

    finally:
        ws.close()
        logger.info("=== Bot shutdown complete ===")


if __name__ == "__main__":
    main()
