import time
import json
import logging
import urllib.request
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, Optional, List

logger = logging.getLogger("MarketData")

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
_DB_CACHE_READY = False


def _ensure_cache_tables():
    global _DB_CACHE_READY
    if _DB_CACHE_READY:
        return True
    try:
        from db import get_db_connection
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS market_ohlcv_cache (
                        ticker VARCHAR(12) NOT NULL,
                        trade_date VARCHAR(10) NOT NULL,
                        open NUMERIC(12, 2) NOT NULL,
                        high NUMERIC(12, 2) NOT NULL,
                        low NUMERIC(12, 2) NOT NULL,
                        close NUMERIC(12, 2) NOT NULL,
                        volume BIGINT NOT NULL,
                        updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
                        PRIMARY KEY (ticker, trade_date)
                    );
                    CREATE TABLE IF NOT EXISTS quarterly_fundamentals_cache (
                        ticker VARCHAR(12) NOT NULL,
                        fiscal_date VARCHAR(10) NOT NULL,
                        pub_date VARCHAR(10) NOT NULL,
                        revenue DOUBLE PRECISION NOT NULL DEFAULT 0,
                        net_profit DOUBLE PRECISION NOT NULL DEFAULT 0,
                        updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
                        PRIMARY KEY (ticker, fiscal_date)
                    );
                    CREATE TABLE IF NOT EXISTS fundamental_summary_cache (
                        ticker VARCHAR(12) PRIMARY KEY,
                        data_json TEXT NOT NULL,
                        updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
                    );
                    CREATE TABLE IF NOT EXISTS foreign_flow_cache (
                        ticker VARCHAR(12) NOT NULL,
                        trading_date VARCHAR(10) NOT NULL,
                        net_val DOUBLE PRECISION NOT NULL DEFAULT 0,
                        net_vol DOUBLE PRECISION NOT NULL DEFAULT 0,
                        updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
                        PRIMARY KEY (ticker, trading_date)
                    );
                    CREATE TABLE IF NOT EXISTS corporate_events_cache (
                        ticker VARCHAR(12) NOT NULL,
                        event_type VARCHAR(30) NOT NULL,
                        disclosure_date VARCHAR(10) NOT NULL,
                        effective_date VARCHAR(10) NOT NULL,
                        description TEXT NOT NULL DEFAULT '',
                        updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
                        PRIMARY KEY (ticker, event_type, effective_date)
                    );
                    CREATE TABLE IF NOT EXISTS macro_indicators_cache (
                        symbol VARCHAR(20) NOT NULL,
                        trade_date VARCHAR(10) NOT NULL,
                        close_val DOUBLE PRECISION NOT NULL,
                        updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
                        PRIMARY KEY (symbol, trade_date)
                    );
                """)
        _DB_CACHE_READY = True
        return True
    except Exception as e:
        logger.debug(f"DB cache chưa sẵn sàng (dùng API trực tiếp): {e}")
        return False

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
    """Lấy dữ liệu nến ngày (1D) lịch sử (ưu tiên đọc từ PostgreSQL cache, thiếu mới gọi Entrade API và lưu vào DB)."""
    ticker = ticker.upper()
    tz_vn = timezone(timedelta(hours=7))
    now_dt = datetime.now(tz_vn)
    now_ts = int(time.time())
    start_ts = now_ts - (days * 86400)
    start_str = datetime.fromtimestamp(start_ts, tz=tz_vn).strftime("%Y-%m-%d")
    fresh_cutoff = (now_dt - timedelta(days=3 if now_dt.weekday() >= 5 else 1)).strftime("%Y-%m-%d")

    # 1. Thử đọc từ PostgreSQL cache
    has_deep_history = False
    if _ensure_cache_tables():
        try:
            from db import get_db_connection
            with get_db_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT trade_date, open, high, low, close, volume
                        FROM market_ohlcv_cache
                        WHERE ticker = %s AND trade_date >= %s
                        ORDER BY trade_date ASC
                        """,
                        (ticker, start_str),
                    )
                    rows = cur.fetchall()
                    if rows:
                        earliest = rows[0][0]
                        latest = rows[-1][0]
                        start_margin = (datetime.strptime(start_str, "%Y-%m-%d") + timedelta(days=20)).strftime("%Y-%m-%d")
                        # Nếu đã có lịch sử cũ (hoặc có >= 1000 phiên) thì đánh dấu đã có nền lịch sử
                        if earliest <= start_margin or len(rows) >= 900:
                            has_deep_history = True
                        if has_deep_history and latest >= fresh_cutoff:
                            return [
                                {
                                    "time": r[0],
                                    "open": float(r[1]),
                                    "high": float(r[2]),
                                    "low": float(r[3]),
                                    "close": float(r[4]),
                                    "volume": int(r[5]),
                                }
                                for r in rows
                            ]
        except Exception as e:
            logger.debug(f"Lỗi đọc OHLCV cache DB cho {ticker}: {e}")

    # 2. Gọi Entrade API: nếu DB đã có lịch sử sâu thì chỉ tải bù 30 ngày mới nhất, ngược lại tải tối đa ~15 năm (5500 ngày)
    fetch_days = 30 if has_deep_history else max(days, 5500)
    fetch_start_ts = now_ts - (fetch_days * 86400)
    url = f"https://services.entrade.com.vn/chart-api/v2/ohlcs/stock?from={fetch_start_ts}&to={now_ts}&symbol={ticker}&resolution=1D"
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        logger.warning(f"Lỗi lấy lịch sử OHLCV {ticker}: {e}")
        return []

    if not data or "t" not in data or "c" not in data or len(data["t"]) == 0:
        return []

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
    result = [by_date[k] for k in sorted(by_date.keys())]

    # 3. Lưu vào PostgreSQL cache để các lần sau không phải gọi lại API
    if result and _ensure_cache_tables():
        try:
            from db import get_db_connection
            from psycopg2.extras import execute_values
            with get_db_connection() as conn:
                with conn.cursor() as cur:
                    execute_values(
                        cur,
                        """
                        INSERT INTO market_ohlcv_cache (ticker, trade_date, open, high, low, close, volume)
                        VALUES %s
                        ON CONFLICT (ticker, trade_date) DO UPDATE SET
                            open = EXCLUDED.open,
                            high = EXCLUDED.high,
                            low = EXCLUDED.low,
                            close = EXCLUDED.close,
                            volume = EXCLUDED.volume,
                            updated_at = CURRENT_TIMESTAMP
                        """,
                        [(ticker, x["time"], x["open"], x["high"], x["low"], x["close"], x["volume"]) for x in result],
                    )
        except Exception as e:
            logger.debug(f"Lỗi ghi OHLCV cache DB cho {ticker}: {e}")

    # Nếu chỉ vừa tải bù 30 ngày thì đọc lại đầy đủ từ DB theo `start_str`
    if has_deep_history and _ensure_cache_tables():
        try:
            from db import get_db_connection
            with get_db_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT trade_date, open, high, low, close, volume FROM market_ohlcv_cache WHERE ticker = %s AND trade_date >= %s ORDER BY trade_date ASC",
                        (ticker, start_str),
                    )
                    return [
                        {"time": r[0], "open": float(r[1]), "high": float(r[2]), "low": float(r[3]), "close": float(r[4]), "volume": int(r[5])}
                        for r in cur.fetchall()
                    ]
        except Exception:
            pass

    return [x for x in result if x["time"] >= start_str]


