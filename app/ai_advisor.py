import json
import logging
import os
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from market_data import (
    get_historical_ohlcv,
    get_intraday_data,
    get_live_price,
    get_fundamental_summary,
    get_historical_quarterly_fundamentals,
    get_historical_foreign_flow,
    get_historical_corporate_events,
    get_historical_macro_series,
)
from pattern_engine import find_analogous_patterns
from scanner import detect_candle_pattern

logger = logging.getLogger("AIAdvisor")

VN_TZ = timezone(timedelta(hours=7))

DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
PAPER_STATE_PATH = os.path.join(DATA_DIR, "ai_paper_portfolio.json")

DEFAULT_AI_UNIVERSE = [
    # 1. Ngân hàng (12)
    {"ticker": "VCB", "company_name": "Vietcombank", "sector": "Ngân hàng"},
    {"ticker": "BID", "company_name": "BIDV", "sector": "Ngân hàng"},
    {"ticker": "CTG", "company_name": "VietinBank", "sector": "Ngân hàng"},
    {"ticker": "TCB", "company_name": "Techcombank", "sector": "Ngân hàng"},
    {"ticker": "MBB", "company_name": "MBBank", "sector": "Ngân hàng"},
    {"ticker": "ACB", "company_name": "Ngân hàng Á Châu", "sector": "Ngân hàng"},
    {"ticker": "VPB", "company_name": "VPBank", "sector": "Ngân hàng"},
    {"ticker": "STB", "company_name": "Sacombank", "sector": "Ngân hàng"},
    {"ticker": "HDB", "company_name": "HDBank", "sector": "Ngân hàng"},
    {"ticker": "TPB", "company_name": "TPBank", "sector": "Ngân hàng"},
    {"ticker": "VIB", "company_name": "VIB", "sector": "Ngân hàng"},
    {"ticker": "LPB", "company_name": "LPBank", "sector": "Ngân hàng"},
    # 2. Chứng khoán (7)
    {"ticker": "SSI", "company_name": "Chứng khoán SSI", "sector": "Chứng khoán"},
    {"ticker": "VND", "company_name": "VNDIRECT", "sector": "Chứng khoán"},
    {"ticker": "VCI", "company_name": "Vietcap", "sector": "Chứng khoán"},
    {"ticker": "HCM", "company_name": "HSC", "sector": "Chứng khoán"},
    {"ticker": "SHS", "company_name": "Chứng khoán SHS", "sector": "Chứng khoán"},
    {"ticker": "MBS", "company_name": "Chứng khoán MB", "sector": "Chứng khoán"},
    {"ticker": "FTS", "company_name": "Chứng khoán FPT", "sector": "Chứng khoán"},
    # 3. Bất động sản (7)
    {"ticker": "VHM", "company_name": "Vinhomes", "sector": "Bất động sản"},
    {"ticker": "VIC", "company_name": "Vingroup", "sector": "Bất động sản"},
    {"ticker": "VRE", "company_name": "Vincom Retail", "sector": "Bất động sản"},
    {"ticker": "KDH", "company_name": "Nhà Khang Điền", "sector": "Bất động sản"},
    {"ticker": "NLG", "company_name": "Nam Long", "sector": "Bất động sản"},
    {"ticker": "PDR", "company_name": "Phát Đạt", "sector": "Bất động sản"},
    {"ticker": "DXG", "company_name": "Đất Xanh", "sector": "Bất động sản"},
    # 4. Thép & VLXD (5)
    {"ticker": "HPG", "company_name": "Hòa Phát", "sector": "Thép & VLXD"},
    {"ticker": "HSG", "company_name": "Hoa Sen", "sector": "Thép & VLXD"},
    {"ticker": "NKG", "company_name": "Thép Nam Kim", "sector": "Thép & VLXD"},
    {"ticker": "VGC", "company_name": "Viglacera", "sector": "Thép & VLXD"},
    {"ticker": "BMP", "company_name": "Nhựa Bình Minh", "sector": "Thép & VLXD"},
    # 5. Công nghệ & Viễn thông (3)
    {"ticker": "FPT", "company_name": "CTCP FPT", "sector": "Công nghệ"},
    {"ticker": "CMG", "company_name": "CMC Corp", "sector": "Công nghệ"},
    {"ticker": "CTR", "company_name": "Viettel Construction", "sector": "Công nghệ"},
    # 6. Bán lẻ & Tiêu dùng (7)
    {"ticker": "MWG", "company_name": "Thế Giới Di Động", "sector": "Bán lẻ & Tiêu dùng"},
    {"ticker": "FRT", "company_name": "FPT Retail", "sector": "Bán lẻ & Tiêu dùng"},
    {"ticker": "DGW", "company_name": "Digiworld", "sector": "Bán lẻ & Tiêu dùng"},
    {"ticker": "PNJ", "company_name": "Vàng bạc Phú Nhuận", "sector": "Bán lẻ & Tiêu dùng"},
    {"ticker": "MSN", "company_name": "Masan Group", "sector": "Bán lẻ & Tiêu dùng"},
    {"ticker": "VNM", "company_name": "Vinamilk", "sector": "Bán lẻ & Tiêu dùng"},
    {"ticker": "SAB", "company_name": "Sabeco", "sector": "Bán lẻ & Tiêu dùng"},
    # 7. Dầu khí (5)
    {"ticker": "GAS", "company_name": "PV Gas", "sector": "Dầu khí"},
    {"ticker": "PVD", "company_name": "PV Drilling", "sector": "Dầu khí"},
    {"ticker": "PVS", "company_name": "PTSC", "sector": "Dầu khí"},
    {"ticker": "BSR", "company_name": "Lọc hóa dầu Bình Sơn", "sector": "Dầu khí"},
    {"ticker": "PLX", "company_name": "Petrolimex", "sector": "Dầu khí"},
    # 8. Khu công nghiệp & Cao su (5)
    {"ticker": "KBC", "company_name": "Kinh Bắc", "sector": "Khu công nghiệp"},
    {"ticker": "IDC", "company_name": "IDICO", "sector": "Khu công nghiệp"},
    {"ticker": "SZC", "company_name": "Sonadezi Châu Đức", "sector": "Khu công nghiệp"},
    {"ticker": "GVR", "company_name": "Tập đoàn Cao su VN", "sector": "Khu công nghiệp"},
    {"ticker": "PHR", "company_name": "Cao su Phước Hòa", "sector": "Khu công nghiệp"},
    # 9. Cảng biển & Logistics (3)
    {"ticker": "GMD", "company_name": "Gemadept", "sector": "Cảng biển & Logistics"},
    {"ticker": "HAH", "company_name": "Xếp dỡ Hải An", "sector": "Cảng biển & Logistics"},
    {"ticker": "PVT", "company_name": "PVTrans", "sector": "Cảng biển & Logistics"},
    # 10. Điện & Năng lượng (3)
    {"ticker": "REE", "company_name": "Cơ điện lạnh REE", "sector": "Điện & Năng lượng"},
    {"ticker": "PC1", "company_name": "Tập đoàn PC1", "sector": "Điện & Năng lượng"},
    {"ticker": "POW", "company_name": "PV Power", "sector": "Điện & Năng lượng"},
    # 11. Hóa chất, Phân bón & Thủy sản (4)
    {"ticker": "DGC", "company_name": "Hóa chất Đức Giang", "sector": "Hóa chất & Phân bón"},
    {"ticker": "DPM", "company_name": "Đạm Phú Mỹ", "sector": "Hóa chất & Phân bón"},
    {"ticker": "DCM", "company_name": "Đạm Cà Mau", "sector": "Hóa chất & Phân bón"},
    {"ticker": "VHC", "company_name": "Thủy sản Vĩnh Hoàn", "sector": "Thủy sản"},
]

# Tham số quản trị rủi ro & khớp lệnh thực tế (HOSE/HNX)
STOP_LOSS_PCT = -0.07       # Cắt lỗ -7%
TAKE_PROFIT_PCT = 0.15      # Chốt lời +15%
MAX_POSITION_WEIGHT = 0.25  # Tối đa 25% NAV cho 1 mã
MIN_BUY_SCORE = 65          # Điểm hợp lưu tối thiểu để giải ngân
SELL_SCORE_THRESHOLD = 38   # Điểm suy yếu dưới ngưỡng này sẽ cân nhắc bán
LOT_SIZE = 100              # Lô chuẩn HOSE/HNX

# Tham số mô phỏng khớp lệnh thực tế (không "ăn may" khớp giá đóng cửa)
SLIPPAGE_PCT = 0.003        # Trượt giá 0.3% khi khớp ở phiên T+1
BUY_FEE_PCT = 0.0008        # Phí mua thực tế CTCK online (~0.05% CTCK + 0.03% Sở/VSD)
SELL_FEE_TAX_PCT = 0.0018   # Phí bán (~0.08%) + Thuế TNCN chuyển nhượng (0.10%)
MAX_VOL_PARTICIPATION = 0.05  # Tối đa chỉ khớp được 5% thanh khoản phiên T+1

TIME_MACHINE_STATE_PATH = os.path.join(DATA_DIR, "ai_time_machine.json")
_TM_HISTORY_CACHE: Dict[str, Any] = {}


def _now_vn_str() -> str:
    return datetime.now(VN_TZ).strftime("%Y-%m-%d %H:%M")


def _today_vn_str() -> str:
    return datetime.now(VN_TZ).strftime("%Y-%m-%d")


def _compute_rsi(closes: List[float], period: int = 14) -> float:
    if len(closes) <= period:
        return 50.0
    gains = []
    losses = []
    for i in range(len(closes) - period, len(closes)):
        diff = closes[i] - closes[i - 1]
        if diff >= 0:
            gains.append(diff)
            losses.append(0.0)
        else:
            gains.append(0.0)
            losses.append(abs(diff))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 2)


def _compute_atr_pct(candles: List[Dict[str, Any]], period: int = 14) -> float:
    """Tính Average True Range (ATR 14) theo % giá đóng cửa hiện tại để đo độ biến động."""
    if len(candles) <= period:
        return 2.5
    trs = []
    for i in range(len(candles) - period, len(candles)):
        h = float(candles[i]["high"])
        l = float(candles[i]["low"])
        pc = float(candles[i - 1]["close"])
        tr = max(h - l, abs(h - pc), abs(l - pc))
        trs.append(tr)
    atr = sum(trs) / period
    cur_c = float(candles[-1]["close"]) or 1.0
    return round((atr / cur_c) * 100.0, 2)


