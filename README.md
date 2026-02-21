# Nifty50 ATM Straddle VWAP Algo Trading Bot

Automated options trading bot using the Jainam Protrade API. Sells an ATM Nifty50 straddle when the combined straddle price crosses above VWAP and then comes back below it.

## Strategy

1. **9:20 AM** — Identify ATM strike (Nifty50 spot rounded to nearest 50) and the ATM CE + PE
2. **Track** combined straddle price (CE LTP + PE LTP) and compute running VWAP (TWAP approximation)
3. **Entry** — Straddle price goes above VWAP, then crosses back below → **SELL** straddle (1 lot = 75 qty each leg)
4. **Stoploss** — Combined MTM loss exceeds Rs 2000 → exit both legs
5. **EOD exit** — Square off at 3:15 PM
6. **No target** — Hold until stoploss or EOD

## Files

| File | Purpose |
|------|---------|
| `config.py` | API credentials (from `keys` file), URLs, endpoints, strategy parameters |
| `auth.py` | SSO browser flow, local HTTP callback server, SHA-256 checksum, JWT + WS session |
| `api.py` | Jainam API wrapper — contract master, ATM option lookup, orders, positions, square-off |
| `websocket_client.py` | WebSocket client for live tick data, heartbeat, LTP parsing |
| `strategy.py` | State machine: OBSERVING → WAITING_BELOW_VWAP → IN_POSITION → EXITED |
| `main.py` | Orchestrator — auth, setup, event loop |

## Setup

### macOS / Linux

```bash
# Create and activate venv
python3 -m venv venv
source venv/bin/activate

# Install dependencies
pip install requests websocket-client
```

### Windows

```cmd
# Create and activate venv
python -m venv venv
venv\Scripts\activate

# Install dependencies
pip install requests websocket-client
```

Ensure your `keys` file is in the project root:

```
API Code: <your_app_code>
Secretkey: <your_api_secret>
```

## Usage

```bash
# Paper trading (logs orders without executing)
python main.py --paper

# Paper trading with manual spot price
python main.py --paper --spot 24500

# Live trading
python main.py
```

## Parameters

| Parameter | Value |
|-----------|-------|
| Lot size | 75 |
| Stoploss | Rs 2000 (combined) |
| Entry time | 09:20 AM |
| EOD exit | 03:15 PM |
| Product | Intraday |
| Order type | Market |
| Exchange | NFO |