_Q_FUND_CACHE: Dict[str, Dict[str, Any]] = {}


def get_historical_quarterly_fundamentals(ticker: str) -> List[Dict[str, Any]]:
    """
    Lấy lịch sử BCTC theo quý từ VNDirect API kèm ngày công bố (createdDate)
    để phục vụ chấm điểm cơ bản theo đúng mốc thời gian (Point-in-Time, không nhìn trước tương lai).
    """
    ticker = ticker.upper()
    now_ts = time.time()
    cached = _Q_FUND_CACHE.get(ticker)
    if cached and (now_ts - cached["ts"] < 3600 * 12):
        return cached["data"]

    # 1. Thử đọc từ PostgreSQL cache (còn hạn trong 24h)
    if _ensure_cache_tables():
        try:
            from db import get_db_connection
            with get_db_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT fiscal_date, pub_date, revenue, net_profit, updated_at
                        FROM quarterly_fundamentals_cache
                        WHERE ticker = %s
                        ORDER BY fiscal_date ASC
                        """,
                        (ticker,),
                    )
                    rows = cur.fetchall()
                    if rows:
                        latest_upd = max(r[4] for r in rows if r[4] is not None)
                        if latest_upd and (time.time() - latest_upd.timestamp() < 86400):
                            res = [
                                {
                                    "fiscal_date": r[0],
                                    "pub_date": r[1],
                                    "revenue": float(r[2]),
                                    "net_profit": float(r[3]),
                                }
                                for r in rows
                            ]
                            _Q_FUND_CACHE[ticker] = {"ts": now_ts, "data": res}
                            return res
        except Exception as e:
            logger.debug(f"Lỗi đọc BCTC quý DB cache cho {ticker}: {e}")

    url = (
        f"https://api-finfo.vndirect.com.vn/v4/financial_statements"
        f"?q=code:{ticker}~reportType:QUARTER~itemCode:23000,23003,21001,421701~fiscalDate:gte:2015-01-01"
        f"&sort=fiscalDate&size=200"
    )
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=8) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            rows = payload.get("data") if isinstance(payload, dict) else []
            by_f: Dict[str, Dict[str, Any]] = {}
            for r in rows:
                fd = r.get("fiscalDate")
                if not fd:
                    continue
                pub = (r.get("createdDate") or fd)[:10]
                ic = int(r.get("itemCode") or 0)
                val = float(r.get("numericValue") or 0.0)
                entry = by_f.setdefault(fd, {"fiscal_date": fd, "pub_date": pub, "revenue": 0.0, "net_profit": 0.0})
                if pub > entry["pub_date"]:
                    entry["pub_date"] = pub
                if ic == 23000:
                    entry["net_profit"] = val
                elif ic == 23003 and entry["net_profit"] == 0.0:
                    entry["net_profit"] = val
                elif ic in (21001, 421701) and val != 0.0:
                    entry["revenue"] = val

            res = [by_f[k] for k in sorted(by_f.keys())]
            _Q_FUND_CACHE[ticker] = {"ts": now_ts, "data": res}
            if res and _ensure_cache_tables():
                try:
                    from db import get_db_connection
                    from psycopg2.extras import execute_values
                    with get_db_connection() as conn:
                        with conn.cursor() as cur:
                            execute_values(
                                cur,
                                """
                                INSERT INTO quarterly_fundamentals_cache (ticker, fiscal_date, pub_date, revenue, net_profit)
                                VALUES %s
                                ON CONFLICT (ticker, fiscal_date) DO UPDATE SET
                                    pub_date = EXCLUDED.pub_date,
                                    revenue = EXCLUDED.revenue,
                                    net_profit = EXCLUDED.net_profit,
                                    updated_at = CURRENT_TIMESTAMP
                                """,
                                [(ticker, x["fiscal_date"], x["pub_date"], x["revenue"], x["net_profit"]) for x in res],
                            )
                except Exception as e:
                    logger.debug(f"Lỗi ghi BCTC quý DB cache cho {ticker}: {e}")
            return res
    except Exception as e:
        logger.debug(f"Không lấy được BCTC quý {ticker}: {e}")
        return []


_FUND_CACHE: Dict[str, Dict[str, Any]] = {}


def get_fundamental_summary(ticker: str) -> Optional[Dict[str, Any]]:
    """Lấy chỉ số cơ bản (P/E, P/B, ROE, EPS, tăng trưởng lợi nhuận) từ RAM / PostgreSQL cache, thiếu mới gọi Simplize API."""
    ticker = ticker.upper()
    now_ts = time.time()
    cached = _FUND_CACHE.get(ticker)
    if cached and (now_ts - cached["ts"] < 3600 * 12):
        return cached["data"]

    if _ensure_cache_tables():
        try:
            from db import get_db_connection
            with get_db_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT data_json, updated_at FROM fundamental_summary_cache WHERE ticker = %s",
                        (ticker,),
                    )
                    row = cur.fetchone()
                    if row and row[1] and (now_ts - row[1].timestamp() < 3600 * 12):
                        res = json.loads(row[0])
                        _FUND_CACHE[ticker] = {"ts": now_ts, "data": res}
                        return res
        except Exception as e:
            logger.debug(f"Lỗi đọc fundamental summary DB cache cho {ticker}: {e}")

    url = f"https://api.simplize.vn/api/company/summary/{ticker}"
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=6) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            d = payload.get("data") if isinstance(payload, dict) else None
            if not d:
                return None
            res = {
                "pe": float(d.get("peRatio") or 0),
                "pb": float(d.get("pbRatio") or 0),
                "eps": float(d.get("epsRatio") or 0),
                "roe": float(d.get("roe") or 0),
                "roa": float(d.get("roa") or 0),
                "net_income_ltm_growth": float(d.get("netIncomeLtmGrowth") or 0),
                "revenue_ltm_growth": float(d.get("revenueLtmGrowth") or 0),
                "net_income_qoq_growth": float(d.get("netIncomeGrowthQoq") or 0),
            }
            _FUND_CACHE[ticker] = {"ts": now_ts, "data": res}
            if _ensure_cache_tables():
                try:
                    from db import get_db_connection
                    with get_db_connection() as conn:
                        with conn.cursor() as cur:
                            cur.execute(
                                """
                                INSERT INTO fundamental_summary_cache (ticker, data_json)
                                VALUES (%s, %s)
                                ON CONFLICT (ticker) DO UPDATE SET
                                    data_json = EXCLUDED.data_json,
                                    updated_at = CURRENT_TIMESTAMP
                                """,
                                (ticker, json.dumps(res)),
                            )
                except Exception as e:
                    logger.debug(f"Lỗi ghi fundamental summary DB cache cho {ticker}: {e}")
            return res
    except Exception as e:
        logger.debug(f"Không lấy được dữ liệu cơ bản {ticker}: {e}")
        return None


_FOREIGN_CACHE: Dict[str, Dict[str, Any]] = {}


def get_historical_foreign_flow(ticker: str, days: int = 5500) -> Dict[str, float]:
    """
    Lấy lịch sử giao dịch Khối ngoại (netVal = Giá trị mua ròng - bán ròng theo ngày).
    Ưu tiên đọc từ PostgreSQL cache (`foreign_flow_cache`), thiếu mới gọi VNDirect API và lưu DB.
    """
    ticker = ticker.upper()
    now_ts = time.time()
    tz_vn = timezone(timedelta(hours=7))
    now_dt = datetime.now(tz_vn)
    start_str = (now_dt - timedelta(days=days)).strftime("%Y-%m-%d")

    cached = _FOREIGN_CACHE.get(ticker)
    if cached and (now_ts - cached["ts"] < 3600 * 6) and cached.get("days", 0) >= days:
        if cached.get("days", 0) == days:
            return cached["data"]
        return {k: v for k, v in cached["data"].items() if k >= start_str}

    fresh_cutoff = (now_dt - timedelta(days=3 if now_dt.weekday() >= 5 else 1)).strftime("%Y-%m-%d")
    has_deep = False

    if _ensure_cache_tables():
        try:
            from db import get_db_connection
            with get_db_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT trading_date, net_val
                        FROM foreign_flow_cache
                        WHERE ticker = %s AND trading_date >= %s
                        ORDER BY trading_date ASC
                        """,
                        (ticker, start_str),
                    )
                    rows = cur.fetchall()
                    if rows:
                        earliest = rows[0][0]
                        latest = rows[-1][0]
                        start_margin = (datetime.strptime(start_str, "%Y-%m-%d") + timedelta(days=30)).strftime("%Y-%m-%d")
                        if earliest <= start_margin or len(rows) >= 900:
                            has_deep = True
                        if has_deep and latest >= fresh_cutoff:
                            res = {r[0]: float(r[1]) for r in rows}
                            _FOREIGN_CACHE[ticker] = {"ts": now_ts, "days": days, "data": res}
                            return res
        except Exception as e:
            logger.debug(f"Lỗi đọc foreign flow DB cache cho {ticker}: {e}")

    fetch_start = (now_dt - timedelta(days=45)).strftime("%Y-%m-%d") if has_deep else start_str
    url = (
        f"https://api-finfo.vndirect.com.vn/v4/foreigns"
        f"?q=code:{ticker}~tradingDate:gte:{fetch_start}&sort=tradingDate&size=4000"
    )
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=10) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            rows = payload.get("data") if isinstance(payload, dict) else []
            out: Dict[str, float] = {}
            db_rows = []
            for r in rows:
                td = (r.get("tradingDate") or "")[:10]
                if not td:
                    continue
                nv = float(r.get("netVal") or 0.0)
                nvol = float(r.get("netVol") or 0.0)
                out[td] = nv
                db_rows.append((ticker, td, nv, nvol))

            if db_rows and _ensure_cache_tables():
                try:
                    from db import get_db_connection
                    from psycopg2.extras import execute_values
                    with get_db_connection() as conn:
                        with conn.cursor() as cur:
                            execute_values(
                                cur,
                                """
                                INSERT INTO foreign_flow_cache (ticker, trading_date, net_val, net_vol)
                                VALUES %s
                                ON CONFLICT (ticker, trading_date) DO UPDATE SET
                                    net_val = EXCLUDED.net_val,
                                    net_vol = EXCLUDED.net_vol,
                                    updated_at = CURRENT_TIMESTAMP
                                """,
                                db_rows,
                            )
                            if has_deep:
                                cur.execute(
                                    "SELECT trading_date, net_val FROM foreign_flow_cache WHERE ticker = %s AND trading_date >= %s ORDER BY trading_date ASC",
                                    (ticker, start_str),
                                )
                                out = {r[0]: float(r[1]) for r in cur.fetchall()}
                except Exception as e:
                    logger.debug(f"Lỗi ghi foreign flow DB cache cho {ticker}: {e}")

            _FOREIGN_CACHE[ticker] = {"ts": now_ts, "days": days, "data": out}
            return out
    except Exception as e:
        logger.debug(f"Không lấy được dữ liệu khối ngoại {ticker}: {e}")
        return {}


