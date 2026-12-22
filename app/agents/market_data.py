"""One dated, validated market snapshot per study. No network calls on import."""

from __future__ import annotations

from contextlib import redirect_stdout
from datetime import date, timedelta
from functools import lru_cache
from importlib.util import find_spec
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import unicodedata

import numpy as np
import pandas as pd

from . import quote_source


ROOT = Path(__file__).resolve().parents[1]
INDEXES = {**quote_source._INDEXES, "000012": ("上证国债指数",)}
LOCAL = ("000300", "399006", "000905", "000001")
STOCKS = {
    "sh600519": "贵州茅台",
    "sz000001": "平安银行",
    "sh600036": "招商银行",
    "sh601318": "中国平安",
    "sz300750": "宁德时代",
    "sz002594": "比亚迪",
    "sz000858": "五粮液",
    "sz000333": "美的集团",
    "sz000651": "格力电器",
    "sh601398": "工商银行",
    "sh601857": "中国石油",
    "sh600900": "长江电力",
    "sh601288": "农业银行",
    "sh688981": "中芯国际",
    "sh600276": "恒瑞医药",
    "sh601899": "紫金矿业",
    "sh688256": "寒武纪",
    "sh601127": "赛力斯",
}
ALIASES = {name: symbol for symbol, aliases in INDEXES.items() for name in aliases}
ALIASES.update({v: k for k, v in STOCKS.items()})
ALIASES.update({"茅台": "sh600519", "上证": "000001"})
PROVIDERS = ("auto", "local", "tencent", "akshare", "baostock")


def _label(code):
    return INDEXES[code][0] if code in INDEXES else STOCKS.get(code, code)


@lru_cache(maxsize=2048)
def _normal_code(symbol):
    if symbol in ALIASES:
        return ALIASES[symbol]
    symbol = re.sub(r"^(sh|sz)\.", r"\1", symbol.lower())
    ticker = quote_source._ticker(symbol)
    if not ticker:
        return None
    code, exchange = ticker
    if code in INDEXES and (not exchange or quote_source._symbol(code, "index").startswith(exchange)):
        return code
    stock = quote_source._symbol(code, "stock")
    if stock and stock.startswith(exchange):
        return stock
    return None


def resolve_symbol(name, online=False):
    """Resolve only exact names, declared aliases or exchange-checked codes."""
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 32:
        raise ValueError("请填写证券简称或带交易所的代码。")
    symbol = unicodedata.normalize("NFKC", name).strip().replace(" ", "")
    known = _normal_code(symbol)
    if known:
        return known
    if (
        online is True
        and re.fullmatch(r"[\u3400-\u9fffA-Za-z*·]{2,16}", symbol)
        and not re.search(r"密钥|密码|账号|TOKEN|KEY", symbol, re.I)
    ):
        remote = quote_source.resolve_symbol(symbol)
        if remote and remote.get("name", "").upper() == symbol.upper():
            key = remote["code"]
            if remote["kind"] == "index" and key in INDEXES:
                return key
            if remote["kind"] == "stock":
                code = quote_source._symbol(key, "stock")
                if code:
                    return code
    raise ValueError(f"无法唯一核实「{symbol}」。请提供完整证券代码，如 sh600519 或 000001.SZ。")


def _date(value, label):
    try:
        if isinstance(value, str) and date.fromisoformat(value).isoformat() == value:
            return date.fromisoformat(value)
    except ValueError:
        pass
    raise ValueError(f"{label}请使用有效日期 YYYY-MM-DD。")


def frame_symbol(value):
    """Restore zero padding lost when a CSV reader parsed a ticker as a number."""
    value = str(value).strip()
    if re.fullmatch(r"\d{1,6}(?:\.0+)?", value):
        value = value.split(".")[0].zfill(6)
    return resolve_symbol(value)


