from fastapi import FastAPI

import asyncio
import os
from contextlib import asynccontextmanager

from cupid_scanner import IntradayMomentumScanner, is_market_open, now_ist
from notification import send_notification

TICKER = os.getenv("SCANNER_TICKER", "CUPID.NS")
CAPITAL = float(os.getenv("SCANNER_CAPITAL", "50000.0"))
POLL_INTERVAL_SEC = int(os.getenv("POLL_INTERVAL_SEC", "60"))

scanner = IntradayMomentumScanner(ticker=TICKER, capital=CAPITAL)
market_active_session = False

async def scanner_background_loop():
  """Runs continuously: active during NSE hours, idle when market is closed."""
  global market_active_session
  while True:
    try:
      if is_market_open():
        if not market_active_session:
          market_active_session = True
          msg = f"NSE Market Opened — Auto-starting {scanner.ticker} scanner."
          print(f"🚀 {msg}")
          send_notification(msg)

        await asyncio.to_thread(scanner.evaluate)
      else:
        if market_active_session:
          market_active_session = False
          scanner.reset_position()
          msg = (
              f"NSE Market Closed — {scanner.ticker} scanner paused until next"
              " session."
          )
          print(f"🛑 {msg}")
          send_notification(msg)

      await asyncio.sleep(POLL_INTERVAL_SEC)
    except asyncio.CancelledError:
      break
    except Exception as e:
      print(f"⚠️ Background loop error: {e}")
      await asyncio.sleep(POLL_INTERVAL_SEC)


@asynccontextmanager
async def lifespan(app: FastAPI):
  task = asyncio.create_task(scanner_background_loop())
  yield
  task.cancel()


app = FastAPI(
  title="CUPID Intraday Scanner API", 
  lifespan=lifespan
  )

@app.get("/")
@app.get("/health")
def health_check():
  return {
      "status": "running",
      "ticker": scanner.ticker,
      "market_open": is_market_open(),
      "time_ist": now_ist().strftime("%Y-%m-%d %H:%M:%S IST"),
  }

@app.get("/status")
def get_scanner_status():
  return {
      "market_open": is_market_open(),
      "scanner": scanner.last_status,
  }