_EVENT_CACHE: Dict[str, Dict[str, Any]] = {}


def get_historical_corporate_events(ticker: str) -> List[Dict[str, str]]:
    """
    Lấy lịch sử sự kiện quyền (Cổ phiếu thưởng KINDDIV, Cổ tức tiền DIVIDEND...) từ VNDirect API,
    lưu bền vững vào PostgreSQL (`corporate_events_cache`) để dùng cho cả Realtime và Backtest.
    """
    ticker = ticker.upper()
    now_ts = time.time()
    cached = _EVENT_CACHE.get(ticker)
    if cached and (now_ts - cached["ts"] < 3600 * 12):
        return cached["data"]

    if _ensure_cache_tables():
        try:
            from db import get_db_connection
            with get_db_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT event_type, disclosure_date, effective_date, description, updated_at
                        FROM corporate_events_cache
                        WHERE ticker = %s
                        ORDER BY effective_date ASC
                        """,
                        (ticker,),
                    )
                    rows = cur.fetchall()
                    if rows:
                        latest_upd = max(r[4] for r in rows if r[4] is not None)
                        if latest_upd and (now_ts - latest_upd.timestamp() < 86400):
                            res = [
                                {
                                    "type": r[0],
                                    "disclosure_date": r[1],
                                    "effective_date": r[2],
                                    "desc": r[3],
                                }
                                for r in rows
                            ]
                            _EVENT_CACHE[ticker] = {"ts": now_ts, "data": res}
                            return res
        except Exception as e:
            logger.debug(f"Lỗi đọc corporate events DB cache cho {ticker}: {e}")

    url = (
        f"https://api-finfo.vndirect.com.vn/v4/events"
        f"?q=code:{ticker}~group:investorRight~locale:VN~effectiveDate:gte:2012-01-01"
        f"&sort=effectiveDate&size=200"
    )
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=8) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            rows = payload.get("data") if isinstance(payload, dict) else []
            by_key: Dict[tuple, Dict[str, str]] = {}
            for r in rows:
                etype = str(r.get("type") or "").upper()
                eff = (r.get("effectiveDate") or "")[:10]
                disc = (r.get("disclosureDate") or eff)[:10]
                if not eff or etype not in ("KINDDIV", "DIVIDEND", "STOCKDIV", "RIGHTS", "ISS"):
                    continue
                by_key[(etype, eff)] = {
                    "type": etype,
                    "disclosure_date": disc,
                    "effective_date": eff,
                    "desc": str(r.get("typeDesc") or etype),
                }
            res = sorted(by_key.values(), key=lambda x: x["effective_date"])
            _EVENT_CACHE[ticker] = {"ts": now_ts, "data": res}

            if res and _ensure_cache_tables():
                try:
                    from db import get_db_connection
                    from psycopg2.extras import execute_values
                    with get_db_connection() as conn:
                        with conn.cursor() as cur:
                            execute_values(
                                cur,
                                """
                                INSERT INTO corporate_events_cache (ticker, event_type, disclosure_date, effective_date, description)
                                VALUES %s
                                ON CONFLICT (ticker, event_type, effective_date) DO UPDATE SET
                                    disclosure_date = EXCLUDED.disclosure_date,
                                    description = EXCLUDED.description,
                                    updated_at = CURRENT_TIMESTAMP
                                """,
                                [(ticker, x["type"], x["disclosure_date"], x["effective_date"], x["desc"]) for x in res],
                            )
                except Exception as e:
                    logger.debug(f"Lỗi ghi corporate events DB cache cho {ticker}: {e}")
            return res
    except Exception as e:
        logger.debug(f"Không lấy được sự kiện doanh nghiệp {ticker}: {e}")
        return []


_MACRO_CACHE: Dict[str, Dict[str, Any]] = {}


def get_historical_macro_series(symbol: str = "VND=X", days: int = 5500) -> Dict[str, float]:
    """
    Lấy lịch sử chỉ số Vĩ mô / Tỷ giá / Hàng hóa (VND=X cho USD/VND, BZ=F cho Dầu Brent)
    từ Yahoo Finance và lưu bền vững vào PostgreSQL (`macro_indicators_cache`).
    """
    symbol = symbol.upper()
    now_ts = time.time()
    cached = _MACRO_CACHE.get(symbol)
    if cached and (now_ts - cached["ts"] < 3600 * 6):
        return cached["data"]

    tz_vn = timezone(timedelta(hours=7))
    now_dt = datetime.now(tz_vn)
    fresh_cutoff = (now_dt - timedelta(days=4)).strftime("%Y-%m-%d")

    if _ensure_cache_tables():
        try:
            from db import get_db_connection
            with get_db_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT trade_date, close_val FROM macro_indicators_cache WHERE symbol = %s ORDER BY trade_date ASC",
                        (symbol,),
                    )
                    rows = cur.fetchall()
                    if rows and rows[-1][0] >= fresh_cutoff and len(rows) >= 500:
                        res = {r[0]: float(r[1]) for r in rows}
                        _MACRO_CACHE[symbol] = {"ts": now_ts, "data": res}
                        return res
        except Exception as e:
            logger.debug(f"Lỗi đọc macro DB cache cho {symbol}: {e}")

    rng = "15y" if days > 1800 else ("5y" if days > 365 else "2y")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range={rng}&interval=1d"
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=10) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            chart = payload.get("chart", {}).get("result", [])
            if not chart:
                return {}
            ts_list = chart[0].get("timestamp", [])
            closes = chart[0].get("indicators", {}).get("quote", [{}])[0].get("close", [])
            out: Dict[str, float] = {}
            db_rows = []
            for ts, cl in zip(ts_list, closes):
                if cl is None or float(cl) <= 0:
                    continue
                dt_str = datetime.fromtimestamp(int(ts), tz=tz_vn).strftime("%Y-%m-%d")
                val = round(float(cl), 2)
                out[dt_str] = val
                db_rows.append((symbol, dt_str, val))

            if db_rows and _ensure_cache_tables():
                try:
                    from db import get_db_connection
                    from psycopg2.extras import execute_values
                    with get_db_connection() as conn:
                        with conn.cursor() as cur:
                            execute_values(
                                cur,
                                """
                                INSERT INTO macro_indicators_cache (symbol, trade_date, close_val)
                                VALUES %s
                                ON CONFLICT (symbol, trade_date) DO UPDATE SET
                                    close_val = EXCLUDED.close_val,
                                    updated_at = CURRENT_TIMESTAMP
                                """,
                                db_rows,
                            )
                except Exception as e:
                    logger.debug(f"Lỗi ghi macro DB cache cho {symbol}: {e}")

            _MACRO_CACHE[symbol] = {"ts": now_ts, "data": out}
            return out
    except Exception as e:
        logger.debug(f"Không lấy được dữ liệu vĩ mô {symbol}: {e}")
        return {}