def _validate(frame, codes, cutoff):
    """Validate data before joining on calendar dates. Never interpolate prices."""
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise ValueError("未获得可用的日线记录。")
    aliases = {
        "日期": "date",
        "交易日": "date",
        "代码": "code",
        "股票代码": "code",
        "证券代码": "code",
        "名称": "name",
        "证券简称": "name",
        "收盘": "close",
        "收盘价": "close",
        "成交量": "volume",
        "复权方式": "basis",
        "成交量单位": "volume_unit",
    }
    cols = [str(c).lstrip("\ufeff").strip().lower() for c in frame.columns]
    cols = [aliases.get(c, c) for c in cols]
    if len(set(cols)) != len(cols) or not {"date", "code", "close"} <= set(cols):
        raise ValueError("日线需包含 date、code、close，列名不可重复，可另附 volume 和 name。")
    f = frame.copy()
    f.columns = cols
    f = f[[c for c in ["code", "date", "name", "close", "volume", "basis", "volume_unit"] if c in f]]
    if f["code"].isna().any():
        raise ValueError("证券代码缺失。")
    mapping = {c: frame_symbol(c) for c in f["code"].unique()}
    f["code"] = f["code"].map(mapping)
    f = f[f.code.isin(codes)].copy()
    if f.empty:
        raise ValueError("文件中没有指定证券的行情，请核对代码。")
    try:
        stamps = pd.to_datetime(f.date, format="%Y-%m-%d", errors="raise")
        if stamps.isna().any():
            raise ValueError()
        f["date"] = stamps.dt.strftime("%Y-%m-%d")
    except (TypeError, ValueError, AttributeError):
        raise ValueError("日线日期必须是有效的 YYYY-MM-DD。") from None
    f = f.loc[f.date <= cutoff].copy()
    for code in codes:
        if not (f.code == code).any():
            raise ValueError(f"截至 {cutoff} 缺少 {_label(code)}（{code}）日线。请核对数据范围。")
    try:
        f["close"] = pd.to_numeric(f["close"], errors="raise").astype(float)
        if "volume" in f:
            f["volume"] = pd.to_numeric(f.volume, errors="raise").astype(float)
        else:
            f["volume"] = np.nan
    except (ValueError, TypeError, OverflowError):
        raise ValueError("请核对收盘价与成交量是否是有效数字。") from None
    if not np.isfinite(f.close).all() or (f.close <= 0).any():
        raise ValueError("收盘价存在缺失、无穷或非正数，已停止计算。")
    if np.isinf(f.volume).any() or (f.volume < 0).any():
        raise ValueError("成交量不应为无穷或负数。")
    f = f.drop_duplicates()
    if f.duplicated(["date", "code"]).any():
        raise ValueError("同一证券同一天存在冲突记录，请核对数据及复权口径。")
    for k in ("basis", "volume_unit"):
        if k in f and f.groupby("code")[k].nunique(dropna=False).gt(1).any():
            raise ValueError("同一证券的复权口径或成交量单位不一致，请先统一。")
    if "name" in f:
        for symbol, label in f[["code", "name"]].drop_duplicates().itertuples(index=False):
            if (
                pd.notna(label)
                and str(label).strip() in ALIASES
                and ALIASES[str(label).strip()] != symbol
            ):
                raise ValueError("证券简称和代码不一致。注意 000001 为上证综指，平安银行用 sz000001。")
    return f.sort_values(["date", "code"]).reset_index(drop=True)


@lru_cache(maxsize=2)
def _read_local(path, mtime):
    source = Path(path)
    if source.suffix == ".duckdb":
        import duckdb

        with duckdb.connect(str(source), read_only=True) as db:
            return db.execute("select date, code, name, close, volume from daily_index").df()
    return pd.read_csv(source, dtype={"code": str}, encoding="utf-8-sig")


def _local():
    for source in (ROOT / "data/index_daily.csv", ROOT / "group_finance.duckdb"):
        if source.is_file():
            return _read_local(str(source), source.stat().st_mtime_ns), "小组缓存 · " + source.name
    return pd.DataFrame(), ""


