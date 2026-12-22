"""Historical close-by-close forecasts of index direction and five-day returns."""

from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import expit
from scipy.stats import rankdata


SOURCE = Path(__file__).resolve().parents[1] / "data" / "index_daily.csv"
EQUITIES = {
    "000001": "上证综指",
    "000300": "沪深300",
    "000905": "中证500",
    "399006": "创业板指",
}
LOOKBACK = 20
MIN_TRAIN = 126
MIN_TEST = 40
MAX_TRAIN = 504
MAX_TEST = 252
PENALTY = 50.0
HORIZON = 5


def _history(code, date):
    if code not in EQUITIES:
        raise ValueError("预测支持上证综指、沪深300、中证500和创业板指。")
    prices = pd.read_csv(SOURCE, dtype={"code": str, "date": str})
    subset = prices[(prices.code == code) & (prices.date <= date)].sort_values("date")
    if subset.empty or subset.date.iloc[-1] != date:
        raise ValueError("预测日需为缓存中的实际交易日，请选择日历中的收盘日期。")
    required = LOOKBACK + MIN_TRAIN + MIN_TEST + 1
    if len(subset) < required:
        raise ValueError(
            f"预测需要至少 {required} 个交易日，当前只有 {len(subset)} 个，请选择更晚的日期。"
        )
    values = subset[["close", "volume"]].to_numpy(dtype=float)
    if (
        subset.date.duplicated().any()
        or not np.isfinite(values).all()
        or (values <= 0).any()
    ):
        raise ValueError("行情存在日期重复或无效量价，请核对原始数据。")
    return subset.reset_index(drop=True)


def _predict_day(train, labels, today, feature_names=None):
    """Ridge logistic regression by Newton iteration. Only train sets the scale."""
    mean = train.mean(axis=0)
    scale = np.maximum(train.std(axis=0), 1e-10)
    x = np.column_stack((np.ones(len(train)), np.clip((train - mean) / scale, -3, 3)))
    current = np.r_[1.0, np.clip((today - mean) / scale, -3, 3)]
    beta = np.zeros(x.shape[1])
    penalty = PENALTY * np.eye(len(beta))
    penalty[0, 0] = 0.0
    for _ in range(12):
        p = expit(x @ beta)
        gradient = x.T @ (p - labels) + penalty @ beta
        hessian = (x.T * (p * (1 - p))) @ x + penalty
        step = np.linalg.solve(hessian, gradient)
        beta -= step
        if np.max(np.abs(step)) < 1e-8:
            break
    logit = current @ beta
    probability = float(expit(logit))
    if feature_names is None:
        return probability, None

    # Resetting one input to its training mean removes its contribution to the
    # log odds. All other inputs and the fitted coefficients remain fixed.
    explanation = {
        "intercept": float(beta[0]),
        "neutral_probability": float(expit(beta[0])),
        "features": [
            {
                "key": key,
                "value": float(today[j]),
                "mean": float(mean[j]),
                "scale": float(scale[j]),
                "z": float(current[j + 1]),
                "coefficient": float(beta[j + 1]),
                "neutral_probability": float(
                    expit(logit - current[j + 1] * beta[j + 1])
                ),
            }
            for j, key in enumerate(feature_names)
        ],
    }
    return probability, explanation


def _range(close, sigma, origin):
    """Use only historical five-day log returns ending by the forecast origin."""
    stop = origin - HORIZON + 1
    start = max(0, stop - MAX_TRAIN)
    log_returns = np.log(close[start + HORIZON : origin + 1] / close[start:stop])
    standardized = log_returns / sigma[start:stop]
    bounds = np.quantile(standardized, [0.1, 0.9]) * sigma[origin]
    return np.expm1(bounds) * 100