def _compute_relative_strength(
    stock_candles: List[Dict[str, Any]],
    bench_candles: Optional[List[Dict[str, Any]]],
) -> Optional[Dict[str, float]]:
    """
    Tính Sức mạnh Tương đối (Relative Strength - RS) của cổ phiếu so với VN30 (E1VFVN30)
    trên khung 20 phiên (~1 tháng) và 60 phiên (~1 quý). Chỉ dùng dữ liệu đã có đến hiện tại.
    """
    if not bench_candles or len(stock_candles) < 61 or len(bench_candles) < 61:
        return None
    s_cur = float(stock_candles[-1]["close"])
    s_20 = float(stock_candles[-21]["close"])
    s_60 = float(stock_candles[-61]["close"])
    b_cur = float(bench_candles[-1]["close"])
    b_20 = float(bench_candles[-21]["close"])
    b_60 = float(bench_candles[-61]["close"])
    if min(s_20, s_60, b_20, b_60) <= 0:
        return None
    s_ret20 = (s_cur - s_20) / s_20 * 100.0
    b_ret20 = (b_cur - b_20) / b_20 * 100.0
    s_ret60 = (s_cur - s_60) / s_60 * 100.0
    b_ret60 = (b_cur - b_60) / b_60 * 100.0
    return {
        "rs_20": round(s_ret20 - b_ret20, 2),
        "rs_60": round(s_ret60 - b_ret60, 2),
    }


