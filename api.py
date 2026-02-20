import json
import logging
from datetime import datetime, date

import requests

import config

logger = logging.getLogger(__name__)


class JainamAPI:
    def __init__(self, user_session: str, user_id: str):
        self.user_session = user_session
        self.user_id = user_id
        self.headers = {
            "Authorization": f"Bearer {self.user_session}",
            "Content-Type": "application/json",
        }
        self._contract_master = None

    # ------------------------------------------------------------------
    # Contract master
    # ------------------------------------------------------------------
    def get_contract_master(self) -> list[dict]:
        """Download and cache the NFO contract master."""
        if self._contract_master is not None:
            return self._contract_master

        logger.info("Downloading NFO contract master...")
        resp = requests.get(config.CONTRACT_MASTER_URL)
        resp.raise_for_status()
        data = resp.json()
        # Response is {"NFO": [...]}, extract the list
        self._contract_master = data.get("NFO", [])
        logger.info("Contract master loaded: %d instruments", len(self._contract_master))
        return self._contract_master

    def find_atm_options(self, spot_price: float) -> dict:
        """
        Find the ATM CE and PE for the current weekly Nifty expiry.
        Returns dict with keys: strike, ce, pe (each ce/pe is the contract dict).
        """
        atm_strike = round(spot_price / config.STRIKE_INTERVAL) * config.STRIKE_INTERVAL
        logger.info("Spot=%.2f → ATM strike=%d", spot_price, atm_strike)

        contracts = self.get_contract_master()
        today = date.today()

        # Filter Nifty option contracts
        nifty_opts = []
        for c in contracts:
            symbol = c.get("symbol", "")
            instrument_type = c.get("instrument_type", "")
            if instrument_type != "OPTIDX":
                continue
            if symbol.upper() != "NIFTY":
                continue
            # Must have strike price matching ATM
            try:
                strike = float(c.get("strike_price", 0))
            except (ValueError, TypeError):
                continue
            if int(strike) != atm_strike:
                continue
            # expiry_date is epoch milliseconds
            try:
                expiry_ms = int(c.get("expiry_date", 0))
                expiry = datetime.fromtimestamp(expiry_ms / 1000).date()
            except (ValueError, TypeError, OSError):
                continue
            if expiry < today:
                continue
            nifty_opts.append((expiry, c))

        if not nifty_opts:
            raise RuntimeError(f"No ATM options found for strike {atm_strike}")

        # Find nearest expiry
        nifty_opts.sort(key=lambda x: x[0])
        nearest_expiry = nifty_opts[0][0]
        weekly = [c for exp, c in nifty_opts if exp == nearest_expiry]

        ce = None
        pe = None
        for c in weekly:
            optt = c.get("option_type", "")
            if optt == "CE":
                ce = c
            elif optt == "PE":
                pe = c

        if not ce or not pe:
            raise RuntimeError(f"Could not find both CE and PE for strike {atm_strike}, expiry {nearest_expiry}")

        logger.info("ATM CE: %s (token=%s)", ce["trading_symbol"], ce["token"])
        logger.info("ATM PE: %s (token=%s)", pe["trading_symbol"], pe["token"])

        return {"strike": atm_strike, "expiry": nearest_expiry, "ce": ce, "pe": pe}

    # ------------------------------------------------------------------
    # Order management
    # ------------------------------------------------------------------
    def place_order(self, exchange: str, instrument_id: str,
                    txn_type: str, qty: int, order_type: str = "market",
                    product: str = "INTRADAY", price: float = 0,
                    order_complexity: str = "Regular") -> dict:
        """
        Place an order.
        txn_type: 'buy' or 'sell'
        """
        url = config.BASE_URL + config.PLACE_ORDER_ENDPOINT
        payload = [{
            "exchange": exchange,
            "instrumentId": instrument_id,
            "transactionType": txn_type,
            "quantity": qty,
            "product": product,
            "orderComplexity": order_complexity,
            "orderType": order_type,
            "price": str(price),
            "validity": "day",
            "slTriggerPrice": "",
            "marketProtectionPercent": "",
            "targetLegPrice": "",
            "slLegPrice": "",
            "trailingSlAmount": "",
            "apiOrderSource": "",
            "algoId": "",
            "orderTag": "",
            "disclosedQuantity": "",
        }]
        logger.info("Placing order: %s %s %s qty=%d", txn_type, instrument_id, order_type, qty)
        resp = requests.post(url, headers=self.headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
        logger.info("Order response: %s", data)
        return data

    def get_positions(self) -> list[dict]:
        url = config.BASE_URL + config.POSITIONS_ENDPOINT
        resp = requests.get(url, headers=self.headers)
        resp.raise_for_status()
        return resp.json()

    def square_off(self, exchange: str, instrument_id: str, txn_type: str,
                   qty: int, product: str = "INTRADAY",
                   order_complexity: str = "Regular") -> dict:
        """
        Square off a position.
        txn_type should be opposite of the original: 'buy' to close a sell.
        """
        url = config.BASE_URL + config.SQUARE_OFF_ENDPOINT
        payload = [{
            "exchange": exchange,
            "instrumentId": instrument_id,
            "transactionType": txn_type,
            "quantity": qty,
            "product": product,
            "orderComplexity": order_complexity,
            "orderType": "market",
            "price": "0",
            "validity": "day",
            "slTriggerPrice": "",
            "marketProtectionPercent": "",
            "targetLegPrice": "",
            "slLegPrice": "",
            "trailingSlAmount": "",
            "apiOrderSource": "",
            "algoId": "",
            "orderTag": "",
            "disclosedQuantity": "",
        }]
        logger.info("Squaring off: %s %s qty=%d", txn_type, instrument_id, qty)
        resp = requests.post(url, headers=self.headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
        logger.info("Square off response: %s", data)
        return data

    def get_order_book(self) -> list[dict]:
        url = config.BASE_URL + config.ORDER_BOOK_ENDPOINT
        resp = requests.get(url, headers=self.headers)
        resp.raise_for_status()
        return resp.json()
