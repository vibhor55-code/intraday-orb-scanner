import io
import os
from datetime import datetime, timedelta
import pytz
import pandas as pd
import requests
import yfinance as yf

IST = pytz.timezone("Asia/Kolkata")
BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/csv,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Referer": "https://www.nseindia.com/",
}


def send_telegram(message):
    if not BOT_TOKEN or not CHAT_ID:
        print("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID.")
        print(message)
        return

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": CHAT_ID,
        "text": message,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    resp = requests.post(url, json=payload, timeout=15)
    resp.raise_for_status()
    print("Telegram notification sent successfully.")


def fetch_nifty500_symbols():
    url = "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv"
    resp = requests.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    df = pd.read_csv(io.StringIO(resp.text))
    df.columns = df.columns.str.strip()
    return set(df["Symbol"].astype(str).str.strip().tolist())


def fetch_latest_bhavcopy():
    """Fetches the most recent trading day's NSE Full Bhavcopy + Delivery CSV."""
    today_ist = datetime.now(IST).date()

    for days_back in range(1, 8):
        check_date = today_ist - timedelta(days=days_back)
        date_str = check_date.strftime("%d%m%Y")
        url = f"https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{date_str}.csv"
        try:
            resp = requests.get(url, headers=HEADERS, timeout=20)
            if resp.status_code == 200 and "SYMBOL" in resp.text[:300]:
                df = pd.read_csv(io.StringIO(resp.text))
                df.columns = df.columns.str.strip()
                return df, check_date.strftime("%d %b %Y")
        except requests.RequestException:
            continue

    raise RuntimeError("Could not fetch NSE Bhavcopy from the last 7 days.")


def get_dynamic_top5():
    """Filters Nifty 500 for Turnover >= 100 Cr and Delivery > 60%, returns Top 5."""
    nifty500 = fetch_nifty500_symbols()
    bhav, bhav_date = fetch_latest_bhavcopy()

    # Clean whitespace from string columns
    bhav["SYMBOL"] = bhav["SYMBOL"].astype(str).str.strip()
    bhav["SERIES"] = bhav["SERIES"].astype(str).str.strip()

    # Convert numeric columns safely
    for col in ["PREV_CLOSE", "CLOSE_PRICE", "TURNOVER_LACS", "DELIV_PER"]:
        bhav[col] = pd.to_numeric(bhav[col], errors="coerce")

    # Core filter: EQ series + Nifty 500 + Turnover >= 100 Cr (10,000 Lacs) + Delivery > 60%
    filtered = bhav[
        (bhav["SERIES"] == "EQ")
        & (bhav["SYMBOL"].isin(nifty500))
        & (bhav["TURNOVER_LACS"] >= 10000)
        & (bhav["DELIV_PER"] > 60.0)
    ].copy()

    if filtered.empty:
        return [], bhav_date

    # Prioritize green closes (institutional accumulation), then fall back if fewer than 5
    green = filtered[filtered["CLOSE_PRICE"] > filtered["PREV_CLOSE"]].sort_values(
        by="TURNOVER_LACS", ascending=False
    )

    if len(green) >= 5:
        top5 = green.head(5)
    else:
        rest = filtered[~filtered["SYMBOL"].isin(green["SYMBOL"])].sort_values(
            by="TURNOVER_LACS", ascending=False
        )
        top5 = pd.concat([green, rest]).head(5)

    stocks = []
    for _, row in top5.iterrows():
        stocks.append(
            {
                "symbol": f"{row['SYMBOL']}.NS",
                "name": row["SYMBOL"],
                "turnover_cr": row["TURNOVER_LACS"] / 100.0,
                "deliv_pct": row["DELIV_PER"],
            }
        )
    return stocks, bhav_date


def analyze_orb(stock):
    symbol = stock["symbol"]
    name = stock["name"]
    meta = f"Deliv: {stock['deliv_pct']:.1f}% | Turn: ₹{stock['turnover_cr']:.0f} Cr"

    try:
        df = yf.download(symbol, period="1d", interval="5m", progress=False, auto_adjust=False)
        if df.empty:
            return f"<b>{name}</b> ({meta})\n   No intraday data yet."

        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)

        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC").tz_convert(IST)
        else:
            df.index = df.index.tz_convert(IST)

        # 15-min Opening Range (09:15 to 09:29) and Post-ORB (09:30 onwards)
        orb_df = df.between_time("09:15", "09:29")
        post_orb = df.between_time("09:30", "15:25")

        if orb_df.empty or post_orb.empty:
            return f"<b>{name}</b> ({meta})\n   Waiting for 9:35 AM candle."

        orb_high = float(orb_df["High"].max())
        orb_low = float(orb_df["Low"].min())
        latest = post_orb.iloc[-1]
        close_price = float(latest["Close"])
        candle_time = post_orb.index[-1].strftime("%H:%M")

        if close_price > orb_high:
            sl = orb_low
            risk = max(close_price - sl, 0.05)
            target = close_price + (1.5 * risk)
            return (
                f"🟢 <b>{name} — BUY (LONG BREAKOUT)</b>\n"
                f"   {meta}\n"
                f"   Price ({candle_time}): ₹{close_price:.2f} | ORB High: ₹{orb_high:.2f}\n"
                f"   SL: ₹{sl:.2f} | Target (1:1.5): ₹{target:.2f}"
            )
        elif close_price < orb_low:
            sl = orb_high
            risk = max(sl - close_price, 0.05)
            target = close_price - (1.5 * risk)
            return (
                f"🔴 <b>{name} — SELL (SHORT BREAKDOWN)</b>\n"
                f"   {meta}\n"
                f"   Price ({candle_time}): ₹{close_price:.2f} | ORB Low: ₹{orb_low:.2f}\n"
                f"   SL: ₹{sl:.2f} | Target (1:1.5): ₹{target:.2f}"
            )
        else:
            return (
                f"⚪ <b>{name} — WAIT (INSIDE RANGE)</b>\n"
                f"   {meta}\n"
                f"   Price ({candle_time}): ₹{close_price:.2f} | Range: ₹{orb_low:.2f} – ₹{orb_high:.2f}"
            )

    except Exception as e:
        return f"⚠️ <b>{name}</b> ({meta})\n   Error: {e}"


def main():
    now_ist = datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST")

    try:
        top5, bhav_date = get_dynamic_top5()
    except Exception as e:
        send_telegram(
            f"⚠️ <b>ORB Scanner Notice ({now_ist})</b>\n"
            f"NSE Archive fetch failed: {e}\n"
            f"Run manually or check NSE Archive availability."
        )
        return

    if not top5:
        send_telegram(
            f"📊 <b>Auto Top 5 ORB Scanner</b>\n"
            f"🕒 {now_ist} (Bhavcopy: {bhav_date})\n\n"
            f"No Nifty 500 stocks met Turnover ≥ ₹100 Cr and Delivery > 60%."
        )
        return

    lines = [
        f"📊 <b>Auto Top 5 ORB Scanner (Nifty 500)</b>",
        f"🕒 {now_ist}",
        f"📁 Filter: EOD {bhav_date} | ≥₹100 Cr | >60% Deliv",
        "━━━━━━━━━━━━━━━━━━━━",
    ]

    for stock in top5:
        lines.append(analyze_orb(stock))
        lines.append("")

    lines.append("<i>Rule: 15m ORB (9:15–9:30) + 5m Close Breakout. Research only.</i>")
    send_telegram("\n".join(lines))


if __name__ == "__main__":
    main()
