import hashlib
import json
import logging
import threading
import webbrowser
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

import requests

import config

logger = logging.getLogger(__name__)


def _compute_checksum(user_id: str, auth_code: str, api_secret: str) -> str:
    raw = user_id + auth_code + api_secret
    return hashlib.sha256(raw.encode()).hexdigest()


def _get_user_details(user_id: str, auth_code: str, checksum: str) -> dict:
    url = config.BASE_URL + config.SSO_ENDPOINT
    payload = {
        "checkSum": checksum,
    }
    resp = requests.post(url, json=payload)
    resp.raise_for_status()
    data = resp.json()
    logger.info("SSO login response status: %s", data.get("status"))
    if data.get("status") != "Ok":
        raise RuntimeError(f"SSO login failed: {data}")
    return data


def _create_ws_session(user_id: str, user_session: str):
    # Follow documentation exactly:
    # POST /api/client-rest/profile/createWsSess
    # body: {source, userId, token}
    # header: Authorization: <raw JWT>
    url = f"{config.BASE_URL}/api/client-rest/profile/createWsSess"
    payload = {"source": "API", "userId": user_id, "token": user_session}
    headers = {"Authorization": user_session}
    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=10)
        logger.info("WS session create: %s %s", resp.status_code, resp.text[:200])
        if resp.status_code != 200:
            logger.warning("Could not create WS session — WS connection will likely fail")
            return None
        data = resp.json()
        logger.info("WS session created: %s", data.get("status"))
        return data
    except Exception as e:
        logger.warning("Could not create WS session — WS connection will likely fail (%s)", e)
        return None


def _wait_for_callback():
    """Start a local HTTP server and wait for the SSO redirect callback."""
    result = {}
    received = threading.Event()

    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urlparse(self.path)
            params = parse_qs(parsed.query)
            result["authCode"] = params.get("authCode", [None])[0]
            result["userId"] = params.get("userId", [None])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(
                b"<html><body><h2>Login successful!</h2>"
                b"<p>You can close this tab and return to the terminal.</p>"
                b"</body></html>"
            )
            received.set()

        def log_message(self, format, *args):
            logger.debug(format, *args)

    server = HTTPServer(("localhost", config.AUTH_REDIRECT_PORT), CallbackHandler)
    server_thread = threading.Thread(target=server.serve_forever)
    server_thread.daemon = True
    server_thread.start()

    logger.info("Listening for callback on http://localhost:%d", config.AUTH_REDIRECT_PORT)
    received.wait()
    server.shutdown()

    return result.get("authCode"), result.get("userId")


def authenticate():
    """
    Run the full SSO auth flow:
    1. Start local server to capture redirect
    2. Open browser to Jainam SSO page
    3. User logs in and gets redirected automatically
    4. Exchange authCode for userSession (JWT)
    5. Create WebSocket session
    Returns dict with user_id, user_session, ws_session info.
    """
    login_url = f"{config.BASE_URL}/?appcode={config.APP_CODE}"

    logger.info("Opening browser for SSO login...")
    print(f"\nOpening browser: {login_url}")
    print("Waiting for login callback...")

    auth_code, user_id = None, None
    callback_error = []
    callback_done = threading.Event()

    def listen():
        nonlocal auth_code, user_id
        try:
            auth_code, user_id = _wait_for_callback()
        except Exception as e:
            callback_error.append(e)
        callback_done.set()

    listener = threading.Thread(target=listen)
    listener.start()

    webbrowser.open(login_url)
    callback_done.wait()

    if callback_error:
        raise callback_error[0]

    if not auth_code or not user_id:
        raise RuntimeError("Could not find authCode/userId in redirect callback")

    logger.info("Received auth callback: userId=%s", user_id)

    # Compute checksum and get session
    checksum = _compute_checksum(user_id, auth_code, config.API_SECRET)
    sso_data = _get_user_details(user_id, auth_code, checksum)

    # Token is in result[0]["accessToken"], clientId in result[0]["clientId"]
    result = sso_data.get("result", [])
    if not result or "accessToken" not in result[0]:
        raise RuntimeError(f"No accessToken in SSO response: {sso_data}")

    sso_result = result[0]
    user_session = sso_result["accessToken"]
    client_id = sso_result.get("clientId", user_id)

    # Create WebSocket session and capture the susertoken
    ws_data = _create_ws_session(user_id, user_session)
    susertoken = None
    if ws_data and isinstance(ws_data, dict):
        susertoken = ws_data.get("susertoken") or ws_data.get("sUserToken")
        logger.info("Got susertoken from WS session: %s", "yes" if susertoken else "no")

    if not susertoken:
        logger.warning("No susertoken from createWsSess — WS auth will likely fail")

    return {
        # Keep both callback userId and clientId; brokers may require either for WS.
        "ws_user_id": user_id,
        "user_id": user_id,
        "user_session": user_session,
        "susertoken": susertoken,
        "act_id": user_id,
        "client_id": client_id,
    }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    session = authenticate()
    print(json.dumps({k: v for k, v in session.items()}, indent=2, default=str))
