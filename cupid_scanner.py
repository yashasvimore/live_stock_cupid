import datetime
import time

import pandas as pd
import pytz
import yfinance as yf

from notification import send_notification

IST = pytz.timezone("Asia/Kolkata")


def now_ist() -> datetime.datetime:
  return datetime.datetime.now(IST)


def is_market_open() -> bool:
  """Returns True during NSE market hours (Mon-Fri, 09:15 to 15:30 IST)."""
  now = now_ist()
  if now.weekday() >= 5:
    return False
  start = now.replace(hour=9, minute=15, second=0, microsecond=0)
  end = now.replace(hour=15, minute=30, second=0, microsecond=0)
  return start <= now <= end


def is_square_off_time() -> bool:
  """Returns True at or after 15:15 IST (MIS intraday auto square-off)."""
  now = now_ist()
  return (now.hour == 15 and now.minute >= 15) or now.hour > 15


def can_enter_new_trade() -> bool:
  """Blocks new entries after 14:45 IST (avoids late-day & post-square-off buys)."""
  now = now_ist()
  cutoff = now.replace(hour=14, minute=45, second=0, microsecond=0)
  return is_market_open() and now < cutoff


def calculate_wilder_rsi(data: pd.Series, window: int = 14) -> pd.Series:
  delta = data.diff()
  gain = delta.clip(lower=0)
  loss = -delta.clip(upper=0)
  avg_gain = gain.ewm(alpha=1 / window, min_periods=window, adjust=False).mean()
  avg_loss = loss.ewm(alpha=1 / window, min_periods=window, adjust=False).mean()
  rs = avg_gain / avg_loss
  return 100 - (100 / (1 + rs))


def calculate_atr(df: pd.DataFrame, window: int = 14) -> pd.Series:
  high_low = df["High"] - df["Low"]
  high_close = (df["High"] - df["Close"].shift(1)).abs()
  low_close = (df["Low"] - df["Close"].shift(1)).abs()
  tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
  return tr.ewm(alpha=1 / window, min_periods=window, adjust=False).mean()


