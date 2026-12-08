import math
from typing import List, Dict, Any, Tuple
from datetime import datetime, timedelta


def _compute_ma20_volumes(candles: List[Dict[str, Any]]) -> List[float]:
    """Tính trung bình khối lượng 20 phiên trượt cho từng điểm."""
    ma_vols = []
    for i in range(len(candles)):
        start = max(0, i - 19)
        window = [candles[j]["volume"] for j in range(start, i + 1)]
        avg = sum(window) / len(window) if window else 1.0
        ma_vols.append(avg if avg > 0 else 1.0)
    return ma_vols


def _encode_window(candles: List[Dict[str, Any]], ma_vols: List[float], start_idx: int, window_size: int) -> List[float]:
    """
    Mã hóa một cửa sổ N cây nến thành vector đặc trưng bất biến theo thị giá:
    - Hình thái nến: thân nến (tâm lý mua/bán), râu trên (áp lực chốt lời), râu dưới (lực đỡ cầu)
    - Xu hướng giá tương đối từ đầu cửa sổ
    - Tỷ lệ đột biến khối lượng so với MA20
    """
    vec: List[float] = []
    base_close = candles[start_idx]["close"] or 1.0

    for offset in range(window_size):
        idx = start_idx + offset
        c = candles[idx]
        o = c["open"] or c["close"] or 1.0
        h = c["high"]
        l = c["low"]
        cl = c["close"]

        body_pct = (cl - o) / o
        upper_wick_pct = (h - max(o, cl)) / o
        lower_wick_pct = (min(o, cl) - l) / o
        trend_pct = (cl - base_close) / base_close
        vol_ratio = min(3.0, math.log1p(c["volume"] / ma_vols[idx])) * 0.05

        vec.extend([
            body_pct * 2.0,       # Nhấn mạnh tâm lý thân nến
            upper_wick_pct,
            lower_wick_pct,
            trend_pct * 1.5,      # Nhấn mạnh cấu trúc xu hướng
            vol_ratio
        ])
    return vec


def _cosine_similarity(v1: List[float], v2: List[float]) -> float:
    dot = sum(a * b for a, b in zip(v1, v2))
    norm1 = math.sqrt(sum(a * a for a in v1))
    norm2 = math.sqrt(sum(b * b for b in v2))
    if norm1 == 0 or norm2 == 0:
        return 0.0
    return dot / (norm1 * norm2)


def _next_business_days(last_date_str: str, count: int) -> List[str]:
    """Sinh danh sách ngày giao dịch tiếp theo (bỏ Thứ 7, Chủ nhật)."""
    dt = datetime.strptime(last_date_str, "%Y-%m-%d")
    res = []
    while len(res) < count:
        dt += timedelta(days=1)
        if dt.weekday() < 5:
            res.append(dt.strftime("%Y-%m-%d"))
    return res


def compute_market_regimes(index_candles: List[Dict[str, Any]]) -> Dict[str, str]:
    """
    Phân loại trạng thái thị trường (UPTREND / DOWNTREND / SIDEWAY) theo từng ngày
    dựa trên tương quan Giá đóng cửa với MA20 và MA50 của VN-Index.
    """
    regimes: Dict[str, str] = {}
    closes = [c["close"] for c in index_candles]
    for i, c in enumerate(index_candles):
        if i < 20:
            regimes[c["time"]] = "SIDEWAY"
            continue
        ma20 = sum(closes[i - 19 : i + 1]) / 20.0
        ma50 = sum(closes[max(0, i - 49) : i + 1]) / min(50, i + 1)
        cl = closes[i]
        if cl > ma20 and ma20 >= ma50:
            regimes[c["time"]] = "UPTREND"
        elif cl < ma20 and ma20 <= ma50:
            regimes[c["time"]] = "DOWNTREND"
        else:
            regimes[c["time"]] = "SIDEWAY"
    return regimes