def forecast(code: str, date: str) -> dict:
    """以指定收盘为截止点，估计次日上涨概率和未来五日累计简单收益区间。

    Args:
        code: 六位指数代码，例如 000300。
        date: 缓存交易日期 YYYY-MM-DD。
    Returns:
        七字段分析结果以及逐日样本外验证明细。日期或样本无效时抛出 ValueError。
    """
    prices = _history(code, date)
    log_price = np.log(prices.close)
    sigma = log_price.diff().rolling(LOOKBACK).std().clip(lower=1e-8)
    features = pd.DataFrame(
        {
            "day": log_price.diff(),
            "week": log_price.diff(5),
            "month": log_price.diff(LOOKBACK),
            "sigma": sigma,
            "relative_volume": np.log(
                prices.volume / prices.volume.rolling(LOOKBACK).mean()
            ),
        }
    ).iloc[LOOKBACK:]
    x = features.to_numpy()
    vol = features.sigma.to_numpy()
    close = prices.close.to_numpy()[LOOKBACK:]
    dates = prices.date.to_numpy()[LOOKBACK:]
    returns = np.diff(close) / close[:-1]
    labels = (returns > 0).astype(float)
    last = len(close) - 1
    first = max(MIN_TRAIN, last - MAX_TEST)

    # At close i, the last known label is the return from i-1 to i.
    probs, bases = [], []
    for i in range(first, last + 1):
        start = max(0, i - MAX_TRAIN)
        probability, explanation = _predict_day(
            x[start:i], labels[start:i], x[i], features.columns if i == last else None
        )
        probs.append(probability)
        bases.append(float(labels[start:i].mean()))

    y = labels[first:last]
    test = np.array(probs[:-1])
    base = np.array(bases[:-1])
    positives = int(y.sum())
    negatives = len(y) - positives
    if not positives or not negatives:
        raise ValueError("样本外没有同时出现上涨与非上涨交易日，无法评估区分能力。")
    ranks = rankdata(test)
    auc = (ranks[y == 1].sum() - positives * (positives + 1) / 2) / (
        positives * negatives
    )

    # Adjacent validation targets do not share a single daily return.
    covered, windows = [], []
    for i in range(last - HORIZON, first - 1, -HORIZON):
        low, high = _range(close, vol, i)
        actual = (close[i + HORIZON] / close[i] - 1) * 100
        covered.append(low <= actual <= high)
        windows.append(
            {
                "origin": dates[i],
                "date": dates[i + HORIZON],
                "low_pct": float(low),
                "high_pct": float(high),
                "return_pct": float(actual),
            }
        )
    windows.reverse()
    low, high = _range(close, vol, last)
    train_start = max(0, last - MAX_TRAIN)
    model_right = (test >= 0.5) == y
    base_right = (base >= 0.5) == y
    metrics = {
        "up_probability": probs[-1],
        "base_probability": bases[-1],
        "return_5d_lo_pct": float(low),
        "return_5d_hi_pct": float(high),
        "ann_vol_pct": float(vol[-1] * np.sqrt(252) * 100),
        "accuracy": float(np.mean(model_right)),
        "base_accuracy": float(np.mean(base_right)),
        "model_only": int(np.sum(model_right & ~base_right)),
        "base_only": int(np.sum(base_right & ~model_right)),
        "both_right": int(np.sum(model_right & base_right)),
        "both_wrong": int(np.sum(~model_right & ~base_right)),
        "model_up": int(np.sum(test >= 0.5)),
        "base_up": int(np.sum(base >= 0.5)),
        "up_days": positives,
        "hit_up": int(np.sum((test >= 0.5) & (y == 1))),
        "brier": float(np.mean((test - y) ** 2)),
        "base_brier": float(np.mean((base - y) ** 2)),
        "auc": float(auc),
        "n_train": last - train_start,
        "n_test": len(y),
        "n_test_5d": len(covered),
        "coverage_5d": float(np.mean(covered)),
        "inside_5d": int(sum(covered)),
        "below_5d": sum(w["return_pct"] < w["low_pct"] for w in windows),
        "above_5d": sum(w["return_pct"] > w["high_pct"] for w in windows),
    }
    history = [
        {
            "date": dates[i + 1],
            "up_probability": probs[i - first],
            "base_probability": bases[i - first],
            "actual_return_pct": float(returns[i] * 100),
        }
        for i in range(first, last)
    ]
    comparison = "低于" if metrics["brier"] < metrics["base_brier"] else "不低于"
    return {
        "agent": "forecast",
        "as_of": date,
        "universe": [code],
        "params": {
            "model": "L2 正则逻辑回归",
            "l2_penalty": PENALTY,
            "max_train": MAX_TRAIN,
            "features": [
                "1、5、20 日对数收益",
                "20 日波动率",
                "相对 20 日均量的对数比",
            ],
            "baseline": "滚动训练样本的实际上涨比例",
            "threshold": 0.5,
            "range": "按 20 日波动率缩放历史五日对数收益的 10% 和 90% 分位，再换算为累计简单收益",
            "source": "课程真实行情缓存 · data/index_daily.csv",
        },
        "metrics": metrics,
        "conclusion": (
            f"{EQUITIES[code]}次日收盘高于当前收盘的估计概率为 {probs[-1]:.2%}，"
            f"未来五个交易日累计收益的 80% 经验预测区间为 {low:+.2f}% 至 {high:+.2f}%。"
            f"最近 {len(y)} 次逐日样本外检验中，模型的概率均方误差{comparison}历史频率基准。"
        ),
        "risk": [
            "模型只使用量价信息，无法预见突发消息。",
            "区间为历史分位估计，极端行情可能超出区间。",
            "滚动验证反映过去表现，不能证明未来收益或政策因果效应。",
        ],
        "validation": {
            "start": dates[first + 1],
            "end": dates[last],
            "train_start": dates[train_start + 1],
            "train_end": dates[last],
            "method": "每日收盘重新拟合，使用当时已知的次日标签；五日区间用不重叠目标窗口验证。",
        },
        "history": history,
        "windows": windows,
        "explanation": explanation,
    }
