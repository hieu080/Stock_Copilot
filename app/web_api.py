import os
import hmac
import hashlib
import base64
import time
import logging
import threading
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional, List
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from market_data import get_historical_ohlcv, get_live_price, get_intraday_data
from pattern_engine import find_analogous_patterns, compute_market_regimes
from market_simulator import simulate_future_paths
from scanner import detect_candle_pattern
from ai_client import call_conversational_ai
from ai_advisor import (
    generate_recommendations,
    get_market_context,
    get_paper_status,
    fund_paper_portfolio,
    sync_paper_from_user_funds,
    save_paper_checkpoint,
    restore_paper_checkpoint,
    run_ai_paper_session,
    run_ai_backtest,
    start_time_machine,
    step_time_machine,
    get_time_machine_status,
)
from db import (
    get_watchlists, add_watchlist, remove_watchlist,
    get_portfolio_holdings, record_trade, get_ticker_meta, get_db_connection,
    ensure_portfolio_schema,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("StockCopilotWeb")

app = FastAPI(title="Stock Copilot Web & Pattern Forecasting", version="2.0.0")

AUTH_USER = os.getenv("WEB_AUTH_USER", "Tahu")
AUTH_PASS = os.getenv("WEB_AUTH_PASS", "07072023")
AUTH_SECRET = os.getenv("WEB_AUTH_SECRET", "stock-copilot-secret-2026").encode("utf-8")


def _make_token(username: str) -> str:
    exp = int(time.time()) + 7 * 86400
    payload = f"{username}:{exp}".encode("utf-8")
    sig = hmac.new(AUTH_SECRET, payload, hashlib.sha256).hexdigest()
    raw = f"{username}:{exp}:{sig}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("utf-8")


def _verify_token(token: str) -> Optional[str]:
    if not token:
        return None
    try:
        raw = base64.urlsafe_b64decode(token.encode("utf-8")).decode("utf-8")
        username, exp_str, sig = raw.split(":", 2)
        if int(exp_str) < int(time.time()):
            return None
        expected_sig = hmac.new(AUTH_SECRET, f"{username}:{exp_str}".encode("utf-8"), hashlib.sha256).hexdigest()
        if hmac.compare_digest(sig, expected_sig):
            return username
    except Exception:
        return None
    return None


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path
    public_paths = ("/", "/api/health", "/api/auth/login", "/api/auth/logout", "/api/auth/me")
    if path.startswith("/api/") and path not in public_paths:
        token = request.cookies.get("sc_token")
        if not token:
            auth_hdr = request.headers.get("Authorization", "")
            if auth_hdr.startswith("Bearer "):
                token = auth_hdr[7:].strip()
        if not _verify_token(token):
            return JSONResponse(status_code=401, content={"detail": "Vui lòng đăng nhập để thực hiện thao tác này."})
    return await call_next(request)

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
os.makedirs(STATIC_DIR, exist_ok=True)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

DEFAULT_WATCHLIST = [
    {"ticker": "FPT", "company_name": "CTCP FPT", "sector": "Công nghệ"},
    {"ticker": "MBB", "company_name": "NHTMCP Quân Đội", "sector": "Ngân hàng"},
    {"ticker": "HPG", "company_name": "Tập đoàn Hòa Phát", "sector": "Thép & VLXD"},
    {"ticker": "CTG", "company_name": "VietinBank", "sector": "Ngân hàng"},
    {"ticker": "MWG", "company_name": "Thế Giới Di Động", "sector": "Bán lẻ"},
]


class WatchlistReq(BaseModel):
    ticker: str


class TradeReq(BaseModel):
    fund_name: str = "Cá nhân"
    ticker: str
    action: str
    qty: int
    price: float
    notes: Optional[str] = "Web UI"


class FundReq(BaseModel):
    name: str


class CashFlowReq(BaseModel):
    fund_name: str
    action: str  # DEPOSIT | WITHDRAW
    amount: float
    notes: Optional[str] = "Web UI"


class LoginReq(BaseModel):
    username: str
    password: str


@app.post("/api/auth/login")
def api_login(req: LoginReq, response: Response):
    if hmac.compare_digest(req.username.strip(), AUTH_USER) and hmac.compare_digest(req.password, AUTH_PASS):
        token = _make_token(AUTH_USER)
        response.set_cookie(
            key="sc_token",
            value=token,
            httponly=True,
            samesite="lax",
            max_age=7 * 86400
        )
        return {"ok": True, "username": AUTH_USER, "token": token}
    raise HTTPException(status_code=401, detail="Sai tài khoản hoặc mật khẩu.")


@app.post("/api/auth/logout")
def api_logout(response: Response):
    response.delete_cookie("sc_token")
    return {"ok": True}


@app.get("/api/auth/me")
def api_me(request: Request):
    token = request.cookies.get("sc_token")
    user = _verify_token(token)
    if not user:
        return {"authenticated": False}
    return {"authenticated": True, "username": user}


class ChatReq(BaseModel):
    message: str
    ticker: Optional[str] = None
    pattern_summary: Optional[dict] = None
    history: Optional[List[str]] = []


class PaperFundReq(BaseModel):
    amount: float
    mode: str = "DEPOSIT"  # DEPOSIT | RESET


class BacktestReq(BaseModel):
    initial_capital: float = 100_000_000.0
    lookback_days: int = 180
    tickers: Optional[List[str]] = None


class TimeMachineStepReq(BaseModel):
    steps: int = 1


@app.get("/", response_class=HTMLResponse)
async def serve_index():
    index_path = os.path.join(STATIC_DIR, "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path)
    return HTMLResponse("<h1>Stock Copilot Web</h1><p>Chưa tìm thấy file static/index.html</p>")


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "stock-copilot-web"}


SECTOR_PEERS = {
    "Ngân hàng": ["VCB", "BID", "CTG", "TCB", "MBB", "ACB", "VPB", "STB", "HDB", "TPB", "VIB", "LPB", "MSB", "SHB"],
    "Công nghệ": ["FPT", "CMG", "ELC", "ITD"],
    "Thép & VLXD": ["HPG", "HSG", "NKG", "VGC", "BMP"],
    "Bán lẻ & Tiêu dùng": ["MWG", "FRT", "DGW", "PNJ", "MSN", "VNM", "SAB"],
    "Dầu khí": ["GAS", "PVD", "PVS", "BSR", "PLX", "PVT"],
    "Chứng khoán": ["SSI", "VND", "VCI", "HCM", "SHS", "MBS", "FTS", "BSI"],
    "Bất động sản": ["VHM", "VIC", "VRE", "KDH", "NLG", "PDR", "DIG", "DXG"],
    "Khu công nghiệp": ["KBC", "IDC", "SZC", "GVR", "PHR"],
    "Cảng biển & Logistics": ["GMD", "HAH", "VSC", "PVT"],
    "Điện & Năng lượng": ["POW", "REE", "PC1", "GEG", "NT2", "HDG"],
    "Hóa chất & Phân bón": ["DGC", "DPM", "DCM", "CSV"],
}


@app.get("/api/chart/{ticker}")
def get_chart_and_forecast(
    ticker: str,
    days: int = Query(1825, ge=90, le=3650),
    window: int = Query(15, ge=5, le=40),
    forecast: int = Query(10, ge=3, le=20),
    scope: str = Query("self", pattern="^(self|sector)$"),
    top_k: int = Query(10, ge=3, le=50),
    regime_filter: bool = Query(False),
):
    ticker = ticker.strip().upper()
    candles = get_historical_ohlcv(ticker, days=days)
    if not candles:
        raise HTTPException(status_code=404, detail=f"Không lấy được dữ liệu lịch sử cho mã {ticker}")

    peer_map = {}
    sector_name = ""
    if scope == "sector":
        meta = get_ticker_meta(ticker)
        sector_name = meta.get("sector", "")
        peers = [p for p in SECTOR_PEERS.get(sector_name, []) if p != ticker][:4]
        for p in peers:
            p_candles = get_historical_ohlcv(p, days=days)
            if p_candles:
                peer_map[p] = p_candles

    regime_map = None
    if regime_filter:
        vni_candles = get_historical_ohlcv("E1VFVN30", days=days)
        if vni_candles:
            regime_map = compute_market_regimes(vni_candles)

    pattern_res = find_analogous_patterns(
        candles,
        window_size=window,
        forecast_days=forecast,
        top_k=top_k,
        ticker=ticker,
        peer_candles_map=peer_map if peer_map else None,
        regime_map=regime_map,
        filter_regime=regime_filter
    )

    mc_res = simulate_future_paths(
        candles,
        horizon=forecast,
        num_sims=500
    )

    return {
        "ticker": ticker,
        "scope": scope,
        "sector": sector_name,
        "peers_scanned": list(peer_map.keys()),
        "candles": candles,
        "pattern_forecast": pattern_res,
        "monte_carlo": mc_res
    }


@app.get("/api/watchlist")
def api_get_watchlist():
    try:
        rows = get_watchlists(active_only=True)
        return {"ok": True, "items": rows}
    except Exception as e:
        logger.warning(f"DB không khả dụng khi lấy watchlist, dùng mặc định: {e}")
        return {"ok": True, "items": DEFAULT_WATCHLIST, "fallback": True}


@app.post("/api/watchlist")
def api_add_watchlist(req: WatchlistReq):
    tk = req.ticker.strip().upper()
    if len(tk) != 3 or not tk.isalpha():
        raise HTTPException(status_code=400, detail="Mã cổ phiếu phải gồm đúng 3 chữ cái.")
    try:
        meta = get_ticker_meta(tk)
        sector = meta["sector"]
        if sector == "Khác":
            for sec_name, tickers_list in SECTOR_PEERS.items():
                if tk in tickers_list:
                    sector = sec_name
                    break
        price = get_live_price(tk)
        add_watchlist(tk, meta["company_name"], sector)
        return {"ok": True, "ticker": tk, "sector": sector, "price": price}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/api/watchlist/{ticker}")
def api_remove_watchlist(ticker: str):
    try:
        remove_watchlist(ticker.strip().upper())
        return {"ok": True}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/portfolio")
def api_get_portfolio():
    try:
        holdings = get_portfolio_holdings()
        enriched = []
        total_invested = 0.0
        total_market_value = 0.0
        for h in holdings:
            qty = int(h["current_qty"])
            avg_p = float(h["avg_buy_price"])
            invested = qty * avg_p
            live_p = get_live_price(h["ticker"]) or avg_p
            mkt_val = qty * live_p
            pnl = mkt_val - invested
            pnl_pct = (pnl / invested * 100) if invested > 0 else 0.0
            total_invested += invested
            total_market_value += mkt_val
            enriched.append({
                **h,
                "avg_buy_price": avg_p,
                "live_price": live_p,
                "market_value": round(mkt_val, 0),
                "pnl": round(pnl, 0),
                "pnl_pct": round(pnl_pct, 2)
            })
        return {
            "ok": True,
            "holdings": enriched,
            "summary": {
                "total_invested": round(total_invested, 0),
                "total_market_value": round(total_market_value, 0),
                "total_pnl": round(total_market_value - total_invested, 0),
                "total_pnl_pct": round(((total_market_value - total_invested) / total_invested * 100) if total_invested > 0 else 0.0, 2)
            }
        }
    except Exception as e:
        logger.warning(f"DB không khả dụng khi lấy portfolio: {e}")
        return {"ok": True, "holdings": [], "summary": {"total_invested": 0, "total_market_value": 0, "total_pnl": 0, "total_pnl_pct": 0}, "fallback": True}


@app.get("/api/trades")
def api_get_trades(limit: int = Query(100, ge=1, le=500)):
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("""
            SELECT id, fund_name, ticker, action, quantity, price, total_amount, transaction_date, notes
            FROM portfolio_transactions
            ORDER BY transaction_date DESC, id DESC
            LIMIT %s
        """, (limit,))
        rows = []
        for r in cur.fetchall():
            rows.append({
                "id": r[0],
                "fund_name": r[1],
                "ticker": r[2],
                "action": r[3],
                "quantity": int(r[4]),
                "price": float(r[5]),
                "total_amount": float(r[6]),
                "transaction_date": r[7].strftime("%Y-%m-%d %H:%M") if r[7] else "",
                "notes": r[8] or ""
            })
        cur.close()
        conn.close()
        return {"ok": True, "trades": rows}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/funds")
def api_get_funds():
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("""
            SELECT f.name,
                   COALESCE((SELECT SUM(amount) FROM fund_cash_flows c WHERE c.fund_name = f.name AND c.action='DEPOSIT'), 0) AS total_deposit,
                   COALESCE((SELECT SUM(amount) FROM fund_cash_flows c WHERE c.fund_name = f.name AND c.action='WITHDRAW'), 0) AS total_withdraw,
                   COALESCE((SELECT SUM(CASE WHEN action='BUY' THEN -total_amount ELSE total_amount END) FROM portfolio_transactions t WHERE t.fund_name = f.name), 0) AS trade_cash
            FROM funds f
            ORDER BY f.id ASC
        """)
        fund_rows = cur.fetchall()
        cur.close()
        conn.close()

        # Tính Giá trị danh mục, Lãi/Lỗ tổng & Lãi/Lỗ trong ngày theo từng quỹ
        holdings = get_portfolio_holdings()
        invested_by_fund = {}
        mkt_by_fund = {}
        daily_pnl_by_fund = {}
        quote_cache = {}
        for h in holdings:
            fn = h["fund_name"]
            tk = h["ticker"]
            qty = int(h["current_qty"])
            avg_p = float(h["avg_buy_price"])
            if tk not in quote_cache:
                intra = get_intraday_data(tk)
                if intra and intra.get("day_close") and intra.get("prev_close"):
                    quote_cache[tk] = (float(intra["day_close"]), float(intra["prev_close"]))
                else:
                    lp = get_live_price(tk) or avg_p
                    quote_cache[tk] = (lp, lp)
            live_p, prev_p = quote_cache[tk]
            invested_by_fund[fn] = invested_by_fund.get(fn, 0.0) + (qty * avg_p)
            mkt_by_fund[fn] = mkt_by_fund.get(fn, 0.0) + (qty * live_p)
            daily_pnl_by_fund[fn] = daily_pnl_by_fund.get(fn, 0.0) + (qty * (live_p - prev_p))

        funds = []
        for r in fund_rows:
            fn = r[0]
            total_dep = float(r[1])
            total_wd = float(r[2])
            trade_cash = float(r[3])
            cash_balance = (total_dep - total_wd) + trade_cash
            pending_amount = 0.0
            invested = invested_by_fund.get(fn, 0.0)
            mkt_val = mkt_by_fund.get(fn, 0.0)
            nav = cash_balance + pending_amount + mkt_val
            pnl = mkt_val - invested
            pnl_pct = (pnl / invested * 100) if invested > 0 else 0.0
            daily_pnl = daily_pnl_by_fund.get(fn, 0.0)
            funds.append({
                "name": fn,
                "nav": round(nav, 0),
                "total_deposit": round(total_dep, 0),
                "total_withdraw": round(total_wd, 0),
                "cash_balance": round(cash_balance, 0),
                "pending_amount": round(pending_amount, 0),
                "portfolio_value": round(mkt_val, 0),
                "pnl": round(pnl, 0),
                "pnl_pct": round(pnl_pct, 2),
                "daily_pnl": round(daily_pnl, 0)
            })
        return {"ok": True, "funds": funds}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/funds")
def api_create_fund(req: FundReq):
    name = req.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Tên quỹ không được để trống.")
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("INSERT INTO funds (name) VALUES (%s) ON CONFLICT (name) DO NOTHING", (name,))
        conn.commit()
        cur.close()
        conn.close()
        return {"ok": True, "name": name}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/funds/cash")
def api_fund_cash_flow(req: CashFlowReq):
    action = req.action.strip().upper()
    if action not in ("DEPOSIT", "WITHDRAW"):
        raise HTTPException(status_code=400, detail="Loại giao dịch phải là DEPOSIT hoặc WITHDRAW.")
    if req.amount <= 0:
        raise HTTPException(status_code=400, detail="Số tiền phải lớn hơn 0.")
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO fund_cash_flows (fund_name, action, amount, notes) VALUES (%s, %s, %s, %s)",
            (req.fund_name.strip(), action, req.amount, req.notes or "Web UI")
        )
        conn.commit()
        cur.close()
        conn.close()
        return {"ok": True, "fund_name": req.fund_name, "action": action, "amount": req.amount}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/portfolio/stress-test")