def _fetch_ak(code, start, end):
    import akshare as ak

    options = dict(start_date=start.replace("-", ""), end_date=end.replace("-", ""))
    if code in INDEXES:
        # The exchange-qualified API does not need a paginated all-index lookup.
        getter = getattr(ak, "index_zh_daily_em", None) or ak.stock_zh_index_daily_em
        options["symbol"] = quote_source._symbol(code, "index")
    else:
        getter = getattr(ak, "stock_zh_a_hist_em", None) or ak.stock_zh_a_hist
        options.update(symbol=code[-6:], period="daily", adjust="hfq")
    f = getter(**options)
    if f.empty:
        raise ValueError("未取得 AKShare 日线。")
    if "股票代码" in f and not f["股票代码"].astype(str).str.zfill(6).eq(code[-6:]).all():
        raise ValueError("AKShare 证券代码不符。")
    f = f.rename(columns={"日期": "date", "收盘": "close", "成交量": "volume"})
    return f[["date", "close", "volume"]].copy()


def _fetch_bao(codes, start, end):
    """Reuse a single anonymous session for all symbols in this isolated worker."""
    import baostock as bs

    if bs.login().error_code != "0":
        raise ValueError("BaoStock 登录失败。")
    try:
        frames = []
        for code in codes:
            ticker = quote_source._symbol(code, "index") if code in INDEXES else code
            symbol = ticker[:2] + "." + ticker[2:]
            reply = bs.query_history_k_data_plus(
                symbol,
                "date,code,close,volume",
                start_date=start,
                end_date=end,
                frequency="d",
                adjustflag="3" if code in INDEXES else "1",
            )
            items = []
            while reply.error_code == "0" and reply.next():
                items.append(reply.get_row_data())
            if reply.error_code != "0" or not items:
                raise ValueError("未取得 BaoStock 日线。")
            f = pd.DataFrame(items, columns=reply.fields)
            if not f.code.eq(symbol).all():
                raise ValueError("BaoStock 证券代码不符。")
            f["volume"] = pd.to_numeric(f.volume) / 100
            frames.append(f.assign(code=code))
        return pd.concat(frames, ignore_index=True)
    finally:
        bs.logout()


def _provider_response(provider, codes, start, end):
    """Keep optional libraries, their global sessions and timeouts in a subprocess."""
    try:
        result = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-m", "agents.market_data"],
            input=json.dumps([provider, codes, start, end]),
            capture_output=True,
            cwd=ROOT,
            encoding="utf-8",
            errors="replace",
            timeout=24,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        response = json.loads(result.stdout)
    except subprocess.TimeoutExpired:
        raise ValueError(f"{provider} 请求超时，请缩短区间或更换来源。") from None
    except (OSError, ValueError):
        raise ValueError(f"{provider} 返回异常，请检查可选依赖。") from None
    if "error" in response:
        raise ValueError(response["error"])
    return pd.DataFrame(response["rows"])


def _download(provider, codes, start, end):
    if provider in ("akshare", "baostock"):
        return (
            _provider_response(provider, codes, start, end),
            {"akshare": "AKShare · 东方财富日线", "baostock": "BaoStock 日线"}[provider],
        )
    items = []
    for code in codes:
        pack = quote_source.fetch_series(code, start, end, "index" if code in INDEXES else "stock")
        if not pack["rows"]:
            raise ValueError(f"{_label(code)}（{code}）未取得可用日线。{pack.get('note', '')}")
        items.extend(dict(row, code=code, name=pack.get("name") or _label(code)) for row in pack["rows"])
    return pd.DataFrame(items), "腾讯证券日 K"


