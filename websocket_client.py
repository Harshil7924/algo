import hashlib
import json
import logging
import ssl
import threading
import time

import websocket

import config

logger = logging.getLogger(__name__)


class MarketDataWS:
    """
    WebSocket client for Jainam Protrade live tick data.

    Usage:
        ws = MarketDataWS(user_id, user_session, act_id)
        ws.on_tick = my_callback  # receives (token, ltp) per tick
        ws.connect()
        ws.subscribe(["NFO|12345", "NFO|12346"])
    """

    def __init__(self, user_id: str, user_session: str, act_id: str):
        self.user_id = user_id
        self.user_session = user_session
        self.act_id = act_id
        self.on_tick = None  # callback: (token: str, ltp: float) -> None
        self._ws = None
        self._connected = threading.Event()
        self._heartbeat_thread = None
        self._stop = False

    def _session_hash(self) -> str:
        """Double SHA-256 hash of session token required for susertoken."""
        first = hashlib.sha256(self.user_session.encode()).hexdigest()
        return hashlib.sha256(first.encode()).hexdigest()

    def connect(self):
        """Connect to the WebSocket in a background thread."""
        self._stop = False
        self._connected.clear()
        ws_uid = self.user_id if self.user_id.endswith("_API") else f"{self.user_id}_API"

        def _on_open(ws):
            logger.info("WebSocket connected, sending auth...")
            auth_msg = json.dumps({
                "t": "c",
                "uid": ws_uid,
                "actid": ws_uid,
                "susertoken": self._session_hash(),
                "source": "API",
            })
            ws.send(auth_msg)

        def _on_message(ws, message):
            try:
                data = json.loads(message)
            except json.JSONDecodeError:
                logger.warning("Non-JSON message: %s", message[:200])
                return

            msg_type = data.get("t")

            if msg_type == "cf":
                # Successful connection
                logger.info("WS auth OK")
                self._connected.set()
                self._start_heartbeat()
            elif msg_type == "ck":
                # Connection acknowledgement
                status = str(data.get("s", ""))
                if status.upper() == "OK":
                    logger.info("WS auth OK (ck)")
                    self._connected.set()
                    self._start_heartbeat()
                else:
                    logger.error("WS auth failed: %s", data)

            elif msg_type in ("tf", "tk"):
                # Tick feed / touchline
                token = data.get("tk", "")
                ltp_str = data.get("lp")
                if ltp_str and self.on_tick:
                    try:
                        ltp = float(ltp_str)
                        self.on_tick(token, ltp)
                    except (ValueError, TypeError):
                        pass

            elif msg_type == "hb":
                logger.debug("Heartbeat ack")

        def _on_error(ws, error):
            logger.error("WebSocket error: %s", error)

        def _on_close(ws, close_code, close_msg):
            logger.info("WebSocket closed: code=%s msg=%s", close_code, close_msg)
            self._connected.clear()

        self._ws = websocket.WebSocketApp(
            config.WS_URL,
            on_open=_on_open,
            on_message=_on_message,
            on_error=_on_error,
            on_close=_on_close,
        )

        # ws.jainam.in has incomplete cert chain (missing intermediate CA), skip verification
        sslopt = {"cert_reqs": ssl.CERT_NONE}
        thread = threading.Thread(target=self._ws.run_forever, kwargs={"sslopt": sslopt}, daemon=True)
        thread.start()

        # Wait for auth ack
        if not self._connected.wait(timeout=15):
            raise RuntimeError("WebSocket connection/auth timed out")

        logger.info("WebSocket ready")

    def _start_heartbeat(self):
        def _hb():
            while not self._stop and self._connected.is_set():
                time.sleep(50)
                if self._ws and self._connected.is_set():
                    try:
                        self._ws.send(json.dumps({"k": "", "t": "h"}))
                        logger.debug("Heartbeat sent")
                    except Exception:
                        break

        self._heartbeat_thread = threading.Thread(target=_hb, daemon=True)
        self._heartbeat_thread.start()

    def subscribe(self, tokens: list[str]):
        """
        Subscribe to tick data for given tokens.
        tokens: list of "EXCHANGE|TOKEN" e.g. ["NFO|12345"]
        """
        if not self._connected.is_set():
            raise RuntimeError("WebSocket not connected")

        msg = json.dumps({
            "t": "t",
            "k": "#".join(tokens),
        })
        logger.info("Subscribing to: %s", tokens)
        self._ws.send(msg)

    def close(self):
        self._stop = True
        if self._ws:
            self._ws.close()
        self._connected.clear()