def api_portfolio_stress_test(horizon: int = Query(30, ge=5, le=90)):
    try:
        holdings = get_portfolio_holdings()
        if not holdings:
            return {"ok": False, "error": "Danh mục hiện đang trống."}
        total_mkt = 0.0
        sim_results = []
        for h in holdings:
            tk = h["ticker"]
            qty = int(h["current_qty"])
            if qty <= 0:
                continue
            candles = get_historical_ohlcv(tk, days=180)
            if not candles or len(candles) < 30:
                continue
            mc = simulate_future_paths(candles, horizon=horizon, num_sims=500)
            if mc.get("ok"):
                cur_val = qty * mc["last_close"]
                total_mkt += cur_val
                sim_results.append({
                    "ticker": tk,
                    "qty": qty,
                    "p20": qty * mc["p20"][-1],
                    "p50": qty * mc["p50"][-1],
                    "p80": qty * mc["p80"][-1],
                })
        if total_mkt <= 0:
            return {"ok": False, "error": "Không đủ dữ liệu lịch sử để Stress Test."}
        tot_p20 = sum(x["p20"] for x in sim_results)
        tot_p50 = sum(x["p50"] for x in sim_results)
        tot_p80 = sum(x["p80"] for x in sim_results)
        downside_pct = round((tot_p20 - total_mkt) / total_mkt * 100, 2)
        return {
            "ok": True,
            "horizon": horizon,
            "current_value": round(total_mkt, 0),
            "p20_value": round(tot_p20, 0),
            "p50_value": round(tot_p50, 0),
            "p80_value": round(tot_p80, 0),
            "p20_pct": downside_pct,
            "p50_pct": round((tot_p50 - total_mkt) / total_mkt * 100, 2),
            "p80_pct": round((tot_p80 - total_mkt) / total_mkt * 100, 2),
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/trades")
def api_record_trade(req: TradeReq):
    tk = req.ticker.strip().upper()
    action = req.action.strip().upper()
    if len(tk) != 3 or not tk.isalpha():
        raise HTTPException(status_code=400, detail="Mã cổ phiếu phải gồm 3 chữ cái.")
    if action not in ("BUY", "SELL"):
        raise HTTPException(status_code=400, detail="Loại lệnh phải là BUY hoặc SELL.")
    if req.qty <= 0 or req.price <= 0:
        raise HTTPException(status_code=400, detail="Số lượng và giá phải lớn hơn 0.")
    try:
        record_trade(req.fund_name, tk, action, req.qty, req.price, req.notes or "Web UI")
        return {"ok": True, "ticker": tk, "action": action, "qty": req.qty, "price": req.price}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _scan_one_ticker(item: dict):
    tk = item["ticker"]
    intra = get_intraday_data(tk)
    if not intra:
        return None
    vol_ratio = (intra["total_vol"] / intra["ma20_vol"]) if intra["ma20_vol"] > 0 else 1.0
    pct_change = ((intra["day_close"] - intra["prev_close"]) / intra["prev_close"] * 100) if intra["prev_close"] > 0 else 0.0
    pat = detect_candle_pattern(
        intra["day_open"], intra["day_high"], intra["day_low"], intra["day_close"],
        intra["prev_open"], intra["prev_close"], vol_ratio
    )
    if pat:
        pattern_name = pat["pattern"]
        sig_type = pat["type"]
        reason = pat["reason"]
    elif vol_ratio >= 1.3 and pct_change >= 1.5:
        pattern_name = "Dòng tiền vào mạnh"
        sig_type = "BULLISH"
        reason = f"Giá tăng {pct_change:+.2f}% kèm thanh khoản đạt {vol_ratio:.2f}x MA20."
    elif vol_ratio >= 1.3 and pct_change <= -2.0:
        pattern_name = "Áp lực bán mạnh"
        sig_type = "BEARISH"
        reason = f"Giá giảm {pct_change:+.2f}% kèm thanh khoản lớn {vol_ratio:.2f}x MA20."
    elif vol_ratio >= 1.3:
        pattern_name = "Thanh khoản đột biến"
        sig_type = "NEUTRAL"
        reason = f"Khối lượng giao dịch đạt {vol_ratio:.2f}x MA20, giá đi ngang."
    else:
        pattern_name = "Bình thường"
        sig_type = "NEUTRAL"
        reason = "Chưa có đột biến nến/khối lượng đặc biệt."

    return {
        "ticker": tk,
        "sector": item.get("sector", ""),
        "price": intra["day_close"],
        "pct_change": round(pct_change, 2),
        "vol_ratio": round(vol_ratio, 2),
        "pattern": pattern_name,
        "signal_type": sig_type,
        "reason": reason
    }


@app.get("/api/scanner/foreign-streak")
def api_foreign_streak():
    try:
        items = get_watchlists(active_only=True)
    except Exception:
        items = DEFAULT_WATCHLIST

    def _check_foreign(item: dict):
        tk = item["ticker"]
        ff = get_historical_foreign_flow(tk, days=20)
        if not ff:
            return None
        dates = sorted(ff.keys())
        if len(dates) < 3:
            return None
        # Đếm chuỗi mua ròng hoặc bán ròng liên tiếp tính từ phiên gần nhất
        last_val = ff[dates[-1]]
        if last_val == 0:
            return None
        is_buy = last_val > 0
        streak = 0
        net_sum = 0.0
        for d in reversed(dates):
            v = ff[d]
            if (is_buy and v > 0) or (not is_buy and v < 0):
                streak += 1
                net_sum += v
            else:
                break
        if streak >= 3:
            return {
                "ticker": tk,
                "sector": item.get("sector", ""),
                "direction": "BUY" if is_buy else "SELL",
                "streak_days": streak,
                "net_value_bil": round(net_sum / 1e9, 2),
                "last_date": dates[-1]
            }
        return None

    results = []
    with ThreadPoolExecutor(max_workers=12) as executor:
        futs = [executor.submit(_check_foreign, it) for it in items]
        for f in as_completed(futs):
            try:
                r = f.result()
                if r:
                    results.append(r)
            except Exception:
                pass
    results.sort(key=lambda x: (-x["streak_days"], -abs(x["net_value_bil"])))
    return {"ok": True, "streaks": results}


@app.post("/api/trades/journal")
def api_trade_journal():
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("""
            SELECT fund_name, ticker, action, quantity, price, total_amount, transaction_date
            FROM portfolio_transactions
            ORDER BY transaction_date DESC, id DESC
            LIMIT 50
        """)
        rows = cur.fetchall()
        cur.close()
        conn.close()
        if not rows:
            return {"ok": True, "analysis": "Chưa có giao dịch nào để AI tổng kết."}

        trades_text = "\n".join(
            f"- {r[6].strftime('%Y-%m-%d') if r[6] else ''} | Quỹ {r[0]} | {r[2]} {r[3]} cp {r[1]} @ {float(r[4]):,.0f}đ"
            for r in rows
        )
        holdings = get_portfolio_holdings()
        port_ctx = "\n".join(
            f"- Quỹ {h['fund_name']}: {h['current_qty']} cp {h['ticker']} (giá vốn {float(h['avg_buy_price']):,.0f}đ)"
            for h in holdings
        ) or "Trống"

        prompt = (
            "Hãy đóng vai Giám đốc Quản lý Quỹ cá nhân, tổng kết lại lịch sử giao dịch thực tế dưới đây của anh Phan:\n"
            f"{trades_text}\n\n"
            "Yêu cầu trả lời ngắn gọn, súc tích bằng tiếng Việt (HTML <b>, <i>, bullet points):\n"
            "1. Đánh giá thói quen đi vốn & phân bổ ngành hiện tại.\n"
            "2. Chỉ ra điểm làm tốt và sai lầm/rủi ro cần tránh (nếu có).\n"
            "3. Đề xuất 2 hành động cụ thể cho tháng tới."
        )
        reply = call_conversational_ai(prompt, port_ctx, [])
        return {"ok": True, "analysis": reply}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/scanner")
def api_scanner():
    try:
        items = get_watchlists(active_only=True)
    except Exception:
        items = DEFAULT_WATCHLIST

    signals = []
    with ThreadPoolExecutor(max_workers=12) as executor:
        futures = [executor.submit(_scan_one_ticker, item) for item in items]
        for fut in as_completed(futures):
            try:
                res = fut.result()
                if res:
                    signals.append(res)
            except Exception:
                pass
    # Sắp xếp ưu tiên mã có tín hiệu đặc biệt và vol_ratio cao lên đầu
    signals.sort(key=lambda x: (0 if x["signal_type"] != "NEUTRAL" else 1, -x["vol_ratio"]))
    return {"ok": True, "signals": signals}


@app.post("/api/chat")
def api_chat(req: ChatReq):
    try:
        holdings = get_portfolio_holdings()
        if not holdings:
            port_ctx = "Hiện tại anh Phan chưa có cổ phiếu nào trong danh mục."
        else:
            port_ctx = "\n".join(
                f"- Quỹ {h['fund_name']}: {h['current_qty']} cp {h['ticker']} (giá vốn: {float(h['avg_buy_price']):,.0f} đ)"
                for h in holdings
            )
    except Exception:
        port_ctx = "Chưa kết nối được DB danh mục."

    enriched_msg = req.message
    if req.ticker and req.pattern_summary:
        s = req.pattern_summary
        enriched_msg += (
            f"\n\n[Bối cảnh mô hình nến tương đương của {req.ticker}: "
            f"Xác suất tăng T+5: {s.get('bullish_prob_t5')}%, T+10: {s.get('bullish_prob_t10')}%, "
            f"Kỳ vọng T+5: {s.get('expected_ret_t5_pct')}%, T+10: {s.get('expected_ret_t10_pct')}%, "
            f"Độ tương đồng TB: {s.get('avg_similarity')}%]"
        )

    reply = call_conversational_ai(enriched_msg, port_ctx, req.history or [])
    return {"ok": True, "reply": reply}


def _get_universe_items():
    try:
        items = get_watchlists(active_only=True)
        if items:
            return items
    except Exception:
        pass
    return DEFAULT_WATCHLIST


@app.get("/api/ai/recommendations")
def api_ai_recommendations():
    items = _get_universe_items()
    recs = generate_recommendations(items)
    ctx = get_market_context()
    return {"ok": True, "items": recs, "market_context": ctx}


@app.get("/api/ai/paper/status")
def api_ai_paper_status():
    return get_paper_status()


@app.post("/api/ai/paper/fund")
def api_ai_paper_fund(req: PaperFundReq):
    try:
        return fund_paper_portfolio(req.amount, req.mode)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/ai/paper/sync-user-funds")
def api_ai_paper_sync_user_funds():
    try:
        return sync_paper_from_user_funds()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/ai/paper/checkpoint")
def api_ai_paper_checkpoint():
    return save_paper_checkpoint()


@app.post("/api/ai/paper/rollback")
def api_ai_paper_rollback():
    res = restore_paper_checkpoint()
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Lỗi khôi phục mốc"))
    return res


@app.post("/api/ai/paper/run")
def api_ai_paper_run():
    try:
        return run_ai_paper_session(_get_universe_items())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/ai/backtest")
def api_ai_backtest(req: BacktestReq):
    try:
        res = run_ai_backtest(
            initial_capital=req.initial_capital,
            lookback_days=req.lookback_days,
            tickers=req.tickers,
        )
        if not res.get("ok"):
            raise HTTPException(status_code=400, detail=res.get("error", "Không thể chạy kiểm chứng."))
        return res
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/ai/timemachine/status")
def api_tm_status():
    return get_time_machine_status()


@app.post("/api/ai/timemachine/start")
def api_tm_start(req: BacktestReq):
    try:
        return start_time_machine(
            initial_capital=req.initial_capital,
            lookback_days=req.lookback_days,
            tickers=req.tickers,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/ai/timemachine/step")
def api_tm_step(req: TimeMachineStepReq):
    try:
        return step_time_machine(steps=req.steps)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _paper_auto_scheduler_loop():
    """Tự động chạy Quỹ AI Đầu tư ảo mỗi ngày giao dịch (Thứ 2-6, khung 14:35-15:10 giờ VN)."""
    vn_tz = timezone(timedelta(hours=7))
    while True:
        try:
            now_vn = datetime.now(vn_tz)
            if now_vn.weekday() < 5 and ((now_vn.hour == 14 and now_vn.minute >= 35) or (now_vn.hour == 15 and now_vn.minute <= 10)):
                today_str = now_vn.strftime("%Y-%m-%d")
                st = get_paper_status()
                last_run = st.get("last_run") or ""
                if float(st.get("capital_deposited", 0.0)) > 0 and not last_run.startswith(today_str):
                    logger.info(f"[AutoPaperTrader] Bắt đầu chạy phiên giao dịch ảo tự động ngày {today_str}...")
                    res = run_ai_paper_session(_get_universe_items())
                    logger.info(f"[AutoPaperTrader] Hoàn tất: NAV={res.get('nav')}, Lệnh={len(res.get('executed_actions', []))}")
        except Exception as e:
            logger.warning(f"[AutoPaperTrader] Lỗi vòng lặp tự động: {e}")
        time.sleep(60)


@app.on_event("startup")
def start_background_paper_scheduler():
    ensure_portfolio_schema()
    t = threading.Thread(target=_paper_auto_scheduler_loop, name="PaperAutoTrader", daemon=True)
    t.start()
    logger.info("Đã khởi động schema Portfolio & bộ lập lịch Quỹ AI Đầu tư ảo tự động (14:35 T2-T6).")
