import time
import json
import logging
import urllib.request
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, Optional, List

logger = logging.getLogger("MarketData")

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

def get_live_price(ticker: str) -> float:
    ticker = ticker.upper()
    now_ts = int(time.time())
    start_daily = now_ts - (15 * 86400)
    url = f"https://services.entrade.com.vn/chart-api/v2/ohlcs/stock?from={start_daily}&to={now_ts}&symbol={ticker}&resolution=1D"
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=6) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            if data and "c" in data and len(data["c"]) > 0:
                raw_c = float(data["c"][-1])
                return (raw_c * 1000) if raw_c < 1000 else raw_c
    except Exception as e:
        logger.warning(f"Lỗi lấy giá {ticker}: {e}")
    return 0.0

def get_intraday_data(ticker: str) -> Optional[Dict[str, Any]]:
    ticker = ticker.upper()
    now_ts = int(time.time())
    past_intraday = now_ts - (4 * 3600)
    past_daily = now_ts - (40 * 86400)

    # 1. Fetch Daily to get prev_open, prev_close and ma20
    url_daily = f"https://services.entrade.com.vn/chart-api/v2/ohlcs/stock?from={past_daily}&to={now_ts}&symbol={ticker}&resolution=1D"
    try:
        req_d = urllib.request.Request(url_daily, headers=HEADERS)
        with urllib.request.urlopen(req_d, timeout=8) as resp:
            data_d = json.loads(resp.read().decode('utf-8'))
    except Exception as e:
        logger.warning(f"Lỗi daily {ticker}: {e}")
        return None

    if not data_d or "c" not in data_d or len(data_d["c"]) < 3:
        return None

    cnt = len(data_d["c"])
    prev_close = float(data_d["c"][-2]) * 1000 if float(data_d["c"][-2]) < 1000 else float(data_d["c"][-2])
    prev_open = float(data_d["o"][-2]) * 1000 if float(data_d["o"][-2]) < 1000 else float(data_d["o"][-2])

    v_slice = data_d["v"][max(0, cnt-22):cnt-1]
    ma20_vol = int(sum(v_slice) / len(v_slice)) if v_slice else 1000000

    # 2. Fetch Live Intraday
    url_live = f"https://services.entrade.com.vn/chart-api/v2/ohlcs/stock?from={past_intraday}&to={now_ts}&symbol={ticker}&resolution=1"
    try:
        req_l = urllib.request.Request(url_live, headers=HEADERS)
        with urllib.request.urlopen(req_l, timeout=8) as resp:
            data_l = json.loads(resp.read().decode('utf-8'))
    except Exception as e:
        logger.warning(f"Lỗi live intraday {ticker}: {e}")
        return None

    if not data_l or "c" not in data_l or len(data_l["c"]) == 0:
        return None

    closes = [float(x) * 1000 if float(x) < 1000 else float(x) for x in data_l["c"]]
    opens = [float(x) * 1000 if float(x) < 1000 else float(x) for x in data_l.get("o", closes)]
    highs = [float(x) * 1000 if float(x) < 1000 else float(x) for x in data_l.get("h", closes)]
    lows = [float(x) * 1000 if float(x) < 1000 else float(x) for x in data_l.get("l", closes)]
    vols = [int(x) for x in data_l.get("v", [0] * len(closes))]

    day_open = opens[0]
    day_close = closes[-1]
    day_high = max(highs)
    day_low = min(lows)
    total_vol = sum(vols)

    return {
        "day_open": day_open,
        "day_close": day_close,
        "day_high": day_high,
        "day_low": day_low,
        "total_vol": total_vol,
        "prev_open": prev_open,
        "prev_close": prev_close,
        "ma20_vol": ma20_vol
    }


def get_historical_ohlcv(ticker: str, days: int = 730) -> List[Dict[str, Any]]:
    """Lấy dữ liệu nến ngày (1D) lịch sử từ Entrade API, chuẩn hóa cho biểu đồ & Pattern Engine."""
    ticker = ticker.upper()
    now_ts = int(time.time())
    start_ts = now_ts - (days * 86400)
    url = f"https://services.entrade.com.vn/chart-api/v2/ohlcs/stock?from={start_ts}&to={now_ts}&symbol={ticker}&resolution=1D"
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        logger.warning(f"Lỗi lấy lịch sử OHLCV {ticker}: {e}")
        return []

    if not data or "t" not in data or "c" not in data or len(data["t"]) == 0:
        return []

    tz_vn = timezone(timedelta(hours=7))
    by_date: Dict[str, Dict[str, Any]] = {}
    times = data["t"]
    opens = data.get("o", data["c"])
    highs = data.get("h", data["c"])
    lows = data.get("l", data["c"])
    closes = data["c"]
    vols = data.get("v", [0] * len(times))

    for i in range(len(times)):
        if closes[i] is None or opens[i] is None or highs[i] is None or lows[i] is None:
            continue
        o = float(opens[i])
        h = float(highs[i])
        l = float(lows[i])
        c = float(closes[i])
        # Chuẩn hóa đơn vị VND (Entrade trả về nghìn đồng cho cổ phiếu)
        if c < 1000:
            o, h, l, c = o * 1000, h * 1000, l * 1000, c * 1000

        dt_str = datetime.fromtimestamp(int(times[i]), tz=tz_vn).strftime("%Y-%m-%d")
        by_date[dt_str] = {
            "time": dt_str,
            "open": round(o, 2),
            "high": round(h, 2),
            "low": round(l, 2),
            "close": round(c, 2),
            "volume": int(vols[i]) if i < len(vols) and vols[i] is not None else 0
        }
    return [by_date[k] for k in sorted(by_date.keys())]