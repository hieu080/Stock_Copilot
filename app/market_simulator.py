import math
import random
from typing import List, Dict, Any


def simulate_future_paths(
    candles: List[Dict[str, Any]],
    foreign_flow: Dict[str, float] = None,
    macro_series: Dict[str, float] = None,
    horizon: int = 10,
    num_sims: int = 500,
    seed: int = 42
) -> Dict[str, Any]:
    """
    Mô phỏng 500 kịch bản tương lai (Monte Carlo có trọng số Tâm lý, Khối ngoại, Vĩ mô & Biên độ ±7% HOSE).
    Chỉ sử dụng dữ liệu tính đến cây nến cuối cùng trong `candles`.
    """
    if len(candles) < 30:
        return {"ok": False, "error": "Cần tối thiểu 30 phiên lịch sử."}

    closes = [float(c["close"]) for c in candles[-30:]]
    last_close = closes[-1]
    last_date = candles[-1]["time"]

    # 1. Độ biến động (Volatility) & Xu hướng (Momentum) 20 phiên gần nhất
    rets = [(closes[i] - closes[i - 1]) / closes[i - 1] for i in range(1, len(closes)) if closes[i - 1] > 0]
    recent_rets = rets[-20:]
    mean_ret = sum(recent_rets) / len(recent_rets)
    vol = math.sqrt(sum((r - mean_ret) ** 2 for r in recent_rets) / max(1, len(recent_rets) - 1))
    vol = max(0.008, min(0.045, vol))

    ma5 = sum(closes[-5:]) / 5.0
    ma20 = sum(closes[-20:]) / 20.0
    momentum_adj = math.tanh((ma5 - ma20) / ma20 * 10.0) * 0.0015

    # 2. Tâm lý đám đông (chuỗi nến tăng/giảm 5 phiên gần nhất)
    bull_days = sum(1 for r in rets[-5:] if r > 0)
    sentiment_adj = ((bull_days - 2.5) / 2.5) * 0.0008

    # 3. Dòng tiền Khối ngoại 10 phiên gần nhất
    foreign_adj = 0.0
    if foreign_flow:
        f_net = sum(foreign_flow.get(c["time"], 0.0) for c in candles[-10:])
        foreign_adj = math.tanh(f_net / 5e10) * 0.0012

    # 4. Vĩ mô (Tỷ giá USD/VND 20 phiên) - tỷ giá tăng mạnh thường gây áp lực nhẹ lên thị trường
    macro_adj = 0.0
    if macro_series and len(candles) >= 20:
        fx_start = macro_series.get(candles[-20]["time"])
        fx_end = macro_series.get(last_date)
        if fx_start and fx_end and fx_start > 0:
            fx_chg = (fx_end - fx_start) / fx_start
            macro_adj = -math.tanh(fx_chg * 30.0) * 0.0008

    daily_drift = (mean_ret * 0.4) + momentum_adj + sentiment_adj + foreign_adj + macro_adj

    rng = random.Random(seed)
    paths_by_step: List[List[float]] = [[] for _ in range(horizon)]

    for _ in range(num_sims):
        cur_p = last_close
        for step in range(horizon):
            # Shock ngẫu nhiên theo phân phối chuẩn + giới hạn biên độ ±7% sàn HOSE
            r = daily_drift + rng.gauss(0.0, vol)
            r = max(-0.07, min(0.07, r))
            cur_p = cur_p * (1.0 + r)
            paths_by_step[step].append(cur_p)

    p20_series, p50_series, p80_series = [], [], []
    for step in range(horizon):
        vals = sorted(paths_by_step[step])
        n = len(vals)
        p20_series.append(round(vals[int(n * 0.20)], 2))
        p50_series.append(round(vals[int(n * 0.50)], 2))
        p80_series.append(round(vals[int(n * 0.80)], 2))

    win_prob_end = sum(1 for v in paths_by_step[-1] if v > last_close) / num_sims * 100

    return {
        "ok": True,
        "last_date": last_date,
        "last_close": last_close,
        "daily_volatility_pct": round(vol * 100, 2),
        "win_prob_pct": round(win_prob_end, 1),
        "p20": p20_series,
        "p50": p50_series,
        "p80": p80_series
    }


def backtest_simulator_blind(
    candles: List[Dict[str, Any]],
    foreign_flow: Dict[str, float] = None,
    macro_series: Dict[str, float] = None,
    horizon: int = 10,
    num_evals: int = 20
) -> Dict[str, Any]:
    """
    Blind Test trên dữ liệu quá khứ: tại mỗi mốc t, chỉ cắt dữ liệu <= t (không biết trước tương lai),
    chạy mô phỏng 500 kịch bản cho T+5 và T+10, rồi đối chiếu với giá thực tế.
    """
    total = len(candles)
    if total < 60 + horizon:
        return {"ok": False, "error": "Không đủ dữ liệu để Blind Test."}

    eval_indices = []
    pos = total - horizon - 1
    while pos >= 40 and len(eval_indices) < num_evals:
        eval_indices.append(pos)
        pos -= 10

    res_t5 = {"dir_ok": 0, "in_band": 0, "total": 0, "abs_err": 0.0}
    res_t10 = {"dir_ok": 0, "in_band": 0, "total": 0, "abs_err": 0.0}

    for idx in eval_indices:
        sub_candles = candles[: idx + 1]
        anchor = candles[idx]["close"]
        sim = simulate_future_paths(
            sub_candles,
            foreign_flow=foreign_flow,
            macro_series=macro_series,
            horizon=horizon,
            num_sims=500,
            seed=idx
        )
        if not sim.get("ok"):
            continue

        for h, bucket in ((5, res_t5), (10, res_t10)):
            if idx + h >= total:
                continue
            actual = candles[idx + h]["close"]
            p20 = sim["p20"][h - 1]
            p50 = sim["p50"][h - 1]
            p80 = sim["p80"][h - 1]

            bucket["total"] += 1
            bucket["abs_err"] += abs(p50 - actual) / anchor * 100
            if (p50 >= anchor and actual >= anchor) or (p50 < anchor and actual < anchor):
                bucket["dir_ok"] += 1
            if p20 <= actual <= p80:
                bucket["in_band"] += 1

    def _fmt(b):
        if b["total"] == 0:
            return {}
        return {
            "samples": b["total"],
            "direction_accuracy_pct": round(b["dir_ok"] / b["total"] * 100, 1),
            "band_coverage_pct": round(b["in_band"] / b["total"] * 100, 1),
            "mae_pct": round(b["abs_err"] / b["total"], 2)
        }

    return {
        "ok": True,
        "t5": _fmt(res_t5),
        "t10": _fmt(res_t10)
    }