def find_analogous_patterns(
    candles: List[Dict[str, Any]],
    window_size: int = 15,
    forecast_days: int = 10,
    top_k: int = 5,
    ticker: str = "",
    peer_candles_map: Dict[str, List[Dict[str, Any]]] = None,
    regime_map: Dict[str, str] = None,
    filter_regime: bool = False
) -> Dict[str, Any]:
    """
    Tìm Top K mô hình nến tương đương trong lịch sử (chính nó hoặc cùng ngành)
    và tính xác suất / đường dự phóng T+1..T+forecast_days.
    """
    total = len(candles)
    if total < window_size + forecast_days + 20:
        return {
            "ok": False,
            "error": f"Không đủ dữ liệu lịch sử (cần tối thiểu {window_size + forecast_days + 20} phiên, hiện có {total})."
        }

    ma_vols = _compute_ma20_volumes(candles)
    current_start = total - window_size
    current_vec = _encode_window(candles, ma_vols, current_start, window_size)
    last_candle = candles[-1]
    last_close = last_candle["close"]

    # Danh sách các chuỗi nguồn để quét: (tên_mã, danh_sách_nến, ma_vols, max_start)
    sources: List[Tuple[str, List[Dict[str, Any]], List[float], int]] = [
        (ticker or "SELF", candles, ma_vols, total - window_size - forecast_days - 1)
    ]
    if peer_candles_map:
        for p_tk, p_candles in peer_candles_map.items():
            if len(p_candles) >= window_size + forecast_days + 20:
                p_ma = _compute_ma20_volumes(p_candles)
                sources.append((p_tk, p_candles, p_ma, len(p_candles) - window_size - forecast_days - 1))

    current_regime = regime_map.get(last_candle["time"], "SIDEWAY") if regime_map else "UNKNOWN"

    candidates: List[Tuple[float, str, int, List[Dict[str, Any]]]] = []
    for src_tk, src_candles, src_ma, max_hist_start in sources:
        for i in range(max_hist_start + 1):
            if filter_regime and regime_map:
                end_date = src_candles[i + window_size - 1]["time"]
                if regime_map.get(end_date) != current_regime:
                    continue
            hist_vec = _encode_window(src_candles, src_ma, i, window_size)
            sim = _cosine_similarity(current_vec, hist_vec)
            candidates.append((sim, src_tk, i, src_candles))

    candidates.sort(key=lambda x: x[0], reverse=True)

    # Lọc các cửa sổ không chồng lấn quá gần nhau trên cùng một mã
    selected: List[Tuple[float, str, int, List[Dict[str, Any]]]] = []
    min_gap = max(5, window_size // 2)
    for sim, src_tk, idx, src_candles in candidates:
        if all(s_tk != src_tk or abs(idx - s_idx) >= min_gap for _, s_tk, s_idx, _ in selected):
            selected.append((sim, src_tk, idx, src_candles))
            if len(selected) >= top_k:
                break

    if not selected:
        return {"ok": False, "error": "Không tìm thấy mẫu hình tương đồng."}

    future_dates = _next_business_days(last_candle["time"], forecast_days)
    all_trajectories: List[List[float]] = []
    analogues_detail: List[Dict[str, Any]] = []

    for rank, (sim, src_tk, start_idx, src_candles) in enumerate(selected, start=1):
        end_idx = start_idx + window_size - 1
        anchor_close = src_candles[end_idx]["close"] or 1.0
        traj_pct: List[float] = []
        for step in range(1, forecast_days + 1):
            fut_c = src_candles[end_idx + step]["close"]
            pct = (fut_c - anchor_close) / anchor_close
            traj_pct.append(pct)

        all_trajectories.append(traj_pct)

        ret_t5 = traj_pct[min(4, forecast_days - 1)] * 100
        ret_t10 = traj_pct[-1] * 100
        analogues_detail.append({
            "rank": rank,
            "ticker": src_tk,
            "start_date": src_candles[start_idx]["time"],
            "end_date": src_candles[end_idx]["time"],
            "similarity": round(sim * 100, 1),
            "ret_t5_pct": round(ret_t5, 2),
            "ret_t10_pct": round(ret_t10, 2),
        })

    # Tính đường trung bình (Mean), lạc quan (Max), thận trọng (Min)
    mean_series = [{"time": last_candle["time"], "value": round(last_close, 2)}]
    bull_series = [{"time": last_candle["time"], "value": round(last_close, 2)}]
    bear_series = [{"time": last_candle["time"], "value": round(last_close, 2)}]

    for step in range(forecast_days):
        step_pcts = [t[step] for t in all_trajectories]
        avg_pct = sum(step_pcts) / len(step_pcts)
        max_pct = max(step_pcts)
        min_pct = min(step_pcts)

        d_str = future_dates[step]
        mean_series.append({"time": d_str, "value": round(last_close * (1 + avg_pct), 2)})
        bull_series.append({"time": d_str, "value": round(last_close * (1 + max_pct), 2)})
        bear_series.append({"time": d_str, "value": round(last_close * (1 + min_pct), 2)})

    t5_idx = min(4, forecast_days - 1)
    win_t5 = sum(1 for t in all_trajectories if t[t5_idx] > 0)
    win_t10 = sum(1 for t in all_trajectories if t[-1] > 0)
    avg_ret_t5 = sum(t[t5_idx] for t in all_trajectories) / len(all_trajectories) * 100
    avg_ret_t10 = sum(t[-1] for t in all_trajectories) / len(all_trajectories) * 100

    return {
        "ok": True,
        "window_size": window_size,
        "forecast_days": forecast_days,
        "last_date": last_candle["time"],
        "last_close": last_close,
        "market_regime": current_regime,
        "regime_filtered": filter_regime,
        "summary": {
            "bullish_prob_t5": round(win_t5 / len(all_trajectories) * 100, 1),
            "bullish_prob_t10": round(win_t10 / len(all_trajectories) * 100, 1),
            "expected_ret_t5_pct": round(avg_ret_t5, 2),
            "expected_ret_t10_pct": round(avg_ret_t10, 2),
            "avg_similarity": round(sum(a["similarity"] for a in analogues_detail) / len(analogues_detail), 1)
        },
        "projection": {
            "mean": mean_series,
            "bull": bull_series,
            "bear": bear_series
        },
        "analogues": analogues_detail
    }
