import os

# --- API Credentials (read from `keys` file) ---
KEYS_FILE = os.path.join(os.path.dirname(__file__), "keys")

def _load_keys():
    with open(KEYS_FILE) as f:
        lines = [l.strip() for l in f.readlines() if l.strip()]
    keys = {}
    for line in lines:
        key, _, value = line.partition(":")
        keys[key.strip()] = value.strip()
    return keys

_keys = _load_keys()
APP_CODE = _keys["API Code"]
API_SECRET = _keys["Secretkey"]

# --- URLs ---
BASE_URL = "https://protrade.jainam.in"
WS_URL = "wss://ws.jainam.in/NorenWSTP/"
CONTRACT_MASTER_URL = f"{BASE_URL}/contract/json/nfo"

# --- Auth endpoints ---
SSO_ENDPOINT = "/omt/api-order-rest/v1/vendor/getUserDetails"
WS_SESSION_ENDPOINT = "/api/client-rest/profile/createWsSess"

# --- Order endpoints ---
PLACE_ORDER_ENDPOINT = "/omt/api-order-rest/v1/orders/placeorder"
POSITIONS_ENDPOINT = "/omt/api-order-rest/v1/positions"
SQUARE_OFF_ENDPOINT = "/omt/api-order-rest/v1/orders/positions/sqroff"
ORDER_BOOK_ENDPOINT = "/omt/api-order-rest/v1/orders/book"

# --- Strategy parameters ---
LOT_SIZE = 65  # Nifty lot size (updated from contract master)
STOPLOSS = 2000  # Rs combined P&L
ENTRY_TIME = "09:20"
EXIT_TIME = "15:15"
EXCHANGE = "NFO"
INDEX_NAME = "Nifty 50"
STRIKE_INTERVAL = 50  # Nifty strikes are multiples of 50
PRODUCT = "INTRADAY"
ORDER_TYPE = "market"
ORDER_COMPLEXITY = "Regular"

# --- Local auth server ---
AUTH_REDIRECT_PORT = 8765