def _worker():
    try:
        provider, codes, start, end = json.load(sys.stdin)
        with redirect_stdout(io.StringIO()):
            if provider == "baostock":
                data = _fetch_bao(codes, start, end)
            elif provider == "akshare":
                data = pd.concat(
                    [_fetch_ak(code, start, end).assign(code=code) for code in codes], ignore_index=True
                )
            else:
                raise ValueError("数据源无效。")
            data["date"] = data["date"].astype(str)
            data = data[pd.to_numeric(data.volume) != 0]
        return {"rows": json.loads(data.to_json(orient="records", double_precision=15))}
    except ImportError:
        return {"error": "该来源缺少可选依赖，请安装所选行情库或选择腾讯日线。"}
    except Exception as exc:
        if type(exc).__name__ == "Push2RateLimitError":
            return {"error": "东方财富暂时限制行情请求，请稍后再试或切换到其他来源。"}
        return {"error": "行情服务暂不可用或返回字段异常，请检查代码和时间，或换用其他来源。"}


def _anchor(day, forward=False):
    """Nearest weekday for conservative checks outside the local trading calendar."""
    while day.weekday() >= 5:
        day += timedelta(days=1 if forward else -1)
    return day.isoformat()


def _choose_source(codes, frame, provider, online, first, last, n, event, post, gaps, warnings):
    if frame is not None:
        if provider not in ("auto", "local"):
            raise ValueError("已传入行情表，请选择自动或本地来源，避免混用。")
        return frame, "用户上传日线", "upload", []
    local, source = _local()
    calendar = (
        sorted(local.loc[local.code == "000300", "date"].astype(str).unique().tolist())
        if not local.empty
        else []
    )
    local_ok = bool(calendar and set(codes) <= set(LOCAL) and set(codes) <= set(local.code))
    local_range = [d for d in calendar if d <= last.isoformat()]
    enough = local_ok and bool(local_range)
    if enough and event:
        enough = (
            event in local_range
            and local_range.index(event) >= 121
            and (len(local_range) - local_range.index(event) >= post or _anchor(last) <= calendar[-1])
        )
    elif enough:
        enough = _anchor(last) <= calendar[-1] and (
            first.isoformat() > calendar[0] if first else len(local_range) > n
        )
    if provider == "local" or (provider == "auto" and (enough or not online)):
        if not local_ok:
            raise ValueError(
                "本地缓存只有沪深300、创业板指、中证500和上证综指。"
                "请开启联网并选择自动来源，或上传所选证券的日线。"
            )
        return local, source, "local", calendar
    if not online:
        raise ValueError("该来源需要联网，请先启用公开行情或选择本地数据。")
    if event:
        left = date.fromisoformat(event) - timedelta(days=320)
    elif first:
        left = first - timedelta(days=140)
    else:
        left = last - timedelta(days=n * 2 + 160)
    selected = "tencent" if provider == "auto" else provider
    if provider == "auto" and any(code not in INDEXES for code in codes) and find_spec("baostock"):
        # Prefer one proportional adjustment convention across the whole comparison.
        try:
            downloaded, label = _download("baostock", codes, left.isoformat(), last.isoformat())
            return downloaded, label, "baostock", calendar
        except (ValueError, OSError):
            warnings.append("BaoStock 暂不可用，本次全部标的改用腾讯日线。")
    try:
        downloaded, label = _download(selected, codes, left.isoformat(), last.isoformat())
    except (ValueError, OSError) as exc:
        message = str(exc) if isinstance(exc, ValueError) else "行情连接失败。"
        if provider != "auto" or not local_ok:
            raise ValueError(message) from None
        gaps.append(f"{message} 仅使用原有缓存，可用日期以报告为准。")
        return local, source, "local", calendar
    return downloaded, label, selected, calendar


def _describe(frame, codes, provider):
    names, bases, units = {}, {}, {}

    def field(part, name, default):
        values = part[name].dropna() if name in part else []
        return str(values.iloc[-1]).strip()[:40] if len(values) else default

    for code in codes:
        part = frame[frame.code == code]
        names[code] = field(part, "name", _label(code)) or _label(code)
        if code in INDEXES or code in STOCKS or names[code] in (code, code[-6:]):
            names[code] = _label(code)
        if provider == "upload":
            bases[code] = field(part, "basis", "用户未声明价格复权口径")
            units[code] = field(part, "volume_unit", "用户未声明")
        else:
            bases[code] = "指数原始点位" if code in INDEXES else "股票后复权"
            units[code] = "手" if provider != "local" else "缓存原始单位"
    return names, bases, units