class IntradayMomentumScanner:

  def __init__(self, ticker: str = "CUPID.NS", capital: float = 50_000.0):
    self.ticker = ticker
    self.capital = capital
    self.in_position = False
    self.partial_booked = False
    self.entry_price = 0.0
    self.shares = 0
    self.highest_close = 0.0
    self.stop_loss = 0.0
    self.last_processed_bar = None
    self.last_status: dict = {
        "ticker": ticker,
        "state": "INITIALIZED",
        "last_poll_ist": None,
    }

  def fetch_5m_data(self) -> pd.DataFrame:
    df = pd.DataFrame()
    for _ in range(3):
      df = yf.Ticker(self.ticker).history(
          period="5d", interval="5m", auto_adjust=True
      )
      if not df.empty:
        break
      time.sleep(3)

    if df.empty:
      return df

    if isinstance(df.columns, pd.MultiIndex):
      df.columns = df.columns.get_level_values(0)

    df = df.dropna(subset=["Open", "High", "Low", "Close", "Volume"]).copy()

    if df.index.tz is None:
      df.index = df.index.tz_localize("UTC").tz_convert(IST)
    else:
      df.index = df.index.tz_convert(IST)

    df["Vol_MA_20"] = df["Volume"].rolling(window=20).mean()
    df["High_1hr"] = df["High"].shift(1).rolling(window=12).max()
    df["EMA_20"] = df["Close"].ewm(span=20, adjust=False).mean()
    df["EMA_50"] = df["Close"].ewm(span=50, adjust=False).mean()
    df["RSI_14"] = calculate_wilder_rsi(df["Close"], window=14)
    df["ATR_14"] = calculate_atr(df, window=14)
    df["Return_1hr"] = df["Close"].pct_change(periods=12) * 100

    df["Date"] = df.index.date
    df["TP"] = (df["High"] + df["Low"] + df["Close"]) / 3
    df["TP_Vol"] = df["TP"] * df["Volume"]
    df["VWAP"] = df.groupby("Date")["TP_Vol"].cumsum() / df.groupby("Date")[
        "Volume"
    ].cumsum()

    return df

  def evaluate(self):
    df = self.fetch_5m_data()
    if len(df) < 55:
      print(f"[{self.ticker}] Waiting for sufficient 5m bars...")
      return

    bar = df.iloc[-2]
    bar_ts = df.index[-2]
    live_ltp = float(df["Close"].iloc[-1])
    live_ts = df.index[-1].strftime("%H:%M:%S")

    breakout_buy = (
        (bar["Volume"] > 2.5 * bar["Vol_MA_20"])
        and (bar["Close"] > bar["High_1hr"])
        and (bar["Close"] > bar["VWAP"])
        and (bar["RSI_14"] < 75)
    )

    pullback_buy = (
        (bar["Close"] > bar["EMA_50"])
        and (bar["Close"] > bar["VWAP"])
        and (bar["Low"] <= bar["EMA_20"])
        and (bar["Close"] > bar["EMA_20"])
        and (bar["Close"] > bar["Open"])
        and (bar["RSI_14"] < 70)
    )

    overbought_warning = (bar["RSI_14"] > 75) and (bar["Return_1hr"] > 2.5)
    status = "IN POSITION" if self.in_position else "FLAT"

    self.last_status = {
        "ticker": self.ticker,
        "state": status,
        "last_poll_ist": now_ist().strftime("%Y-%m-%d %H:%M:%S IST"),
        "ltp": round(live_ltp, 2),
        "vwap": round(float(bar["VWAP"]), 2),
        "ema_20": round(float(bar["EMA_20"]), 2),
        "ema_50": round(float(bar["EMA_50"]), 2),
        "rsi_14": round(float(bar["RSI_14"]), 1),
        "atr_14": round(float(bar["ATR_14"]), 2),
        "entry_price": round(self.entry_price, 2),
        "stop_loss": round(self.stop_loss, 2),
        "shares": self.shares,
    }

    print(
        f"[{live_ts}] {self.ticker} | LTP: ₹{live_ltp:.2f} | "
        f"VWAP: ₹{bar['VWAP']:.2f} | 20EMA: ₹{bar['EMA_20']:.2f} | "
        f"50EMA: ₹{bar['EMA_50']:.2f} | RSI: {bar['RSI_14']:.1f} | "
        f"ATR: ₹{bar['ATR_14']:.2f} | Status: {status}"
    )

    # --- 1. LIVE STOP-LOSS & SQUARE-OFF CHECK ---
    if self.in_position:
      if is_market_open() and is_square_off_time():
        pnl_pct = ((live_ltp - self.entry_price) / self.entry_price) * 100
        msg = (
            f"{self.ticker} - SQUARE-OFF 15:15 @ ₹{live_ltp:.2f} | P&L:"
            f" {pnl_pct:+.2f}%"
        )
        print(f"⏰ {msg}")
        send_notification(msg)
        self.reset_position()
        return

      if live_ltp <= self.stop_loss:
        pnl_pct = ((live_ltp - self.entry_price) / self.entry_price) * 100
        msg = (
            f"{self.ticker} - EXIT (ATR STOP) @ ₹{live_ltp:.2f} | P&L:"
            f" {pnl_pct:+.2f}%"
        )
        print(f"🔴 {msg}")
        send_notification(msg)
        self.reset_position()
        return

    # --- 2. COMPLETED-CANDLE SIGNAL LOGIC ---
    if self.last_processed_bar == bar_ts:
      return
    self.last_processed_bar = bar_ts

    if (
        not self.in_position
        and can_enter_new_trade()
        and (breakout_buy or pullback_buy)
    ):
      entry_type = "BREAKOUT" if breakout_buy else "PULLBACK"
      self.in_position = True
      self.partial_booked = False
      self.entry_price = live_ltp
      self.shares = int(self.capital // live_ltp)
      self.highest_close = float(bar["Close"])
      self.stop_loss = live_ltp - (1.5 * float(bar["ATR_14"]))

      msg = (
          f"{self.ticker} - LIVE BUY - {entry_type} @ ₹{live_ltp:.2f} | Qty:"
          f" {self.shares} | Initial SL: ₹{self.stop_loss:.2f}"
      )
      print(f"🟢 {msg}")
      send_notification(msg)

    elif self.in_position:
      if (
          overbought_warning
          and not self.partial_booked
          and live_ltp > self.entry_price
      ):
        sell_qty = self.shares // 2
        self.shares -= sell_qty
        self.partial_booked = True
        gain_pct = ((live_ltp - self.entry_price) / self.entry_price) * 100
        msg = (
            f"{self.ticker} - PARTIAL 50% BOOK: Sell {sell_qty} qty @"
            f" ₹{live_ltp:.2f} (+{gain_pct:.2f}%) | Remaining: {self.shares}"
        )
        print(f"💰 {msg}")
        send_notification(msg)

      if bar["Close"] > self.highest_close:
        self.highest_close = float(bar["Close"])
      new_sl = self.highest_close - (2.0 * float(bar["ATR_14"]))
      if new_sl > self.stop_loss:
        self.stop_loss = new_sl
        msg = f"{self.ticker} - TRAILING SL UPDATED: New SL -> ₹{self.stop_loss:.2f}"
        print(f"🔼 {msg}")
        send_notification(msg)

  def reset_position(self):
    self.in_position = False
    self.partial_booked = False
    self.entry_price = 0.0
    self.shares = 0
    self.highest_close = 0.0
    self.stop_loss = 0.0


if __name__ == "__main__":
  scanner = IntradayMomentumScanner(ticker="CUPID.NS", capital=50_000.0)
  print("Starting standalone 5m Intraday Momentum Scanner for CUPID.NS...\n")
  while True:
    try:
      scanner.evaluate()
    except Exception as e:
      print(f"⚠️ Error during poll: {e}")

    if not is_market_open():
      print("\nNSE market is currently closed. Printed latest 5m bar status.")
      break
    time.sleep(60)