def score_candles_snapshot(
    ticker: str,
    candles: List[Dict[str, Any]],
    sector: str = "",
    company_name: str = "",
    use_pattern: bool = True,
    rs_info: Optional[Dict[str, float]] = None,
    fund_info: Optional[Dict[str, Any]] = None,
    foreign_10d_bil: Optional[float] = None,
    event_warning: Optional[str] = None,
    macro_info: Optional[Dict[str, float]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Chấm điểm hợp lưu (0-100) tại cây nến cuối cùng của chuỗi `candles`.
    Dùng chung cho cả Gợi ý Realtime, Paper Trading và Backtest (không look-ahead).
    """
    if not candles or len(candles) < 60:
        return None

    last = candles[-1]
    prev = candles[-2]
    closes = [c["close"] for c in candles]
    vols = [c["volume"] for c in candles]

    price = float(last["close"])
    prev_close = float(prev["close"])
    if price <= 0 or prev_close <= 0:
        return None

    pct_change = round((price - prev_close) / prev_close * 100, 2)
    ma20 = sum(closes[-20:]) / 20.0
    ma50 = sum(closes[-50:]) / 50.0
    ma20_vol = sum(vols[-21:-1]) / 20.0 if len(vols) >= 21 else (sum(vols[:-1]) / max(1, len(vols) - 1))
    vol_ratio = round((last["volume"] / ma20_vol) if ma20_vol > 0 else 1.0, 2)
    rsi = _compute_rsi(closes, 14)

    # 1. Pattern Forecasting (tối đa +-25 điểm quanh mốc 50)
    score = 50.0
    reasons: List[str] = []
    bull_prob_t5 = 50.0
    bull_prob_t10 = 50.0
    exp_ret_t5 = 0.0
    exp_ret_t10 = 0.0
    avg_sim = 0.0

    if use_pattern:
        pat_res = find_analogous_patterns(
            candles,
            window_size=15,
            forecast_days=10,
            top_k=8,
            ticker=ticker,
        )
        if pat_res.get("ok"):
            s = pat_res["summary"]
            bull_prob_t5 = float(s.get("bullish_prob_t5", 50.0))
            bull_prob_t10 = float(s.get("bullish_prob_t10", 50.0))
            exp_ret_t5 = float(s.get("expected_ret_t5_pct", 0.0))
            exp_ret_t10 = float(s.get("expected_ret_t10_pct", 0.0))
            avg_sim = float(s.get("avg_similarity", 0.0))

            if bull_prob_t5 >= 65 and exp_ret_t5 > 0.8:
                score += 18
                reasons.append(f"Mẫu hình lịch sử cho xác suất tăng T+5 đạt {bull_prob_t5:.0f}% (kỳ vọng {exp_ret_t5:+.2f}%)")
            elif bull_prob_t5 >= 55 and exp_ret_t5 > 0:
                score += 9
                reasons.append(f"Mẫu hình T+5 nghiêng về tăng ({bull_prob_t5:.0f}%, kỳ vọng {exp_ret_t5:+.2f}%)")
            elif bull_prob_t5 <= 40 or exp_ret_t5 < -1.0:
                score -= 15
                reasons.append(f"Mẫu hình lịch sử cảnh báo yếu (xác suất tăng T+5 chỉ {bull_prob_t5:.0f}%)")

            if bull_prob_t10 >= 65 and exp_ret_t10 > 1.5:
                score += 7

    # 2. Xu hướng MA20 & MA50
    if price > ma20 and ma20 > ma50:
        score += 14
        reasons.append("Giá nằm trên MA20 & MA50 (xu hướng tăng trung hạn)")
    elif price > ma20:
        score += 7
        reasons.append("Giá vừa vượt/giữ trên MA20")
    elif price < ma20 and price < ma50:
        score -= 12
        reasons.append("Giá dưới cả MA20 & MA50 (xu hướng yếu)")
    else:
        score -= 4

    # 3. Động lượng RSI(14)
    if 45 <= rsi <= 65:
        score += 8
        reasons.append(f"RSI(14) ở vùng khỏe ({rsi:.1f})")
    elif 30 <= rsi < 45 and pct_change > 0:
        score += 6
        reasons.append(f"RSI(14) hồi phục từ vùng thấp ({rsi:.1f})")
    elif rsi > 75:
        score -= 10
        reasons.append(f"RSI(14) quá mua ({rsi:.1f}), dễ rung lắc")
    elif rsi < 30:
        score -= 5
        reasons.append(f"RSI(14) quá bán ({rsi:.1f})")

    # 4. Dòng tiền & Mẫu hình nến ngày hiện tại
    candle_pat = detect_candle_pattern(
        last["open"], last["high"], last["low"], last["close"],
        prev["open"], prev["close"], vol_ratio
    )
    if candle_pat:
        if candle_pat["trend"] == "TĂNG GIÁ":
            score += 12
            reasons.append(f"Xuất hiện {candle_pat['name']}")
        else:
            score -= 14
            reasons.append(f"Cảnh báo {candle_pat['name']}")
    elif vol_ratio >= 1.3 and pct_change >= 1.5:
        score += 9
        reasons.append(f"Dòng tiền vào mạnh ({vol_ratio:.1f}x MA20, giá {pct_change:+.2f}%)")
    elif vol_ratio >= 1.4 and pct_change <= -2.0:
        score -= 12
        reasons.append(f"Áp lực bán lớn ({vol_ratio:.1f}x MA20, giá {pct_change:+.2f}%)")

    # 5. Sức mạnh Tương đối (Relative Strength vs VN30)
    rs_20 = rs_info["rs_20"] if rs_info else 0.0
    rs_60 = rs_info["rs_60"] if rs_info else 0.0
    if rs_info:
        if rs_20 > 2.0 and rs_60 > 3.0:
            score += 10
            reasons.append(f"RS vượt trội VN30 (1T: {rs_20:+.1f}%, 3T: {rs_60:+.1f}%)")
        elif rs_20 > 0 and rs_60 > 0:
            score += 5
            reasons.append(f"RS khỏe hơn VN30 (1T: {rs_20:+.1f}%, 3T: {rs_60:+.1f}%)")
        elif rs_20 < -2.0 and rs_60 < -2.0:
            score -= 12
            reasons.append(f"RS yếu hơn VN30 (1T: {rs_20:+.1f}%, 3T: {rs_60:+.1f}%)")

    # 6. Chống mua đuổi xa nền (Anti-Chasing: khoảng cách từ giá tới MA20)
    dist_ma20_pct = ((price - ma20) / ma20 * 100.0) if ma20 > 0 else 0.0
    if dist_ma20_pct > 6.5:
        score -= 12
        reasons.append(f"Giá đã chạy xa nền MA20 (+{dist_ma20_pct:.1f}%), tránh mua đuổi")
    elif 0.0 <= dist_ma20_pct <= 4.0 and price > ma50:
        score += 5
        reasons.append(f"Điểm mua sát nền MA20 (+{dist_ma20_pct:.1f}%)")

    # 7. Xu hướng dài hạn của cổ phiếu (MA50 dốc lên & Giá > MA150)
    ma50_prev10 = sum(closes[-60:-10]) / 50.0 if len(closes) >= 60 else ma50
    ma50_rising = ma50 > ma50_prev10
    ma150 = sum(closes[-150:]) / 150.0 if len(closes) >= 150 else ma50
    above_ma150 = price > ma150
    if ma50_rising and above_ma150:
        score += 6
        reasons.append("Xu hướng dài hạn tăng (Giá > MA150, MA50 dốc lên)")
    elif not ma50_rising:
        score -= 8
        reasons.append("MA50 đang hướng xuống (chưa vào pha tăng dài hạn)")

    # 8. Cơ bản Doanh nghiệp (Ưu tiên Point-in-Time BCTC quý nếu đang chạy Time Machine, hoặc Simplize live)
    fund_ok = True
    pe_val = 0.0
    roe_val = 0.0
    ni_g_val = 0.0
    if fund_info:
        if "is_profitable" in fund_info:
            # Point-in-Time BCTC quý thực tế tại ngày `dt`
            ni_g_val = float(fund_info.get("ni_yoy") or 0.0)
            rev_g_val = float(fund_info.get("rev_yoy") or 0.0)
            if not fund_info.get("is_profitable", True):
                fund_ok = False
                score -= 12
                reasons.append(f"BCTC quý ({fund_info.get('pub_date', '')}) thua lỗ")
            else:
                if ni_g_val >= 15.0:
                    score += 7
                    reasons.append(f"LN quý tăng mạnh +{ni_g_val:.1f}% YoY")
                elif ni_g_val > 0.0:
                    score += 3
                    reasons.append(f"LN quý tăng +{ni_g_val:.1f}% YoY")
                elif ni_g_val < -25.0:
                    score -= 7
                    reasons.append(f"LN quý giảm {ni_g_val:.1f}% YoY")
                if rev_g_val >= 10.0:
                    score += 3
        else:
            # Live summary từ Simplize (ROE, P/E, LTM growth)
            pe_val = float(fund_info.get("pe") or 0.0)
            roe_val = float(fund_info.get("roe") or 0.0)
            ni_g_val = float(fund_info.get("net_income_ltm_growth") or 0.0)
            if pe_val <= 0 or pe_val > 45 or roe_val < 5.0:
                fund_ok = False
                score -= 12
                reasons.append(f"Cơ bản yếu / định giá cao (ROE {roe_val:.1f}%, P/E {pe_val:.1f})")
            elif roe_val >= 15.0 and 0 < pe_val <= 22.0:
                score += 6
                reasons.append(f"Cơ bản khỏe (ROE {roe_val:.1f}%, P/E {pe_val:.1f})")
            if ni_g_val > 10.0:
                score += 5
                reasons.append(f"Lợi nhuận 4 quý tăng +{ni_g_val:.1f}%")
            elif ni_g_val < -25.0:
                score -= 6
                reasons.append(f"Lợi nhuận 4 quý giảm {ni_g_val:.1f}%")

    # 9. Dòng tiền Khối ngoại (10 phiên gần nhất, đơn vị tỷ đồng)
    f_10d = float(foreign_10d_bil) if foreign_10d_bil is not None else 0.0
    if foreign_10d_bil is not None:
        if f_10d >= 50.0:
            score += 6
            reasons.append(f"Khối ngoại gom ròng +{f_10d:.1f} tỷ (10 phiên)")
        elif f_10d >= 10.0:
            score += 3
            reasons.append(f"Khối ngoại mua ròng +{f_10d:.1f} tỷ (10 phiên)")
        elif f_10d <= -100.0:
            score -= 8
            reasons.append(f"Khối ngoại xả ròng mạnh {f_10d:.1f} tỷ (10 phiên)")
        elif f_10d <= -30.0:
            score -= 4
            reasons.append(f"Khối ngoại bán ròng {f_10d:.1f} tỷ (10 phiên)")

    # 10. Sự kiện Doanh nghiệp & Vĩ mô (Chỉ hiển thị thông tin tham khảo, giữ nguyên điểm số chuẩn V7)
    event_risk = False
    if event_warning:
        reasons.append(f"[Lưu ý sự kiện] {event_warning}")

    if macro_info:
        usd_chg = float(macro_info.get("usd_chg_20d") or 0.0)
        brent_chg = float(macro_info.get("brent_chg_20d") or 0.0)
        hrc_chg = float(macro_info.get("hrc_chg_20d") or 0.0)
        if usd_chg >= 1.5 and ticker in ("FPT", "CMG", "VHC", "DGC", "GMD", "HAH"):
            reasons.append(f"[Vĩ mô] Tỷ giá USD/VND +{usd_chg:.1f}%")
        if ticker in ("GAS", "PVD", "PVS", "BSR", "PLX", "PVT") and abs(brent_chg) >= 8.0:
            reasons.append(f"[Vĩ mô] Dầu Brent {brent_chg:+.1f}%")
        if ticker in ("HPG", "HSG", "NKG") and abs(hrc_chg) >= 6.0:
            reasons.append(f"[Vĩ mô] Thép HRC {hrc_chg:+.1f}%")

    final_score = int(max(0, min(100, round(score))))

    if final_score >= 72:
        action = "MUA MẠNH"
        action_code = "STRONG_BUY"
        suggested_weight = 25
    elif final_score >= MIN_BUY_SCORE:
        action = "MUA THĂM DÒ"
        action_code = "BUY"
        suggested_weight = 15
    elif final_score >= 45:
        action = "THEO DÕI / NẮM GIỮ"
        action_code = "HOLD"
        suggested_weight = 0
    else:
        action = "TRÁNH / BÁN"
        action_code = "SELL"
        suggested_weight = 0

    stop_loss = round(price * (1 + STOP_LOSS_PCT), 0)
    target_1 = round(price * 1.10, 0)
    target_2 = round(price * (1 + TAKE_PROFIT_PCT), 0)
    buy_zone = f"{round(price * 0.985, 0):,.0f} - {round(price * 1.01, 0):,.0f}"

    if not reasons:
        reasons.append("Diễn biến giá và thanh khoản ở mức trung tính.")

    return {
        "ticker": ticker,
        "company_name": company_name or ticker,
        "sector": sector or "Khác",
        "date": last["time"],
        "price": round(price, 0),
        "pct_change": pct_change,
        "vol_ratio": vol_ratio,
        "rsi": rsi,
        "ma20": round(ma20, 0),
        "ma50": round(ma50, 0),
        "dist_ma20_pct": round(dist_ma20_pct, 2),
        "ma50_rising": ma50_rising,
        "above_ma150": above_ma150,
        "fund_ok": fund_ok,
        "pe": round(pe_val, 2),
        "roe": round(roe_val, 1),
        "ni_growth": round(ni_g_val, 1),
        "foreign_10d_bil": round(f_10d, 1),
        "event_risk": event_risk,
        "event_warning": event_warning or "",
        "rs_20": rs_20,
        "rs_60": rs_60,
        "bull_prob_t5": bull_prob_t5,
        "bull_prob_t10": bull_prob_t10,
        "exp_ret_t5": exp_ret_t5,
        "exp_ret_t10": exp_ret_t10,
        "avg_similarity": avg_sim,
        "score": final_score,
        "action": action,
        "action_code": action_code,
        "suggested_weight_pct": suggested_weight,
        "buy_zone": buy_zone,
        "stop_loss": stop_loss,
        "target_1": target_1,
        "target_2": target_2,
        "reasons": reasons,
    }


def _analyze_one_ticker_live(item: Dict[str, Any], bench_candles: Optional[List[Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
    tk = item["ticker"].upper()
    candles = get_historical_ohlcv(tk, days=730)
    if not candles or len(candles) < 60:
        return None
    rs_info = _compute_relative_strength(candles, bench_candles)
    fund_info = get_fundamental_summary(tk)
    f_map = get_historical_foreign_flow(tk, days=60)
    recent_dates = [c["time"] for c in candles[-10:]]
    f_10d_bil = sum(f_map.get(d, 0.0) for d in recent_dates) / 1e9 if f_map else None

    today_str = _today_vn_str()
    ev_warn = None
    for ev in get_historical_corporate_events(tk):
        if ev["type"] in ("KINDDIV", "STOCKDIV", "RIGHTS", "ISS"):
            try:
                days_to_eff = (datetime.strptime(ev["effective_date"], "%Y-%m-%d") - datetime.strptime(today_str, "%Y-%m-%d")).days
                if 0 <= days_to_eff <= 5:
                    ev_warn = f"Sắp GĐKHQ {ev['desc']} ({ev['effective_date']})"
                    break
            except Exception:
                pass

    usd_map = get_historical_macro_series("VND=X", days=90)
    brent_map = get_historical_macro_series("BZ=F", days=90)
    hrc_map = get_historical_macro_series("HRC=F", days=90)
    macro_info = _compute_macro_info_at(
        usd_map, sorted(usd_map.keys()),
        brent_map, sorted(brent_map.keys()),
        hrc_map, sorted(hrc_map.keys()),
        today_str,
    )

    return score_candles_snapshot(
        ticker=tk,
        candles=candles,
        sector=item.get("sector", ""),
        company_name=item.get("company_name", tk),
        use_pattern=True,
        rs_info=rs_info,
        fund_info=fund_info,
        foreign_10d_bil=f_10d_bil,
        event_warning=ev_warn,
        macro_info=macro_info,
    )


def generate_recommendations(universe: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """Quét toàn bộ danh sách mã và xếp hạng gợi ý đầu tư từ cao xuống thấp."""
    items = universe if universe else DEFAULT_AI_UNIVERSE
    # Đảm bảo đủ độ phủ nếu watchlist người dùng chỉ có 1-2 mã
    seen = {x["ticker"].upper() for x in items}
    merged = list(items)
    for d in DEFAULT_AI_UNIVERSE:
        if d["ticker"] not in seen:
            merged.append(d)
            seen.add(d["ticker"])

    bench_candles = get_historical_ohlcv("E1VFVN30", days=150)
    results: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=12) as executor:
        futures = [executor.submit(_analyze_one_ticker_live, it, bench_candles) for it in merged[:65]]
        for fut in as_completed(futures):
            try:
                res = fut.result()
                if res:
                    results.append(res)
            except Exception as e:
                logger.warning(f"Lỗi phân tích gợi ý: {e}")

    results.sort(key=lambda x: (x["score"], x["exp_ret_t5"]), reverse=True)
    return results


def get_market_context() -> Dict[str, Any]:
    """Trả về bối cảnh thị trường hiện tại: VN30 Regime + Biến động Tỷ giá, Dầu Brent, Thép HRC 20 phiên."""
    bench = get_historical_ohlcv("E1VFVN30", days=150)
    regime = _get_market_regime_from_candles(bench, len(bench) - 1) if bench else "SIDEWAY"
    vn30_price = round(float(bench[-1]["close"]), 0) if bench else 0
    vn30_pct = 0.0
    if bench and len(bench) >= 2 and bench[-2]["close"] > 0:
        vn30_pct = round((bench[-1]["close"] - bench[-2]["close"]) / bench[-2]["close"] * 100, 2)

    today_str = _today_vn_str()
    usd_map = get_historical_macro_series("VND=X", days=90)
    brent_map = get_historical_macro_series("BZ=F", days=90)
    hrc_map = get_historical_macro_series("HRC=F", days=90)
    macro = _compute_macro_info_at(
        usd_map, sorted(usd_map.keys()),
        brent_map, sorted(brent_map.keys()),
        hrc_map, sorted(hrc_map.keys()),
        today_str,
    )
    return {
        "regime": regime,
        "vn30_price": vn30_price,
        "vn30_pct": vn30_pct,
        "usd_chg_20d": macro["usd_chg_20d"],
        "brent_chg_20d": macro["brent_chg_20d"],
        "hrc_chg_20d": macro["hrc_chg_20d"],
    }


# ==============================================================================
# QUỸ ĐẦU TƯ ẢO CỦA AI (PAPER TRADING SANDBOX)
# ==============================================================================

def _default_paper_state() -> Dict[str, Any]:
    return {
        "capital_deposited": 0.0,
        "cash": 0.0,
        "positions": {},   # ticker -> {ticker, qty, avg_price, stop_loss, target_price, buy_date, reason}
        "trades": [],      # [{id, time, ticker, action, qty, price, total, pnl, pnl_pct, reason}]
        "nav_history": [], # [{date, nav, cash, market_value, pnl_pct}]
        "last_run": None,
    }


def _ensure_paper_table() -> bool:
    try:
        from db import get_db_connection
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS ai_paper_state (
                        id INT PRIMARY KEY,
                        state_json TEXT NOT NULL,
                        updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
                    );
                """)
        return True
    except Exception as e:
        logger.debug(f"Không thể khởi tạo bảng ai_paper_state: {e}")
        return False


def _load_paper_state() -> Dict[str, Any]:
    # 1. Ưu tiên đọc từ PostgreSQL (bền vững qua mọi lần restart/rebuild Docker)
    if _ensure_paper_table():
        try:
            from db import get_db_connection
            with get_db_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT state_json FROM ai_paper_state WHERE id = 1;")
                    row = cur.fetchone()
                    if row and row[0]:
                        base = _default_paper_state()
                        base.update(json.loads(row[0]))
                        return base
        except Exception as e:
            logger.debug(f"Lỗi đọc ai_paper_state từ PostgreSQL: {e}")

    # 2. Fallback sang file JSON cục bộ (hoặc migrate sang PostgreSQL nếu có)
    os.makedirs(DATA_DIR, exist_ok=True)
    if os.path.exists(PAPER_STATE_PATH):
        try:
            with open(PAPER_STATE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                base = _default_paper_state()
                base.update(data)
                _save_paper_state(base)
                return base
        except Exception as e:
            logger.warning(f"Không đọc được file paper state, khởi tạo mới: {e}")

    state = _default_paper_state()
    _save_paper_state(state)
    return state


def _save_paper_state(state: Dict[str, Any]) -> None:
    payload = json.dumps(state, ensure_ascii=False, indent=2)
    if _ensure_paper_table():
        try:
            from db import get_db_connection
            with get_db_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO ai_paper_state (id, state_json)
                        VALUES (1, %s)
                        ON CONFLICT (id) DO UPDATE SET
                            state_json = EXCLUDED.state_json,
                            updated_at = CURRENT_TIMESTAMP
                        """,
                        (payload,),
                    )
        except Exception as e:
            logger.debug(f"Lỗi ghi ai_paper_state vào PostgreSQL: {e}")
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(PAPER_STATE_PATH, "w", encoding="utf-8") as f:
            f.write(payload)
    except Exception:
        pass


def fund_paper_portfolio(amount: float, mode: str = "DEPOSIT") -> Dict[str, Any]:
    """
    Cấp vốn cho quỹ AI đầu tư ảo:
    - DEPOSIT: Nạp thêm vốn vào quỹ hiện tại.
    - RESET: Khởi tạo lại quỹ từ đầu với số vốn mới.
    """
    if amount <= 0:
        raise ValueError("Số tiền cấp vốn phải lớn hơn 0.")
    mode_u = mode.strip().upper()
    if mode_u == "RESET":
        state = _default_paper_state()
        state["capital_deposited"] = float(amount)
        state["cash"] = float(amount)
        state["nav_history"].append({
            "date": _today_vn_str(),
            "nav": float(amount),
            "cash": float(amount),
            "market_value": 0.0,
            "pnl_pct": 0.0,
        })
    else:
        state = _load_paper_state()
        state["capital_deposited"] = float(state.get("capital_deposited", 0.0)) + float(amount)
        state["cash"] = float(state.get("cash", 0.0)) + float(amount)

    _save_paper_state(state)
    return get_paper_status()


def sync_paper_from_user_funds() -> Dict[str, Any]:
    """
    Khởi tạo / đồng bộ Quỹ AI Đầu tư ảo dựa trên tài sản thực tế từ tất cả các quỹ của người dùng
    (bao gồm tiền mặt khả dụng = nạp - rút + bán - mua, và toàn bộ cổ phiếu đang nắm giữ).
    """
    from db import ensure_portfolio_schema, get_db_connection, get_portfolio_holdings

    ensure_portfolio_schema()
    total_cash = 0.0
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT
                    COALESCE((SELECT SUM(amount) FROM fund_cash_flows WHERE action='DEPOSIT'), 0)
                    - COALESCE((SELECT SUM(amount) FROM fund_cash_flows WHERE action='WITHDRAW'), 0)
                    + COALESCE((SELECT SUM(CASE WHEN action='BUY' THEN -total_amount ELSE total_amount END) FROM portfolio_transactions), 0)
            """)
            row = cur.fetchone()
            total_cash = max(0.0, float(row[0] or 0.0)) if row else 0.0

    holdings = get_portfolio_holdings()
    merged_pos: Dict[str, Dict[str, Any]] = {}
    for h in holdings:
        tk = h["ticker"].upper()
        qty = int(h["current_qty"])
        avg_p = float(h["avg_buy_price"])
        if qty <= 0:
            continue
        if tk not in merged_pos:
            merged_pos[tk] = {"qty": qty, "cost": qty * avg_p}
        else:
            merged_pos[tk]["qty"] += qty
            merged_pos[tk]["cost"] += qty * avg_p

    positions: Dict[str, Any] = {}
    mkt_val = 0.0
    today_str = _today_vn_str()
    for tk, info in merged_pos.items():
        qty = info["qty"]
        avg_p = round(info["cost"] / qty, 0) if qty > 0 else 0.0
        live_p = get_live_price(tk) or avg_p
        mkt_val += qty * live_p
        positions[tk] = {
            "ticker": tk,
            "qty": qty,
            "avg_price": avg_p,
            "peak_price": round(max(avg_p, live_p), 0),
            "stop_loss": round(avg_p * (1 + STOP_LOSS_PCT), 0),
            "target_price": round(avg_p * (1 + TAKE_PROFIT_PCT), 0),
            "buy_date": today_str,
            "reason": "Đồng bộ từ danh mục thực tế của người dùng",
        }

    total_nav = round(total_cash + mkt_val, 0)
    if total_nav <= 0:
        raise ValueError("Các quỹ của bạn hiện chưa có tiền nạp hoặc cổ phiếu nào để đồng bộ.")

    state = _default_paper_state()
    state["capital_deposited"] = total_nav
    state["cash"] = round(total_cash, 0)
    state["positions"] = positions
    state["nav_history"].append({
        "date": today_str,
        "nav": total_nav,
        "cash": round(total_cash, 0),
        "market_value": round(mkt_val, 0),
        "pnl_pct": 0.0,
    })
    state["last_run"] = _now_vn_str()
    _save_paper_state(state)
    return get_paper_status()


def save_paper_checkpoint() -> Dict[str, Any]:
    """Cắm mốc: Lưu bản sao trạng thái Quỹ AI hiện tại vào id=2 trong ai_paper_state."""
    state = _load_paper_state()
    payload = json.dumps(state, ensure_ascii=False, indent=2)
    if _ensure_paper_table():
        from db import get_db_connection
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO ai_paper_state (id, state_json) VALUES (2, %s) "
                    "ON CONFLICT (id) DO UPDATE SET state_json = EXCLUDED.state_json, updated_at = CURRENT_TIMESTAMP;",
                    (payload,)
                )
            conn.commit()
    return {"ok": True, "message": "Đã cắm mốc trạng thái Quỹ AI thành công!"}


