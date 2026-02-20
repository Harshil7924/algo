import enum
import logging
import time
from datetime import datetime

import config
from api import JainamAPI

logger = logging.getLogger(__name__)


class State(enum.Enum):
    WAITING_FOR_SETUP = "WAITING_FOR_SETUP"
    OBSERVING = "OBSERVING"
    WAITING_ABOVE_VWAP = "WAITING_ABOVE_VWAP"
    WAITING_BELOW_VWAP = "WAITING_BELOW_VWAP"
    IN_POSITION = "IN_POSITION"
    EXITED = "EXITED"


class StraddleStrategy:
    """
    ATM Straddle sell on VWAP crossover.

    State flow:
        WAITING_FOR_SETUP → OBSERVING → WAITING_ABOVE_VWAP → WAITING_BELOW_VWAP → IN_POSITION → EXITED

    Once in OBSERVING:
        - If straddle price > VWAP → move to WAITING_BELOW_VWAP
        - If straddle price < VWAP → stay in OBSERVING (price hasn't gone above yet)
    WAITING_BELOW_VWAP:
        - If straddle price < VWAP → SELL entry, move to IN_POSITION
        - If straddle price > VWAP → stay waiting
    IN_POSITION:
        - Check MTM loss > stoploss → exit
        - Check EOD → exit
    """

    def __init__(self, api: JainamAPI, ce_contract: dict, pe_contract: dict):
        self.api = api
        self.ce_contract = ce_contract
        self.pe_contract = pe_contract

        self.state = State.WAITING_FOR_SETUP
        self.ce_ltp = 0.0
        self.pe_ltp = 0.0

        # VWAP tracking (TWAP approximation since volume may be unavailable)
        self._cum_price = 0.0
        self._cum_weight = 0.0
        self.vwap = 0.0
        self._tick_count = 0

        # Entry price for P&L tracking
        self.entry_straddle_price = 0.0

        # Flags
        self._entry_placed = False
        self._exit_placed = False

    @property
    def straddle_price(self) -> float:
        return self.ce_ltp + self.pe_ltp

    def start(self):
        """Transition from WAITING_FOR_SETUP to OBSERVING."""
        logger.info("Strategy started — entering OBSERVING state")
        self.state = State.OBSERVING

    def on_tick(self, token: str, ltp: float):
        """Called on every tick update from the WebSocket."""
        ce_token = self.ce_contract["token"]
        pe_token = self.pe_contract["token"]

        if token == ce_token:
            self.ce_ltp = ltp
        elif token == pe_token:
            self.pe_ltp = ltp
        else:
            return

        # Need both legs to have a price
        if self.ce_ltp == 0 or self.pe_ltp == 0:
            return

        price = self.straddle_price
        self._update_vwap(price)

        if self.state == State.OBSERVING:
            self._handle_observing(price)
        elif self.state == State.WAITING_BELOW_VWAP:
            self._handle_waiting_below(price)
        elif self.state == State.IN_POSITION:
            self._handle_in_position(price)

    def _update_vwap(self, price: float):
        """
        Update VWAP using time-weighted average (TWAP).
        Each tick gets equal weight (approximates VWAP when volume is unavailable).
        """
        self._tick_count += 1
        self._cum_price += price
        self._cum_weight += 1
        self.vwap = self._cum_price / self._cum_weight

    def _handle_observing(self, price: float):
        if self._tick_count < 3:
            # Need a few ticks before VWAP is meaningful
            return

        if price > self.vwap:
            logger.info("Straddle (%.2f) went ABOVE VWAP (%.2f) → waiting for cross below",
                        price, self.vwap)
            self.state = State.WAITING_BELOW_VWAP

    def _handle_waiting_below(self, price: float):
        if price < self.vwap:
            logger.info("Straddle (%.2f) crossed BELOW VWAP (%.2f) → SELL ENTRY",
                        price, self.vwap)
            self._enter_position()

    def _enter_position(self):
        if self._entry_placed:
            return

        self.entry_straddle_price = self.straddle_price
        logger.info("Entry straddle price: %.2f (CE=%.2f, PE=%.2f)",
                    self.entry_straddle_price, self.ce_ltp, self.pe_ltp)

        # Sell CE
        self.api.place_order(
            exchange=config.EXCHANGE,
            instrument_id=self.ce_contract["token"],
            txn_type="sell",
            qty=config.LOT_SIZE,
            order_type=config.ORDER_TYPE,
            product=config.PRODUCT,
        )

        # Sell PE
        self.api.place_order(
            exchange=config.EXCHANGE,
            instrument_id=self.pe_contract["token"],
            txn_type="sell",
            qty=config.LOT_SIZE,
            order_type=config.ORDER_TYPE,
            product=config.PRODUCT,
        )

        self._entry_placed = True
        self.state = State.IN_POSITION
        logger.info("Both legs sold — IN_POSITION")

    def _handle_in_position(self, price: float):
        # MTM P&L: we sold at entry_straddle_price, current price is `price`
        # Profit = (entry - current) * lot_size  (since we sold)
        # Loss = (current - entry) * lot_size
        mtm_pnl = (self.entry_straddle_price - price) * config.LOT_SIZE

        if mtm_pnl < -config.STOPLOSS:
            logger.warning("STOPLOSS hit! MTM P&L = Rs %.2f (threshold = -Rs %d)",
                           mtm_pnl, config.STOPLOSS)
            self._exit_position("STOPLOSS")

    def check_eod_exit(self):
        """Check if it's past EOD exit time and exit if needed."""
        if self.state != State.IN_POSITION:
            return

        now = datetime.now()
        exit_h, exit_m = map(int, config.EXIT_TIME.split(":"))
        if now.hour > exit_h or (now.hour == exit_h and now.minute >= exit_m):
            logger.info("EOD exit time reached (%s)", config.EXIT_TIME)
            self._exit_position("EOD")

    def _exit_position(self, reason: str):
        if self._exit_placed:
            return

        logger.info("Exiting position — reason: %s", reason)

        # Buy back CE (close short)
        self.api.square_off(
            exchange=config.EXCHANGE,
            instrument_id=self.ce_contract["token"],
            txn_type="buy",
            qty=config.LOT_SIZE,
            product=config.PRODUCT,
        )

        # Buy back PE (close short)
        self.api.square_off(
            exchange=config.EXCHANGE,
            instrument_id=self.pe_contract["token"],
            txn_type="buy",
            qty=config.LOT_SIZE,
            product=config.PRODUCT,
        )

        self._exit_placed = True
        self.state = State.EXITED

        final_pnl = (self.entry_straddle_price - self.straddle_price) * config.LOT_SIZE
        logger.info("Position exited. Final MTM P&L ≈ Rs %.2f", final_pnl)
