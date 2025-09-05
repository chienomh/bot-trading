import os, json, time
import pandas as pd, ta
import schedule
from binance.client import Client
from dotenv import load_dotenv
from datetime import datetime, timezone
import requests
from ta.momentum import RSIIndicator
from ta.trend import MACD
from ta.volatility import BollingerBands
from decimal import Decimal, ROUND_DOWN

load_dotenv()
api_key = os.getenv("BINANCE_API_KEY")
api_secret = os.getenv("BINANCE_API_SECRET")
client = Client(api_key, api_secret, {"timeout": 20})

try:
    account = client.get_account()
    print("✅ Kết nối API OK")
except Exception as e:
    print("❌ Lỗi API:", e)

symbols = ['ETHUSDT', 'ETHFIUSDT']
profit_target_usd = float(os.getenv("TAKE_PROFIT_USD", 4))
loss_limit_usd = float(os.getenv("STOP_LOSS_USD", 4))

def load_state(symbol):
    try:
        with open(f"{symbol}.json", "r") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"entry_price": 0, "position_open": False, "time": ""}

def save_state(symbol, state):
    with open(f"{symbol}.json", "w") as f:
        json.dump(state, f)

def get_recent_data(symbol, interval='1m', limit=100):
    bars = client.get_historical_klines(symbol, interval, limit=limit)
    df = pd.DataFrame(bars, columns=[
        'open_time','Open','High','Low','Close','Volume',
        'close_time','qav','num_trades','taker_bv','taker_qv','ignore'])
    df['Close'] = df['Close'].astype(float)
    return df

def get_current_price(symbol):
    ticker = client.get_symbol_ticker(symbol=symbol)
    return float(ticker['price'])

def send_telegram(message: str):
    token = os.getenv("TELEGRAM_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {"chat_id": chat_id, "text": message}
    try:
        requests.post(url, data=payload)
    except Exception as e:
        print("Lỗi gửi Telegram:", e)

def round_step_size(quantity, step_size):
    step_size = Decimal(step_size)
    quantity = Decimal(quantity)
    precision = step_size.as_tuple().exponent * -1
    return float(quantity.quantize(step_size, rounding=ROUND_DOWN))

def get_quantity_by_usdt(symbol: str, usdt_amount: float):
    price = float(client.get_symbol_ticker(symbol=symbol)["price"])
    raw_quantity = usdt_amount / price
    info = client.get_symbol_info(symbol)
    lot_size = next(f for f in info["filters"] if f["filterType"] == "LOT_SIZE")
    step_size = lot_size["stepSize"]
    return round_step_size(raw_quantity, step_size)

def trade(symbol):
    try:
        state = load_state(symbol)
        df = get_recent_data(symbol)
        close = df['Close']
        rsi = RSIIndicator(close=close, window=14)
        df['RSI'] = rsi.rsi()
        macd = MACD(close=close)
        df['MACD'] = macd.macd()
        df['MACD_signal'] = macd.macd_signal()
        bb = BollingerBands(close=close)
        df['bb_upper'] = bb.bollinger_hband()
        df['bb_lower'] = bb.bollinger_lband()
        current_price = close.iloc[-1]

        if not state['position_open']:
            if (current_price <= df['bb_lower'].iloc[-1] * 1.01):
                usdt_amount = 40
                current_price = get_current_price(symbol)
                quantity = get_quantity_by_usdt(symbol, usdt_amount)
                client.order_market_buy(symbol=symbol, quantity=quantity)
                state['entry_price'] = current_price
                state['position_open'] = True
                state['quantity'] = quantity
                state['time'] = datetime.now(timezone.utc).isoformat()
                print(f"{symbol}: BUY @ {current_price}")
                send_telegram(f"{symbol}: BUY @ {current_price}")
        else:
            entry = state['entry_price']
            quantity = state['quantity']
            profit = (current_price - entry) * quantity
            if profit >= profit_target_usd:
                quantity = get_quantity_by_usdt(symbol, quantity * current_price)
                client.order_market_sell(symbol=symbol, quantity=quantity)
                state['position_open'] = False
                state['quantity'] = 0
                print(f"{symbol}: SELL (take profit ${profit:.2f}) @ {current_price}")
                send_telegram(f"{symbol}: SELL (take profit ${profit:.2f}) @ {current_price}")
            elif profit <= -loss_limit_usd:
                quantity = get_quantity_by_usdt(symbol, quantity * current_price)
                client.order_market_sell(symbol=symbol, quantity=quantity)
                state['position_open'] = False
                state['quantity'] = 0
                print(f"{symbol}: SELL (stop loss ${profit:.2f}) @ {current_price}")
                send_telegram(f"{symbol}: SELL (stop loss ${profit:.2f}) @ {current_price}")

        save_state(symbol, state)
    except Exception as e:
        print(f"Lỗi trong trade {symbol}: {e}")
        import traceback
        traceback.print_exc()

for sym in symbols:
    schedule.every(2).minutes.do(trade, symbol=sym)

print("Bot chạy... Nhấn Ctrl+C để dừng.")
while True:
    try:
        schedule.run_pending()
    except Exception as e:
        print(f"Exception in scheduled job: {e}")
        import traceback
        traceback.print_exc()
    time.sleep(1)