def restore_paper_checkpoint() -> Dict[str, Any]:
    """Reset mốc: Khôi phục trạng thái Quỹ AI từ mốc id=2 về id=1."""
    if _ensure_paper_table():
        from db import get_db_connection
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT state_json FROM ai_paper_state WHERE id = 2;")
                row = cur.fetchone()
                if not row or not row[0]:
                    return {"ok": False, "error": "Chưa có mốc nào được cắm. Hãy bấm 'Cắm mốc' trước!"}
                saved_state = json.loads(row[0])
                _save_paper_state(saved_state)
                return {"ok": True, "message": "Đã khôi phục Quỹ AI về đúng mốc đã cắm!"}
    return {"ok": False, "error": "Không kết nối được Database."}


def get_paper_status() -> Dict[str, Any]:
    """Lấy trạng thái hiện tại của Quỹ AI (Mark-to-Market theo giá thị trường mới nhất)."""
    state = _load_paper_state()
    positions_map = state.get("positions", {})
    enriched_positions = []
    market_value = 0.0
    total_cost = 0.0

    for tk, pos in positions_map.items():
        qty = int(pos["qty"])
        avg_p = float(pos["avg_price"])
        live_p = get_live_price(tk) or avg_p
        pos_val = qty * live_p
        cost_val = qty * avg_p
        pnl = pos_val - cost_val
        pnl_pct = round((pnl / cost_val * 100) if cost_val > 0 else 0.0, 2)
        market_value += pos_val
        total_cost += cost_val
        enriched_positions.append({
            "ticker": tk,
            "qty": qty,
            "avg_price": round(avg_p, 0),
            "live_price": round(live_p, 0),
            "market_value": round(pos_val, 0),
            "pnl": round(pnl, 0),
            "pnl_pct": pnl_pct,
            "stop_loss": round(float(pos.get("stop_loss", avg_p * (1 + STOP_LOSS_PCT))), 0),
            "target_price": round(float(pos.get("target_price", avg_p * (1 + TAKE_PROFIT_PCT))), 0),
            "buy_date": pos.get("buy_date", ""),
            "reason": pos.get("reason", ""),
        })

    cash = float(state.get("cash", 0.0))
    deposited = float(state.get("capital_deposited", 0.0))
    nav = cash + market_value
    total_pnl = nav - deposited
    total_pnl_pct = round((total_pnl / deposited * 100) if deposited > 0 else 0.0, 2)

    sell_trades = [t for t in state.get("trades", []) if t.get("action") == "SELL"]
    win_trades = [t for t in sell_trades if float(t.get("pnl", 0)) > 0]
    win_rate = round((len(win_trades) / len(sell_trades) * 100) if sell_trades else 0.0, 1)

    checkpoint_time = None
    if _ensure_paper_table():
        try:
            from db import get_db_connection
            with get_db_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT updated_at FROM ai_paper_state WHERE id = 2;")
                    r_cp = cur.fetchone()
                    if r_cp and r_cp[0]:
                        checkpoint_time = r_cp[0].astimezone(VN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            pass

    return {
        "ok": True,
        "checkpoint_time": checkpoint_time,
        "capital_deposited": round(deposited, 0),
        "cash": round(cash, 0),
        "market_value": round(market_value, 0),
        "nav": round(nav, 0),
        "total_pnl": round(total_pnl, 0),
        "total_pnl_pct": total_pnl_pct,
        "win_rate": win_rate,
        "closed_trades_count": len(sell_trades),
        "positions": enriched_positions,
        "trades": list(reversed(state.get("trades", [])[-50:])),
        "nav_history": state.get("nav_history", []),
        "last_run": state.get("last_run"),
    }


def run_ai_paper_session(universe: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """
    Chạy 1 phiên giao dịch tự động cho Quỹ AI:
    1. Kiểm tra các vị thế đang giữ -> bán nếu chạm Stop Loss, Take Profit, hoặc điểm suy yếu.
    2. Quét cơ hội mới -> dùng tiền mặt mua các mã đạt điểm hợp lưu >= MIN_BUY_SCORE.
    """
    state = _load_paper_state()
    if float(state.get("capital_deposited", 0.0)) <= 0:
        raise ValueError("Quỹ AI chưa được cấp vốn. Vui lòng cấp vốn ảo trước khi chạy.")

    recs = generate_recommendations(universe)
    rec_by_ticker = {r["ticker"]: r for r in recs}
    positions = state.get("positions", {})
    trades = state.get("trades", [])
    cash = float(state.get("cash", 0.0))
    now_str = _now_vn_str()
    executed_actions = []

    # Tính NAV ước tính để phân bổ tỷ trọng
    est_mkt = 0.0
    for tk, pos in positions.items():
        p = rec_by_ticker[tk]["price"] if tk in rec_by_ticker else (get_live_price(tk) or pos["avg_price"])
        est_mkt += int(pos["qty"]) * float(p)
    current_nav = cash + est_mkt

    # 1. Kiểm tra BÁN trước để thu hồi tiền mặt
    to_sell: List[tuple] = []
    for tk, pos in list(positions.items()):
        rec = rec_by_ticker.get(tk)
        live_p = float(rec["price"]) if rec else float(get_live_price(tk) or pos["avg_price"])
        avg_p = float(pos["avg_price"])
        peak_p = max(float(pos.get("peak_price", avg_p)), live_p)
        pos["peak_price"] = peak_p
        ret = (live_p - avg_p) / avg_p if avg_p > 0 else 0.0
        peak_ret = (peak_p - avg_p) / avg_p if avg_p > 0 else 0.0

        cur_score = rec.get("score", 50) if rec else 50
        sell_reason = None
        if ret <= -0.15:
            sell_reason = f"Cắt lỗ cứng ({ret * 100:.2f}% <= -15%)"
        elif ret <= STOP_LOSS_PCT and cur_score < 50:
            sell_reason = f"Cắt lỗ kết hợp suy yếu ({ret * 100:.2f}%, điểm {cur_score} < 50)"
        elif peak_ret >= 0.10 and live_p <= peak_p * 0.94:
            sell_reason = f"Trailing Stop (-6% từ đỉnh {peak_p:,.0f}, lãi {ret * 100:+.2f}%)"
        elif peak_ret >= 0.08 and rec and live_p < rec.get("ma20", 0):
            sell_reason = f"Chốt lời khi gãy MA20 (lãi {ret * 100:+.2f}%)"

        if sell_reason:
            to_sell.append((tk, pos, live_p, sell_reason))

    for tk, pos, sell_p, sell_reason in to_sell:
        qty = int(pos["qty"])
        gross = qty * sell_p
        fee = round(gross * SELL_FEE_TAX_PCT, 0)
        proceeds = gross - fee
        cost = qty * float(pos["avg_price"])
        pnl = proceeds - cost
        pnl_pct = round((pnl / cost * 100) if cost > 0 else 0.0, 2)
        cash += proceeds
        del positions[tk]

        trade_item = {
            "id": len(trades) + 1,
            "time": now_str,
            "ticker": tk,
            "action": "SELL",
            "qty": qty,
            "price": round(sell_p, 0),
            "total": round(proceeds, 0),
            "fee": fee,
            "pnl": round(pnl, 0),
            "pnl_pct": pnl_pct,
            "reason": sell_reason,
        }
        trades.append(trade_item)
        executed_actions.append(trade_item)

    # 2. Giải ngân MUA mới theo chuẩn V7 (chỉ mua khi VN30 UPTREND, RS > 0, sát nền MA20, tối đa 2 mã/ngành)
    mkt_ctx = get_market_context()
    regime = mkt_ctx.get("regime", "SIDEWAY")
    effective_weight = MAX_POSITION_WEIGHT if current_nav >= 20_000_000 else 0.80
    max_per_pos = current_nav * effective_weight

    ticker_sector_map = {d["ticker"]: d["sector"] for d in DEFAULT_AI_UNIVERSE}
    sector_counts: Dict[str, int] = {}
    for held_tk in positions.keys():
        sec = ticker_sector_map.get(held_tk, "Khác")
        sector_counts[sec] = sector_counts.get(sec, 0) + 1

    buy_candidates = []
    if regime == "UPTREND":
        buy_candidates = [
            r for r in recs
            if r["score"] >= MIN_BUY_SCORE
            and r["ticker"] not in positions
            and r.get("rs_20", 0.0) > 0 and r.get("rs_60", 0.0) > 0
            and r.get("dist_ma20_pct", 0.0) <= 6.5
            and r.get("ma50_rising", False)
            and r.get("above_ma150", False)
            and r.get("fund_ok", True)
        ]

    for cand in buy_candidates:
        if cash < current_nav * 0.05:
            break
        sec = cand.get("sector") or ticker_sector_map.get(cand["ticker"], "Khác")
        if sector_counts.get(sec, 0) >= 2:
            continue
        tk = cand["ticker"]
        price = float(cand["price"])
        if price <= 0:
            continue

        alloc = min(cash * 0.98, max_per_pos)
        raw_lots = int(alloc // (price * LOT_SIZE))
        qty = raw_lots * LOT_SIZE
        if qty < LOT_SIZE:
            continue

        gross_cost = qty * price
        fee = round(gross_cost * BUY_FEE_PCT, 0)
        total_cost = gross_cost + fee
        if total_cost > cash:
            continue
        cash -= total_cost
        sector_counts[sec] = sector_counts.get(sec, 0) + 1
        reason_str = f"V7 ({cand['score']}/100): " + "; ".join(cand["reasons"][:2])
        positions[tk] = {
            "ticker": tk,
            "qty": qty,
            "avg_price": round(price, 0),
            "peak_price": round(price, 0),
            "stop_loss": cand["stop_loss"],
            "target_price": cand["target_2"],
            "buy_date": _today_vn_str(),
            "reason": reason_str,
        }
        trade_item = {
            "id": len(trades) + 1,
            "time": now_str,
            "ticker": tk,
            "action": "BUY",
            "qty": qty,
            "price": round(price, 0),
            "total": round(total_cost, 0),
            "fee": fee,
            "pnl": 0,
            "pnl_pct": 0.0,
            "reason": reason_str,
        }
        trades.append(trade_item)
        executed_actions.append(trade_item)

    # Cập nhật NAV snapshot
    final_mkt = 0.0
    for tk, pos in positions.items():
        p = rec_by_ticker[tk]["price"] if tk in rec_by_ticker else pos["avg_price"]
        final_mkt += int(pos["qty"]) * float(p)
    final_nav = cash + final_mkt
    deposited = float(state.get("capital_deposited", 0.0))
    pnl_pct = round(((final_nav - deposited) / deposited * 100) if deposited > 0 else 0.0, 2)

    today = _today_vn_str()
    nav_hist = state.get("nav_history", [])
    snap = {
        "date": today,
        "nav": round(final_nav, 0),
        "cash": round(cash, 0),
        "market_value": round(final_mkt, 0),
        "pnl_pct": pnl_pct,
    }
    if nav_hist and nav_hist[-1].get("date") == today:
        nav_hist[-1] = snap
    else:
        nav_hist.append(snap)

    state["cash"] = round(cash, 0)
    state["positions"] = positions
    state["trades"] = trades
    state["nav_history"] = nav_hist
    state["last_run"] = now_str
    _save_paper_state(state)

    status = get_paper_status()
    status["executed_actions"] = executed_actions
    return status


# ==============================================================================
# BỘ KHỚP LỆNH THỰC TẾ T+1 & CỖ MÁY THỜI GIAN (ANTI-LOOKAHEAD + REALISTIC FILL)
# ==============================================================================

def _simulate_next_day_fill(
    action: str,
    desired_qty: int,
    next_candle: Dict[str, Any],
    prev_close: float,
) -> Dict[str, Any]:
    """
    Mô phỏng khớp lệnh ở phiên T+1 dựa trên nến thực tế của ngày T+1:
    - Chặn MUA nếu cổ phiếu tăng trần trắng bên bán (lệnh bị từ chối).
    - Chặn BÁN nếu cổ phiếu giảm sàn trắng bên mua (kẹt sàn, không cắt lỗ được).
    - Giới hạn thanh khoản: chỉ khớp tối đa 5% khối lượng phiên T+1 (có thể khớp một phần).
    - Giá khớp dựa trên giá Mở cửa T+1 + trượt giá bất lợi (0.3%), kẹp trong [low, high].
    """
    o = float(next_candle["open"] or next_candle["close"])
    h = float(next_candle["high"] or o)
    l = float(next_candle["low"] or o)
    c = float(next_candle["close"] or o)
    vol = int(next_candle.get("volume", 0))

    pct_from_prev = ((c - prev_close) / prev_close) if prev_close > 0 else 0.0

    # 1. Kiểm tra Trần / Sàn (HOSE ~ +-7%)
    if action == "BUY":
        # Tăng trần và gần như không có giá thấp hơn để mua (trắng bên bán)
        if pct_from_prev >= 0.067 and l >= c * 0.992:
            return {
                "status": "REJECTED_CEILING",
                "filled_qty": 0,
                "fill_price": 0.0,
                "fee": 0.0,
                "note": "Trần trắng bên bán — không khớp được lệnh mua",
            }
    elif action == "SELL":
        # Giảm sàn và gần như không có lực cầu (trắng bên mua)
        if pct_from_prev <= -0.067 and h <= c * 1.008:
            return {
                "status": "REJECTED_FLOOR",
                "filled_qty": 0,
                "fill_price": 0.0,
                "fee": 0.0,
                "note": "Sàn trắng bên mua — bị kẹt hàng không bán được",
            }

    # 2. Kiểm tra thanh khoản tối đa có thể hấp thụ
    max_liq_qty = (int((vol * MAX_VOL_PARTICIPATION) // LOT_SIZE)) * LOT_SIZE
    if max_liq_qty < LOT_SIZE:
        return {
            "status": "REJECTED_LIQUIDITY",
            "filled_qty": 0,
            "fill_price": 0.0,
            "fee": 0.0,
            "note": f"Thanh khoản phiên quá thấp (Vol={vol:,}), không khớp được lô 100",
        }

    filled_qty = min(desired_qty, max_liq_qty)
    status = "FILLED" if filled_qty == desired_qty else "PARTIAL"

    # 3. Tính giá khớp thực tế (Open T+1 + Slippage bất lợi)
    if action == "BUY":
        raw_p = o * (1.0 + SLIPPAGE_PCT)
        fill_p = round(min(h, max(l, raw_p)), 0)
        fee = round(filled_qty * fill_p * BUY_FEE_PCT, 0)
        note = "Khớp đủ" if status == "FILLED" else f"Khớp một phần {filled_qty}/{desired_qty} cp do thanh khoản"
    else:
        raw_p = o * (1.0 - SLIPPAGE_PCT)
        fill_p = round(min(h, max(l, raw_p)), 0)
        fee = round(filled_qty * fill_p * SELL_FEE_TAX_PCT, 0)
        note = "Khớp đủ" if status == "FILLED" else f"Khớp một phần {filled_qty}/{desired_qty} cp do thanh khoản"

    return {
        "status": status,
        "filled_qty": filled_qty,
        "fill_price": fill_p,
        "fee": fee,
        "note": note,
    }


def _load_tm_universe_data(tickers: List[str], lookback_days: int) -> Dict[str, Any]:
    """Tải và cache dữ liệu lịch sử cho Time Machine / Backtest."""
    cache_key = f"{','.join(sorted(tickers))}:{lookback_days}"
    if cache_key in _TM_HISTORY_CACHE:
        return _TM_HISTORY_CACHE[cache_key]

    fetch_days = lookback_days + 120
    history_map: Dict[str, List[Dict[str, Any]]] = {}
    with ThreadPoolExecutor(max_workers=12) as executor:
        futs = {executor.submit(get_historical_ohlcv, tk, fetch_days): tk for tk in tickers}
        for fut in as_completed(futs):
            tk = futs[fut]
            try:
                c = fut.result()
                if c and len(c) >= 90:
                    history_map[tk] = c
            except Exception:
                pass

    bench_candles = get_historical_ohlcv("E1VFVN30", fetch_days)
    q_fund_map: Dict[str, List[Dict[str, Any]]] = {}
    foreign_map: Dict[str, Dict[str, float]] = {}
    events_map: Dict[str, List[Dict[str, str]]] = {}
    with ThreadPoolExecutor(max_workers=12) as executor:
        f_futs = {executor.submit(get_historical_quarterly_fundamentals, tk): tk for tk in history_map.keys()}
        fg_futs = {executor.submit(get_historical_foreign_flow, tk, fetch_days): tk for tk in history_map.keys()}
        ev_futs = {executor.submit(get_historical_corporate_events, tk): tk for tk in history_map.keys()}
        for fut in as_completed(f_futs):
            tk = f_futs[fut]
            try:
                q_fund_map[tk] = fut.result()
            except Exception:
                q_fund_map[tk] = []
        for fut in as_completed(fg_futs):
            tk = fg_futs[fut]
            try:
                foreign_map[tk] = fut.result()
            except Exception:
                foreign_map[tk] = {}
        for fut in as_completed(ev_futs):
            tk = ev_futs[fut]
            try:
                events_map[tk] = fut.result()
            except Exception:
                events_map[tk] = []

    usd_map = get_historical_macro_series("VND=X", fetch_days)
    brent_map = get_historical_macro_series("BZ=F", fetch_days)
    hrc_map = get_historical_macro_series("HRC=F", fetch_days)

    all_dates_set = set()
    for c_list in history_map.values():
        for c in c_list:
            all_dates_set.add(c["time"])
    all_dates = sorted(all_dates_set)

    # Nếu chạy sâu về trước ngày niêm yết E1VFVN30 (2014-10-06), ghép thêm chỉ số đại diện từ rổ Bluechip 2012-2014
    bench_list = list(bench_candles or [])
    if bench_list and all_dates and all_dates[0] < bench_list[0]["time"]:
        first_b_date = bench_list[0]["time"]
        first_b_close = float(bench_list[0]["close"])
        proxy_tickers = [t for t in ("VCB", "CTG", "FPT", "HPG", "VNM", "VIC", "MSN", "SSI") if t in history_map]
        if proxy_tickers:
            px_map = {t: {c["time"]: float(c["close"]) for c in history_map[t]} for t in proxy_tickers}
            # Tính giá trị thô bình quân tại ngày ghép để chuẩn hóa mượt với E1VFVN30
            base_vals = [px_map[t][first_b_date] for t in proxy_tickers if first_b_date in px_map[t] and px_map[t][first_b_date] > 0]
            if base_vals:
                scale = first_b_close / (sum(base_vals) / len(base_vals))
                prefix = []
                for d in all_dates:
                    if d >= first_b_date:
                        break
                    vals = [px_map[t][d] for t in proxy_tickers if d in px_map[t] and px_map[t][d] > 0]
                    if vals:
                        cl = round((sum(vals) / len(vals)) * scale, 2)
                        prefix.append({"time": d, "open": cl, "high": cl, "low": cl, "close": cl, "volume": 0})
                bench_list = prefix + bench_list

    candle_by_tk_date = {
        tk: {c["time"]: idx for idx, c in enumerate(c_list)}
        for tk, c_list in history_map.items()
    }
    bench_by_date = {c["time"]: c["close"] for c in bench_list}

    bundle = {
        "history_map": history_map,
        "q_fund_map": q_fund_map,
        "foreign_map": foreign_map,
        "events_map": events_map,
        "usd_map": usd_map,
        "usd_dates": sorted(usd_map.keys()),
        "brent_map": brent_map,
        "brent_dates": sorted(brent_map.keys()),
        "hrc_map": hrc_map,
        "hrc_dates": sorted(hrc_map.keys()),
        "all_dates": all_dates,
        "candle_by_tk_date": candle_by_tk_date,
        "bench_candles": bench_list,
        "bench_idx_by_date": {c["time"]: i for i, c in enumerate(bench_list)},
        "bench_by_date": bench_by_date,
    }
    _TM_HISTORY_CACHE[cache_key] = bundle
    return bundle


def _compute_macro_info_at(
    usd_map: Dict[str, float],
    usd_dates: List[str],
    brent_map: Dict[str, float],
    brent_dates: List[str],
    hrc_map: Dict[str, float],
    hrc_dates: List[str],
    dt: str,
) -> Dict[str, float]:
    """Tính biến động Tỷ giá USD/VND, Giá dầu Brent & Giá thép HRC 20 phiên gần nhất tính đến ngày `dt` (không look-ahead)."""
    def _chg20(m: Dict[str, float], d_list: List[str]) -> float:
        if not d_list:
            return 0.0
        idx = bisect_right(d_list, dt) - 1
        if idx >= 20:
            cur = m[d_list[idx]]
            prev = m[d_list[idx - 20]]
            if prev > 0:
                return (cur - prev) / prev * 100.0
        return 0.0

    return {
        "usd_chg_20d": round(_chg20(usd_map, usd_dates), 2),
        "brent_chg_20d": round(_chg20(brent_map, brent_dates), 2),
        "hrc_chg_20d": round(_chg20(hrc_map, hrc_dates), 2),
    }


def _get_market_regime_from_candles(bench_candles: List[Dict[str, Any]], end_idx: int) -> str:
    """
    Xác định trạng thái thị trường chung (VN30) tại phiên `end_idx` (chỉ dùng dữ liệu <= end_idx):
    - UPTREND: Giá > MA50 và MA20 > MA50 (xu hướng tăng xác nhận, tránh bull-trap)
    - DOWNTREND: Giá < MA20 và Giá < MA50 -> Đứng ngoài giữ tiền mặt
    - SIDEWAY: Trung tính -> Hạn chế giải ngân
    """
    if not bench_candles or end_idx < 50:
        return "SIDEWAY"
    closes = [float(c["close"]) for c in bench_candles[max(0, end_idx - 55) : end_idx + 1]]
    if len(closes) < 50:
        return "SIDEWAY"
    cur = closes[-1]
    ma20 = sum(closes[-20:]) / 20.0
    ma50 = sum(closes[-50:]) / 50.0
    if cur > ma50 and ma20 > ma50:
        return "UPTREND"
    if cur < ma20 and cur < ma50:
        return "DOWNTREND"
    return "SIDEWAY"


def _save_tm_state(state: Dict[str, Any]) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(TIME_MACHINE_STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def _load_tm_state() -> Optional[Dict[str, Any]]:
    if not os.path.exists(TIME_MACHINE_STATE_PATH):
        return None
    try:
        with open(TIME_MACHINE_STATE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _build_tm_response(state: Dict[str, Any]) -> Dict[str, Any]:
    initial_capital = float(state["initial_capital"])
    cash = float(state["cash"])
    positions = state["positions"]
    last_prices = state.get("last_prices", {})
    equity_curve = state.get("equity_curve", [])
    trades = state.get("trades", [])

    mkt_val = 0.0
    pos_list = []
    for tk, pos in positions.items():
        cur_p = float(last_prices.get(tk, pos["avg_price"]))
        qty = int(pos["qty"])
        avg_p = float(pos["avg_price"])
        val = qty * cur_p
        cost = qty * avg_p
        pnl = val - cost
        pnl_pct = round((pnl / cost * 100) if cost > 0 else 0.0, 2)
        mkt_val += val
        pos_list.append({
            "ticker": tk,
            "qty": qty,
            "avg_price": round(avg_p, 0),
            "cur_price": round(cur_p, 0),
            "market_value": round(val, 0),
            "pnl": round(pnl, 0),
            "pnl_pct": pnl_pct,
            "entry_date": pos.get("entry_date", ""),
        })

    nav = cash + mkt_val
    ret_pct = round(((nav - initial_capital) / initial_capital * 100) if initial_capital > 0 else 0.0, 2)
    bench_ret_pct = 0.0
    if equity_curve and equity_curve[-1].get("bench_nav"):
        bench_ret_pct = round((equity_curve[-1]["bench_nav"] - initial_capital) / initial_capital * 100, 2)

    sell_filled = [t for t in trades if t["action"] == "SELL" and t["status"] in ("FILLED", "PARTIAL")]
    wins = [t for t in sell_filled if t.get("pnl", 0) > 0]
    win_rate = round((len(wins) / len(sell_filled) * 100) if sell_filled else 0.0, 1)
    rejected_cnt = len([t for t in trades if str(t.get("status", "")).startswith("REJECTED")])

    test_dates = state["test_dates"]
    cur_idx = int(state["cursor_idx"])

    checkpoint_time = None
    if _ensure_paper_table():
        try:
            from db import get_db_connection
            with get_db_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT updated_at FROM ai_paper_state WHERE id = 2;")
                    r_cp = cur.fetchone()
                    if r_cp and r_cp[0]:
                        checkpoint_time = r_cp[0].astimezone(VN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            pass

    return {
        "ok": True,
        "checkpoint_time": checkpoint_time,
        "status": "FINISHED" if cur_idx >= len(test_dates) - 1 else "RUNNING",
        "current_date": test_dates[cur_idx] if cur_idx < len(test_dates) else test_dates[-1],
        "start_date": test_dates[0],
        "end_date": test_dates[-1],
        "step": cur_idx + 1,
        "total_steps": len(test_dates),
        "summary": {
            "initial_capital": round(initial_capital, 0),
            "nav": round(nav, 0),
            "cash": round(cash, 0),
            "market_value": round(mkt_val, 0),
            "total_profit": round(nav - initial_capital, 0),
            "total_return_pct": ret_pct,
            "bench_return_pct": bench_ret_pct,
            "alpha_pct": round(ret_pct - bench_ret_pct, 2),
            "max_drawdown_pct": round(float(state.get("max_drawdown_pct", 0.0)), 2),
            "win_rate": win_rate,
            "total_fees": round(float(state.get("total_fees", 0.0)), 0),
            "filled_trades": len([t for t in trades if t["status"] in ("FILLED", "PARTIAL")]),
            "rejected_orders": rejected_cnt,
        },
        "positions": pos_list,
        "pending_orders": state.get("pending_orders", []),
        "equity_curve": equity_curve,
        "trades": list(reversed(trades)),
    }


def start_time_machine(
    initial_capital: float = 100_000_000.0,
    lookback_days: int = 180,
    tickers: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Khởi tạo phiên Cỗ máy thời gian tại một mốc quá khứ (AI hoàn toàn không biết tương lai)."""
    if initial_capital <= 0:
        raise ValueError("Vốn giả lập phải lớn hơn 0.")

    target_tickers = [t.upper() for t in (tickers or [d["ticker"] for d in DEFAULT_AI_UNIVERSE])]
    bundle = _load_tm_universe_data(target_tickers, lookback_days)
    all_dates = bundle["all_dates"]
    if len(all_dates) < 80:
        raise ValueError("Chuỗi ngày lịch sử quá ngắn để khởi tạo Cỗ máy thời gian.")

    start_idx = max(65, len(all_dates) - int(lookback_days * 0.7))
    test_dates = all_dates[start_idx:]

    bench_start = None
    for d in test_dates:
        if d in bundle["bench_by_date"] and bundle["bench_by_date"][d] > 0:
            bench_start = bundle["bench_by_date"][d]
            break

    state = {
        "tickers": list(bundle["history_map"].keys()),
        "lookback_days": lookback_days,
        "test_dates": test_dates,
        "cursor_idx": 0,
        "initial_capital": float(initial_capital),
        "cash": float(initial_capital),
        "positions": {},
        "pending_orders": [],
        "trades": [],
        "equity_curve": [{
            "time": test_dates[0],
            "ai_nav": round(initial_capital, 0),
            "bench_nav": round(initial_capital, 0) if bench_start else None,
        }],
        "last_prices": {},
        "peak_nav": float(initial_capital),
        "max_drawdown_pct": 0.0,
        "total_fees": 0.0,
        "bench_start": bench_start,
    }
    _save_tm_state(state)
    return _build_tm_response(state)


def get_time_machine_status() -> Dict[str, Any]:
    state = _load_tm_state()
    if not state:
        return {"ok": False, "error": "Chưa khởi tạo phiên Cỗ máy thời gian nào."}
    return _build_tm_response(state)


def step_time_machine(steps: int = 1) -> Dict[str, Any]:
    """
    Tiến tới phía trước N phiên trong Cỗ máy thời gian:
    1. Đem các lệnh chờ (đặt cuối phiên T) ra khớp trên nến thực tế của phiên T+1 (có Trần/Sàn, Thanh khoản, Trượt giá, Phí/Thuế).
    2. Chỉ đọc dữ liệu lịch sử <= ngày hiện tại để AI phân tích và đặt lệnh chờ cho phiên kế tiếp.
    """
    state = _load_tm_state()
    if not state:
        raise ValueError("Chưa khởi tạo Cỗ máy thời gian. Vui lòng bấm Bắt đầu trước.")

    test_dates = state["test_dates"]
    if state["cursor_idx"] >= len(test_dates) - 1:
        return _build_tm_response(state)

    bundle = _load_tm_universe_data(state["tickers"], int(state["lookback_days"]))
    history_map = bundle["history_map"]
    q_fund_map = bundle.get("q_fund_map", {})
    foreign_map = bundle.get("foreign_map", {})
    events_map = bundle.get("events_map", {})
    usd_map = bundle.get("usd_map", {})
    usd_dates = bundle.get("usd_dates", [])
    brent_map = bundle.get("brent_map", {})
    brent_dates = bundle.get("brent_dates", [])
    hrc_map = bundle.get("hrc_map", {})
    hrc_dates = bundle.get("hrc_dates", [])
    candle_by_tk_date = bundle["candle_by_tk_date"]
    bench_candles = bundle.get("bench_candles", [])
    bench_idx_by_date = bundle.get("bench_idx_by_date", {})
    bench_by_date = bundle["bench_by_date"]

    steps_to_run = max(1, min(steps, (len(test_dates) - 1) - int(state["cursor_idx"])))
    cash = float(state["cash"])
    positions = state["positions"]
    pending_orders = state.get("pending_orders", [])
    trades = state["trades"]
    equity_curve = state["equity_curve"]
    last_prices = state.get("last_prices", {})
    peak_nav = float(state.get("peak_nav", state["initial_capital"]))
    max_dd = float(state.get("max_drawdown_pct", 0.0))
    total_fees = float(state.get("total_fees", 0.0))
    bench_start = state.get("bench_start")

    for _ in range(steps_to_run):
        state["cursor_idx"] += 1
        step_idx = int(state["cursor_idx"])
        dt = test_dates[step_idx]

        # A. KHỚP CÁC LỆNH CHỜ TỪ PHIÊN TRƯỚC TRÊN NẾN THỰC TẾ NGÀY `dt`
        new_pending_next = []
        for order in pending_orders:
            tk = order["ticker"]
            c_list = history_map.get(tk, [])
            idx = candle_by_tk_date.get(tk, {}).get(dt)
            if idx is None or idx < 1:
                continue
            today_candle = c_list[idx]
            prev_close = float(c_list[idx - 1]["close"])

            fill = _simulate_next_day_fill(order["action"], int(order["qty"]), today_candle, prev_close)
            status = fill["status"]

            if status in ("FILLED", "PARTIAL"):
                f_qty = int(fill["filled_qty"])
                f_price = float(fill["fill_price"])
                fee = float(fill["fee"])
                total_fees += fee

                if order["action"] == "BUY":
                    total_cost = f_qty * f_price + fee
                    if total_cost > cash:
                        # Điều chỉnh lại số lô theo tiền mặt thực có
                        max_q = int((cash / (f_price * (1.0 + BUY_FEE_PCT))) // LOT_SIZE) * LOT_SIZE
                        if max_q < LOT_SIZE:
                            trades.append({
                                "date": dt, "ticker": tk, "action": "BUY", "qty": order["qty"],
                                "price": f_price, "fee": 0, "pnl": 0, "pnl_pct": 0.0,
                                "status": "REJECTED_CASH", "reason": "Không đủ tiền mặt sau trượt giá",
                            })
                            continue
                        f_qty = max_q
                        fee = round(f_qty * f_price * BUY_FEE_PCT, 0)
                        total_cost = f_qty * f_price + fee
                        status = "PARTIAL"

                    cash -= total_cost
                    positions[tk] = {
                        "qty": f_qty,
                        "avg_price": f_price,
                        "entry_step": step_idx,
                        "entry_date": dt,
                    }
                    trades.append({
                        "date": dt, "ticker": tk, "action": "BUY", "qty": f_qty,
                        "price": f_price, "fee": fee, "pnl": 0, "pnl_pct": 0.0,
                        "status": status, "reason": f"{order['reason']} ({fill['note']})",
                    })
                elif order["action"] == "SELL" and tk in positions:
                    pos = positions[tk]
                    sell_qty = min(f_qty, int(pos["qty"]))
                    proceeds = sell_qty * f_price - fee
                    cost = sell_qty * float(pos["avg_price"])
                    pnl = proceeds - cost
                    pnl_pct = round((pnl / cost * 100) if cost > 0 else 0.0, 2)
                    cash += proceeds

                    if sell_qty >= int(pos["qty"]):
                        del positions[tk]
                    else:
                        pos["qty"] = int(pos["qty"]) - sell_qty

                    trades.append({
                        "date": dt, "ticker": tk, "action": "SELL", "qty": sell_qty,
                        "price": f_price, "fee": fee, "pnl": round(pnl, 0), "pnl_pct": pnl_pct,
                        "status": status, "reason": f"{order['reason']} ({fill['note']})",
                    })
            else:
                # Lệnh bị từ chối do Trần / Sàn / Thanh khoản
                trades.append({
                    "date": dt, "ticker": tk, "action": order["action"], "qty": order["qty"],
                    "price": 0, "fee": 0, "pnl": 0, "pnl_pct": 0.0,
                    "status": status, "reason": f"{order['reason']} — {fill['note']}",
                })

        # B. CHẤM ĐIỂM CHỈ DÙNG DỮ LIỆU <= NGÀY `dt` (ANTI-LOOKAHEAD TUYỆT ĐỐI)
        b_idx = bench_idx_by_date.get(dt)
        if b_idx is None and bench_candles:
            for j in range(len(bench_candles) - 1, -1, -1):
                if bench_candles[j]["time"] <= dt:
                    b_idx = j
                    break
        bench_slice = bench_candles[: b_idx + 1] if b_idx is not None else None
        regime_today = _get_market_regime_from_candles(bench_candles, b_idx) if b_idx is not None else "SIDEWAY"
        macro_today = _compute_macro_info_at(usd_map, usd_dates, brent_map, brent_dates, hrc_map, hrc_dates, dt)
        dt_obj = datetime.strptime(dt, "%Y-%m-%d")

        today_scores: Dict[str, Dict[str, Any]] = {}
        ticker_sector_map = {d["ticker"]: d["sector"] for d in DEFAULT_AI_UNIVERSE}
        for tk, c_list in history_map.items():
            idx = candle_by_tk_date[tk].get(dt)
            if idx is None or idx < 60:
                continue
            last_prices[tk] = float(c_list[idx]["close"])
            if regime_today != "UPTREND" and tk not in positions:
                continue
            use_pat = (regime_today == "UPTREND") and (step_idx % 5 == 0)
            win_start = max(0, idx - 260)
            tk_slice = c_list[win_start : idx + 1]
            rs_info = _compute_relative_strength(tk_slice, bench_slice)

            # Point-in-Time BCTC quý: chỉ dùng các quý có pub_date <= dt
            q_list = q_fund_map.get(tk, [])
            pub_qs = [q for q in q_list if q.get("pub_date", "9999") <= dt]
            pit_fund = None
            if pub_qs:
                latest_q = pub_qs[-1]
                ni_q = float(latest_q.get("net_profit") or 0.0)
                ni_ltm = sum(float(x.get("net_profit") or 0.0) for x in pub_qs[-4:])
                ni_yoy = 0.0
                rev_yoy = 0.0
                if len(pub_qs) >= 5:
                    prev_q = pub_qs[-5]
                    p_ni = float(prev_q.get("net_profit") or 0.0)
                    p_rev = float(prev_q.get("revenue") or 0.0)
                    if abs(p_ni) > 1e6:
                        ni_yoy = ((ni_q - p_ni) / abs(p_ni)) * 100.0
                    if abs(p_rev) > 1e6:
                        rev_yoy = ((float(latest_q.get("revenue") or 0.0) - p_rev) / abs(p_rev)) * 100.0
                pit_fund = {
                    "pub_date": latest_q.get("pub_date", ""),
                    "ni_q": ni_q,
                    "ni_ltm": ni_ltm,
                    "ni_yoy": round(ni_yoy, 2),
                    "rev_yoy": round(rev_yoy, 2),
                    "is_profitable": (ni_q > 0 and ni_ltm > 0),
                }

            f_dict = foreign_map.get(tk)
            f_10d_bil = None
            if f_dict:
                f_10d_bil = sum(f_dict.get(c["time"], 0.0) for c in tk_slice[-10:]) / 1e9

            # Point-in-Time Sự kiện quyền: chỉ xét các sự kiện đã công bố <= dt và sắp GĐKHQ trong 0..5 ngày
            ev_warn = None
            for ev in events_map.get(tk, []):
                if ev.get("disclosure_date", "9999") <= dt and ev.get("type") in ("KINDDIV", "STOCKDIV", "RIGHTS", "ISS"):
                    try:
                        days_to_eff = (datetime.strptime(ev["effective_date"], "%Y-%m-%d") - dt_obj).days
                        if 0 <= days_to_eff <= 5:
                            ev_warn = f"Sắp GĐKHQ {ev['desc']} ({ev['effective_date']})"
                            break
                    except Exception:
                        pass

            sc = score_candles_snapshot(
                ticker=tk,
                candles=tk_slice,
                sector=ticker_sector_map.get(tk, "Khác"),
                use_pattern=use_pat,
                rs_info=rs_info,
                fund_info=pit_fund,
                foreign_10d_bil=f_10d_bil,
                event_warning=ev_warn,
                macro_info=macro_today,
            )
            if sc:
                today_scores[tk] = sc

        # C. ĐẶT LỆNH CHỜ CHO PHIÊN T+1 (CHỈ KHI CHƯA PHẢI NGÀY CUỐI)
        pending_orders = []
        if step_idx < len(test_dates) - 1:
            for tk, pos in positions.items():
                cur_p = last_prices.get(tk, pos["avg_price"])
                avg_p = float(pos["avg_price"])
                peak_p = max(float(pos.get("peak_price", avg_p)), cur_p)
                pos["peak_price"] = peak_p
                ret = (cur_p - avg_p) / avg_p if avg_p > 0 else 0.0
                peak_ret = (peak_p - avg_p) / avg_p if avg_p > 0 else 0.0

                if step_idx - int(pos["entry_step"]) < 3:
                    continue
                sc = today_scores.get(tk)
                cur_score = sc["score"] if sc else 50
                sell_reason = None
                if ret <= -0.15:
                    sell_reason = f"Cắt lỗ cứng ({ret * 100:.1f}%)"
                elif ret <= STOP_LOSS_PCT and cur_score < 50:
                    sell_reason = f"Cắt lỗ suy yếu ({ret * 100:.1f}%, điểm {cur_score})"
                elif peak_ret >= 0.10 and cur_p <= peak_p * 0.94:
                    sell_reason = f"Trailing Stop (-6% từ đỉnh, lãi {ret * 100:+.1f}%)"
                elif peak_ret >= 0.08 and sc and cur_p < sc["ma20"]:
                    sell_reason = f"Chốt lời gãy MA20 (lãi {ret * 100:+.1f}%)"
                if sell_reason:
                    pending_orders.append({
                        "ticker": tk, "action": "SELL", "qty": int(pos["qty"]),
                        "ref_price": round(cur_p, 0), "reason": sell_reason,
                    })

            mkt_val_est = sum(int(pos["qty"]) * last_prices.get(tk, pos["avg_price"]) for tk, pos in positions.items())
            nav_est = cash + mkt_val_est
            # Với vốn nhỏ (<20tr), cho phép tỷ trọng linh hoạt hơn để đủ mua tối thiểu 1 lô 100 cp
            effective_weight = MAX_POSITION_WEIGHT if nav_est >= 20_000_000 else 0.80
            max_pos_val = nav_est * effective_weight
            planned_cash = cash

            # Yếu tố 1: Chỉ giải ngân khi VN30 ở pha UPTREND xác nhận (Giá > MA50 và MA20 > MA50)
            regime = _get_market_regime_from_candles(bench_candles, b_idx) if b_idx is not None else "SIDEWAY"
            min_buy_req = MIN_BUY_SCORE if regime == "UPTREND" else 999

            # Sóng ngành (Sector Momentum): tính RS trung bình 20 phiên theo từng ngành
            sec_rs_acc: Dict[str, List[float]] = {}
            for s in today_scores.values():
                sec_rs_acc.setdefault(s.get("sector", "Khác"), []).append(s.get("rs_20", 0.0))
            sector_momentum = {k: (sum(v) / len(v)) for k, v in sec_rs_acc.items() if v}

            # Đếm số mã đang giữ theo từng ngành để chống dồn 1 ngành (MAX_PER_SECTOR = 2)
            sector_counts: Dict[str, int] = {}
            for held_tk in positions.keys():
                sec_name = ticker_sector_map.get(held_tk, "Khác")
                sector_counts[sec_name] = sector_counts.get(sec_name, 0) + 1

            # Yếu tố 2, 3, 4: RS khỏe hơn VN30 + Không mua đuổi (>6.5%) + Xu hướng dài hạn (MA50 dốc lên & Giá > MA150)
            candidates = sorted(
                [
                    s for s in today_scores.values()
                    if s["score"] >= min_buy_req
                    and s["ticker"] not in positions
                    and (s.get("rs_20", 0.0) > 0 and s.get("rs_60", 0.0) > 0)
                    and s.get("dist_ma20_pct", 0.0) <= 6.5
                    and s.get("ma50_rising", False)
                    and s.get("above_ma150", False)
                    and s.get("fund_ok", True)
                    and not s.get("event_risk", False)
                ],
                key=lambda x: (x["score"], sector_momentum.get(x.get("sector", "Khác"), 0.0), x.get("rs_60", 0.0)),
                reverse=True,
            )
            for cand in candidates:
                if planned_cash < nav_est * 0.05:
                    break
                sec_name = cand.get("sector", "Khác")
                if sector_counts.get(sec_name, 0) >= 2:
                    continue
                tk = cand["ticker"]
                price = float(cand["price"])
                alloc = min(planned_cash * 0.98, max_pos_val)
                qty = int(alloc // (price * LOT_SIZE)) * LOT_SIZE
                if qty < LOT_SIZE:
                    continue
                sector_counts[sec_name] = sector_counts.get(sec_name, 0) + 1
                planned_cash -= qty * price * (1.0 + BUY_FEE_PCT)
                pending_orders.append({
                    "ticker": tk, "action": "BUY", "qty": qty,
                    "ref_price": round(price, 0), "reason": f"Điểm {cand['score']}/100 ({cand['action']})",
                })

        # D. GHI NHẬN ĐƯỜNG CONG NAV CUỐI NGÀY `dt`
        mkt_val = sum(int(pos["qty"]) * last_prices.get(tk, pos["avg_price"]) for tk, pos in positions.items())
        nav = cash + mkt_val
        if nav > peak_nav:
            peak_nav = nav
        dd = ((nav - peak_nav) / peak_nav * 100) if peak_nav > 0 else 0.0
        if dd < max_dd:
            max_dd = dd

        bench_nav = None
        if bench_start and dt in bench_by_date:
            bench_nav = round(float(state["initial_capital"]) * (bench_by_date[dt] / bench_start), 0)

        equity_curve.append({
            "time": dt,
            "ai_nav": round(nav, 0),
            "bench_nav": bench_nav,
        })

    state["cash"] = round(cash, 0)
    state["positions"] = positions
    state["pending_orders"] = pending_orders
    state["trades"] = trades
    state["equity_curve"] = equity_curve
    state["last_prices"] = last_prices
    state["peak_nav"] = peak_nav
    state["max_drawdown_pct"] = max_dd
    state["total_fees"] = total_fees
    _save_tm_state(state)

    return _build_tm_response(state)


def run_ai_backtest(
    initial_capital: float = 100_000_000.0,
    lookback_days: int = 180,
    tickers: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Chạy nhanh toàn bộ quá trình mô phỏng từ đầu đến hiện tại bằng Cỗ máy thời gian
    (áp dụng đầy đủ khớp lệnh T+1, Trần/Sàn, Thanh khoản, Trượt giá & Phí/Thuế).
    """
    tm = start_time_machine(initial_capital=initial_capital, lookback_days=lookback_days, tickers=tickers)
    remaining = max(0, int(tm["total_steps"]) - int(tm["step"]))
    if remaining > 0:
        tm = step_time_machine(steps=remaining)
    s = tm["summary"]
    checkpoint_time = None
    if _ensure_paper_table():
        try:
            from db import get_db_connection
            with get_db_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT updated_at FROM ai_paper_state WHERE id = 2;")
                    r_cp = cur.fetchone()
                    if r_cp and r_cp[0]:
                        checkpoint_time = r_cp[0].astimezone(VN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            pass

    return {
        "ok": True,
        "checkpoint_time": checkpoint_time,
        "summary": {
            "initial_capital": s["initial_capital"],
            "final_nav": s["nav"],
            "total_profit": s["total_profit"],
            "total_return_pct": s["total_return_pct"],
            "bench_return_pct": s["bench_return_pct"],
            "alpha_pct": s["alpha_pct"],
            "max_drawdown_pct": s["max_drawdown_pct"],
            "win_rate": s["win_rate"],
            "total_trades": s["filled_trades"],
            "closed_trades": s["filled_trades"],
            "rejected_orders": s["rejected_orders"],
            "total_fees": s["total_fees"],
            "start_date": tm["start_date"],
            "end_date": tm["end_date"],
        },
        "equity_curve": tm["equity_curve"],
        "trades": tm["trades"],
    }

