import os
import datetime
import pytz
import requests
import yfinance as yf
import pandas as pd

IST = pytz.timezone("Asia/Kolkata")
TELEGRAM_BOT_TOKEN = os.getenv("9206595079:AAHqcmM2rQbpRE-b-D6FZSHOhBmV_iQc0rU")
TELEGRAM_CHAT_ID = os.getenv("1109049909")

# Apni NSE watchlist yahan update kar sakte ho
WATCHLIST = [
    "RELIANCE.NS", "TCS.NS", "INFY.NS", "HDFCBANK.NS", "ICICIBANK.NS",
    "SBIN.NS", "LT.NS", "TATAMOTORS.NS", "GODREJCP.NS", "TRENT.NS",
    "BAJFINANCE.NS", "AXISBANK.NS", "SUNPHARMA.NS", "TITAN.NS", "MARUTI.NS"
]

def send_telegram_alert(message: str):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("Telegram credentials missing!")
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "parse_mode": "Markdown"
    }
    try:
        requests.post(url, json=payload, timeout=10)
    except Exception as e:
        print(f"Telegram error: {e}")

def check_orb_breakout(symbol: str):
    df = yf.download(symbol, period="1d", interval="5m", progress=False)
    if df is None or df.empty:
        return None

    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC").tz_convert(IST)
    else:
        df.index = df.index.tz_convert(IST)

    # First 15-Min ORB (9:15, 9:20, 9:25 candles)
    orb_df = df.between_time("09:15", "09:29")
    if len(orb_df) < 3:
        return None

    orb_high = float(orb_df["High"].max())
    orb_low = float(orb_df["Low"].min())

    # 9:30 AM ke baad ki candles
    post_orb = df.between_time("09:30", "12:30")
    if len(post_orb) < 2:
        return None

    # Last completed candle (-2) aur usse ek pehle wali (-3)
    curr = post_orb.iloc[-2]
    prev = post_orb.iloc[-3] if len(post_orb) >= 3 else orb_df.iloc[-1]

    curr_close = float(curr["Close"])
    prev_close = float(prev["Close"])
    candle_time = post_orb.index[-2].strftime("%H:%M")

    # Fresh LONG breakout: pichli close ORB High ke andar thi, nayi upar close hui
    if prev_close <= orb_high and curr_close > orb_high:
        entry = curr_close
        sl = min(float(curr["Low"]), float(prev["Low"]))
        risk = entry - sl
        if risk > 0:
            return {
                "symbol": symbol.replace(".NS", ""),
                "side": "LONG 🟢",
                "time": candle_time,
                "orb_level": orb_high,
                "entry": round(entry, 2),
                "sl": round(sl, 2),
                "target": round(entry + 1.5 * risk, 2),
                "risk_pct": round((risk / entry) * 100, 2)
            }

    # Fresh SHORT breakdown: pichli close ORB Low ke upar thi, nayi neeche close hui
    elif prev_close >= orb_low and curr_close < orb_low:
        entry = curr_close
        sl = max(float(curr["High"]), float(prev["High"]))
        risk = sl - entry
        if risk > 0:
            return {
                "symbol": symbol.replace(".NS", ""),
                "side": "SHORT 🔴",
                "time": candle_time,
                "orb_level": orb_low,
                "entry": round(entry, 2),
                "sl": round(sl, 2),
                "target": round(entry - 1.5 * risk, 2),
                "risk_pct": round((risk / entry) * 100, 2)
            }

    return None

def main():
    now_ist = datetime.datetime.now(IST)
    current_time = now_ist.time()

    # Sirf 9:35 AM se 12:30 PM IST ke beech hi run karega
    if not (datetime.time(9, 35) <= current_time <= datetime.time(12, 30)):
        print(f"Outside scan window ({now_ist.strftime('%H:%M')} IST). Skipping.")
        return

    print(f"Running 15m ORB Scan at {now_ist.strftime('%H:%M:%S')} IST...")
    for ticker in WATCHLIST:
        res = check_orb_breakout(ticker)
        if res:
            msg = (
                f"⚡ *15m ORB + 5m Breakout*\n\n"
                f"📌 *Stock:* `{res['symbol']}`\n"
                f"📊 *Side:* {res['side']}\n"
                f"🕒 *Candle:* {res['time']} IST\n"
                f"🎯 *ORB Level:* ₹{res['orb_level']:.2f}\n\n"
                f"💰 *Entry:* ₹{res['entry']}\n"
                f"🛑 *SL:* ₹{res['sl']} ({res['risk_pct']}%)\n"
                f"✅ *Target (1:1.5):* ₹{res['target']}"
            )
            send_telegram_alert(msg)
            print(f"Alert sent for {res['symbol']}")

if __name__ == "__main__":
    main()