def get_market(
    codes, *, days=60, start=None, end=None, online=False, frame=None, provider="auto", event=None, post=5
):
    """Select one source for all assets. The returned price frame includes a prior close.

    Dates include only the requested slice, without the optional prior close.
    For event studies the effective observation boundary is capped at event + post - 1.
    """
    if not isinstance(codes, (tuple, list)) or not 1 <= len(codes) <= 8:
        raise ValueError("请选择 1 至 8 个证券代码。")
    if type(online) is not bool or provider not in PROVIDERS:
        raise ValueError("请核对联网选项及数据源。")
    codes = [resolve_symbol(c, online and frame is None and provider != "local") for c in codes]
    if len(set(codes)) != len(codes):
        raise ValueError("重复使用了同一标的，请核对证券代码。")
    today = quote_source._complete_day()
    first = _date(start, "开始日期") if start is not None else None
    requested = _date(end, "截止日期") if end is not None else today
    if first and first > requested:
        raise ValueError("开始日期不能晚于截止日期。")
    if first is None and event is None and (type(days) is not int or not 1 <= days <= 4000):
        raise ValueError("请指定 1 至 4000 个交易日。")
    limit = min(requested, today)
    if limit.year < 1990 or first and (first.year < 1990 or first > limit):
        raise ValueError("所选区间不在支持的历史范围内，或尚未收盘。")
    if event is not None:
        when = _date(event, "事件日期")
        if first or when.year < 1990 or when > limit:
            raise ValueError("请用事件日期指定窗口，并确保事件日不晚于已收盘的观察上限。")
        if type(post) is not int or not 1 <= post <= 60:
            raise ValueError("事件研究窗口支持 1 至 60 个交易日。")
        limit = min(limit, when + timedelta(days=2 * post + 20))
    gaps, warnings = [], []
    raw, source, actual_provider, calendar = _choose_source(
        codes, frame, provider, online, first, limit, days, event, post, gaps, warnings
    )
    f = _validate(raw, codes, limit.isoformat())
    # No filling across stale assets. Track missing sessions separately from missing volume.
    original_dates = set(f.date)
    f = f[f.volume.ne(0)].copy()
    if set(f.code) != set(codes):
        raise ValueError("至少一个标的缺少可交易的日线。请核对代码、停牌或上市日期。")
    prices = f.pivot(index="date", columns="code", values="close")[codes].dropna().sort_index()
    if prices.empty:
        raise ValueError("没有共同收盘日期，无法对齐这些标的。")
    volumes = f.pivot(index="date", columns="code", values="volume").reindex_like(prices)
    aligned = prices.index.tolist()
    if event:
        if event not in aligned:
            raise ValueError(f"{event} 没有共同交易记录，请核对事件反应日、停牌或行情范围。")
        i = aligned.index(event)
        if i < 121:
            raise ValueError(f"市场模型需要事件前 121 个有效收盘价，实际只有 {i} 个。")
        dates = aligned[i - 120 : i + post]
        n_after = len(dates) - 120
        if n_after < post:
            gaps.append(f"事件期要求 {post} 日，当前仅有 {n_after} 日。")
    else:
        dates = [d for d in aligned if d >= start] if first else aligned[-days:]
        if not dates:
            raise ValueError(f"所选区间无共同交易日，当前数据仅覆盖 {aligned[0]} 至 {aligned[-1]}。")
        if not first and len(dates) < days:
            gaps.append(f"请求 {days} 日，仅取得 {len(dates)} 个共同交易日。")
        if first:
            wanted = _anchor(first, True)
            if calendar and calendar[0] <= start <= calendar[-1]:
                wanted = next(day for day in calendar if day >= start)
            if dates[0] > wanted:
                gaps.append(f"请求从 {start} 开始，实际首日 {dates[0]}，请核对休市、上市及缺数情况。")
        expected_end = _anchor(limit)
        if calendar and calendar[0] <= limit.isoformat() <= calendar[-1]:
            expected_end = max(d for d in calendar if d <= limit.isoformat())
        if dates[-1] < expected_end:
            msg = f"数据仅截至 {dates[-1]}，未覆盖至 {limit}，请核对休市、停牌与数据时效。"
            # Offline “last N” is anchored at the file end, always disclose its vintage.
            if end is None and not first and actual_provider in ("local", "upload"):
                warnings.append(msg)
            else:
                gaps.append(msg)
        if requested > today:
            gaps.append(f"请求截至 {requested}，目前只使用截至 {today} 的已收盘数据。")

    position = aligned.index(dates[0])
    base = aligned[position - 1] if position else None
    if base is None:
        gaps.append("首日缺少共同前收盘价，不计算首日收益，累计表现从首日收盘计。")
    selected = ([base] if base else []) + dates
    expected = {d for d in original_dates.union(calendar) if selected[0] <= d <= dates[-1]}
    missing = sorted(expected.difference(selected))
    # A two-session move through a suspension cannot enter a daily return calculation.
    invalid = set()
    if missing:
        gaps.append(
            f"{len(missing)} 日缺少可对齐的收盘价（首个为 {missing[0]}），跨缺口变动剔除出日收益。"
        )
        previous = None
        aligned_set = set(selected)
        for day in sorted(expected):
            if day in aligned_set and previous and previous not in aligned_set:
                invalid.add(day)
            previous = day
    if actual_provider == "upload":
        warnings.append("按上传文件的日历与口径计算，未独立核实其完整性和复权方式。")
    elif actual_provider != "local" and (not calendar or dates[-1] > calendar[-1]):
        warnings.append("超出本地交易日历的日期按数据源返回的共同交易记录对齐。")
    if actual_provider in ("tencent", "akshare") and any(code not in INDEXES for code in codes):
        warnings.append(
            "个股按该来源后复权价格之比计算，可能偏离实际日涨跌幅。"
            "跨来源的复权方式不同，建议用 BaoStock 等比复权数据复核。"
        )
    shown = f[f.date <= dates[-1]]
    names, bases, units = _describe(shown, codes, actual_provider)
    prices_slice = prices.loc[selected].copy()
    volumes_slice = volumes.loc[selected].copy()
    past = volumes.loc[aligned[max(0, position - 60) : position]].copy()
    provenance = json.dumps([source, names, bases, units, base, sorted(invalid)], ensure_ascii=False)
    payload = "".join(part.to_csv(float_format="%.17g") for part in (prices_slice, volumes_slice, past))
    digest = hashlib.sha256((provenance + payload).encode("utf-8")).hexdigest()[:16]
    meta = dict(
        source=source,
        provider=actual_provider,
        codes=codes,
        start=dates[0],
        end=dates[-1],
        count=len(dates),
        requested_days=None if first or event else days,
        requested_start=start,
        requested_end=end,
        as_of=dates[-1],
        base_date=base,
        event=event,
        requested_post=post if event else None,
        basis="、".join(dict.fromkeys(bases.values())),
        basis_by_code=bases,
        volume_unit="、".join(dict.fromkeys(units.values())),
        volume_units=units,
        gaps=gaps,
        warnings=warnings,
        partial=bool(gaps),
        snapshot_id=digest,
        missing_dates=missing,
        invalid_returns=sorted(invalid),
        return_count=len(selected) - 1 - len(invalid),
    )
    return dict(
        prices=prices_slice,
        volumes=volumes_slice,
        dates=dates,
        names=names,
        meta=meta,
        history_volumes=past,
    )


if __name__ == "__main__":
    print(json.dumps(_worker(), ensure_ascii=False, allow_nan=False))
