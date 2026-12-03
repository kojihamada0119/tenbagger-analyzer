"""yfinance を使った株価・財務データの取得と指標計算（日本株・米国株共通）。"""
from __future__ import annotations

import math
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable

from . import _ssl_fix  # noqa: F401  ← yfinance より先に読み込む

import pandas as pd
import yfinance as yf

from . import timing

_CACHE: dict[str, tuple[float, dict]] = {}
_CACHE_TTL = 60 * 60  # 1時間


def normalize_ticker(raw: str) -> str:
    """'7203' → '7203.T'、'nvda' → 'NVDA' のように正規化する。"""
    t = raw.strip().upper().replace("．", ".")
    t = t.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    if re.fullmatch(r"\d{3}[0-9A-Z]", t):  # 東証の4桁コード（英字入りの新コードも含む）
        return f"{t}.T"
    return t


def market_of(ticker: str, currency: str | None = None) -> str:
    if ticker.endswith(".T") or currency == "JPY":
        return "JP"
    return "US"


def _num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) or math.isinf(f) else f


def _row(df: pd.DataFrame | None, *names: str) -> pd.Series:
    """財務諸表 DataFrame から行を取り出し、古い→新しい順の Series にする。"""
    if df is None or df.empty:
        return pd.Series(dtype=float)
    for n in names:
        if n in df.index:
            s = pd.to_numeric(df.loc[n], errors="coerce").dropna()
            return s.sort_index()
    return pd.Series(dtype=float)


# ---------------------------------------------------------------- 取得
def fetch_raw(ticker: str) -> dict:
    """yfinance から生データを取得する（プロセス内で1時間キャッシュ）。"""
    now = time.time()
    if ticker in _CACHE and now - _CACHE[ticker][0] < _CACHE_TTL:
        return _CACHE[ticker][1]

    t = yf.Ticker(ticker)
    info = t.info or {}
    if not info or (info.get("regularMarketPrice") is None and info.get("currentPrice") is None
                    and info.get("marketCap") is None):
        raise ValueError(f"{ticker} のデータが見つかりません（ティッカーをご確認ください）")

    def safe(fn: Callable[[], pd.DataFrame]) -> pd.DataFrame:
        try:
            df = fn()
            return df if isinstance(df, pd.DataFrame) else pd.DataFrame()
        except Exception:
            return pd.DataFrame()

    raw = {
        "ticker": ticker,
        "info": info,
        "income": safe(lambda: t.income_stmt),
        "q_income": safe(lambda: t.quarterly_income_stmt),
        "balance": safe(lambda: t.balance_sheet),
        "cashflow": safe(lambda: t.cashflow),
        "history": safe(lambda: t.history(period="5y", auto_adjust=True)),
    }
    _CACHE[ticker] = (now, raw)
    return raw


# ---------------------------------------------------------------- 指標
def compute_metrics(raw: dict) -> dict:
    info = raw["info"]
    ticker = raw["ticker"]
    currency = info.get("currency") or info.get("financialCurrency")

    rev = _row(raw["income"], "Total Revenue", "Operating Revenue")
    gp = _row(raw["income"], "Gross Profit")
    op = _row(raw["income"], "Operating Income", "EBIT")
    ni = _row(raw["income"], "Net Income", "Net Income Common Stockholders")
    q_rev = _row(raw["q_income"], "Total Revenue", "Operating Revenue")
    equity = _row(raw["balance"], "Stockholders Equity", "Common Stock Equity")
    assets = _row(raw["balance"], "Total Assets")
    ocf = _row(raw["cashflow"], "Operating Cash Flow")

    m: dict[str, Any] = {
        "ticker": ticker,
        "name": info.get("longName") or info.get("shortName") or ticker,
        "market": market_of(ticker, currency),
        "currency": currency,
        "sector": info.get("sector"),
        "industry": info.get("industry"),
        "summary": info.get("longBusinessSummary"),
        "price": _num(info.get("currentPrice") or info.get("regularMarketPrice")),
        "market_cap": _num(info.get("marketCap")),
        "per": _num(info.get("trailingPE")),
        "forward_per": _num(info.get("forwardPE")),
        "psr": _num(info.get("priceToSalesTrailing12Months")),
        "pbr": _num(info.get("priceToBook")),
        "peg": _num(info.get("trailingPegRatio") or info.get("pegRatio")),
        "roe": _num(info.get("returnOnEquity")),
        "insider_pct": _num(info.get("heldPercentInsiders")),
        "high_52w": _num(info.get("fiftyTwoWeekHigh")),
        "ma_200": _num(info.get("twoHundredDayAverage")),
    }

    # 売上成長
    m["revenue_latest"] = _num(rev.iloc[-1]) if len(rev) else None
    m["revenue_yoy"] = (rev.iloc[-1] / rev.iloc[-2] - 1) if len(rev) >= 2 and rev.iloc[-2] > 0 else None
    m["revenue_yoy_prev"] = (rev.iloc[-2] / rev.iloc[-3] - 1) if len(rev) >= 3 and rev.iloc[-3] > 0 else None
    if len(rev) >= 3 and rev.iloc[0] > 0 and rev.iloc[-1] > 0:
        years = len(rev) - 1
        m["revenue_cagr"] = (rev.iloc[-1] / rev.iloc[0]) ** (1 / years) - 1
        m["revenue_cagr_years"] = years
    else:
        m["revenue_cagr"] = m["revenue_yoy"]
        m["revenue_cagr_years"] = 1 if m["revenue_yoy"] is not None else None

    # 直近四半期の前年同期比（四半期データが5期以上あれば自前計算、なければ info）
    if len(q_rev) >= 5 and q_rev.iloc[-5] > 0:
        m["revenue_q_yoy"] = q_rev.iloc[-1] / q_rev.iloc[-5] - 1
    else:
        m["revenue_q_yoy"] = _num(info.get("revenueGrowth"))

    # 利益率
    def margin(num: pd.Series, i: int) -> float | None:
        if len(num) < abs(i) or len(rev) < abs(i):
            return None
        d = num.index[i]
        if d not in rev.index or rev[d] <= 0:
            return None
        return float(num[d] / rev[d])

    m["gross_margin"] = margin(gp, -1) if len(gp) else _num(info.get("grossMargins"))
    m["op_margin"] = margin(op, -1) if len(op) else _num(info.get("operatingMargins"))
    m["op_margin_old"] = margin(op, 0) if len(op) >= 2 else None
    m["net_income_latest"] = _num(ni.iloc[-1]) if len(ni) else None

    # 財務健全性
    if len(equity) and len(assets):
        d = equity.index[-1]
        m["equity_ratio"] = float(equity[d] / assets[d]) if d in assets.index and assets[d] > 0 else None
    else:
        m["equity_ratio"] = None
    m["ocf_latest"] = _num(ocf.iloc[-1]) if len(ocf) else _num(info.get("operatingCashflow"))

    # モメンタム
    if m["price"] and m["high_52w"]:
        m["pct_of_52w_high"] = m["price"] / m["high_52w"]
    else:
        m["pct_of_52w_high"] = None
    m["above_ma200"] = (m["price"] > m["ma_200"]) if m["price"] and m["ma_200"] else None

    # 買いタイミング（1/3/6/12ヶ月のチャート）
    try:
        t = timing.timing_score(raw.get("history"))
    except Exception:  # noqa: BLE001
        t = timing.TimingResult(None, "—", {}, {}, "計算に失敗しました")
    m["timing_score"] = t.total
    m["timing_verdict"] = t.verdict
    m["ret_1m"] = t.indicators.get("1ヶ月騰落率")
    m["ret_3m"] = t.indicators.get("3ヶ月騰落率")
    m["rsi"] = t.indicators.get("RSI(14)")

    return m


def get_stock(ticker: str) -> tuple[dict, dict]:
    """(raw, metrics) を返す。"""
    raw = fetch_raw(normalize_ticker(ticker))
    return raw, compute_metrics(raw)


def fetch_many(
    tickers: list[str],
    on_progress: Callable[[int, int, str], None] | None = None,
    max_workers: int = 8,
) -> tuple[list[dict], list[tuple[str, str]]]:
    """複数銘柄の指標を並列取得する。戻り値: (metrics のリスト, [(ticker, エラー)])。"""
    results: list[dict] = []
    errors: list[tuple[str, str]] = []
    tickers = list(dict.fromkeys(normalize_ticker(t) for t in tickers if t.strip()))
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futures = {ex.submit(lambda t=t: compute_metrics(fetch_raw(t))): t for t in tickers}
        for i, fut in enumerate(as_completed(futures), 1):
            t = futures[fut]
            try:
                results.append(fut.result())
            except Exception as e:  # noqa: BLE001
                errors.append((t, str(e)))
            if on_progress:
                on_progress(i, len(tickers), t)
    return results, errors


# ---------------------------------------------------------------- 表示用
def fmt_money(v: float | None, currency: str | None) -> str:
    if v is None:
        return "—"
    if currency == "JPY":
        if abs(v) >= 1e12:
            return f"{v / 1e12:,.2f}兆円"
        return f"{v / 1e8:,.0f}億円"
    sym = "$" if currency in (None, "USD") else f"{currency} "
    if abs(v) >= 1e9:
        return f"{sym}{v / 1e9:,.2f}B"
    return f"{sym}{v / 1e6:,.0f}M"


def fmt_pct(v: float | None) -> str:
    return "—" if v is None else f"{v * 100:,.1f}%"


def fmt_num(v: float | None, digits: int = 1) -> str:
    return "—" if v is None else f"{v:,.{digits}f}"


def metrics_for_prompt(m: dict) -> dict:
    """AI に渡す用に、読みやすい形の定量データ dict を作る。"""
    cur = m.get("currency")
    return {
        "ティッカー": m["ticker"],
        "会社名": m["name"],
        "セクター/業種": f"{m.get('sector') or '—'} / {m.get('industry') or '—'}",
        "時価総額": fmt_money(m.get("market_cap"), cur),
        "直近売上高": fmt_money(m.get("revenue_latest"), cur),
        "売上成長率(前年比)": fmt_pct(m.get("revenue_yoy")),
        f"売上CAGR({m.get('revenue_cagr_years') or '?'}年)": fmt_pct(m.get("revenue_cagr")),
        "直近四半期売上成長率(前年同期比)": fmt_pct(m.get("revenue_q_yoy")),
        "粗利率": fmt_pct(m.get("gross_margin")),
        "営業利益率(直近)": fmt_pct(m.get("op_margin")),
        "営業利益率(最古年度)": fmt_pct(m.get("op_margin_old")),
        "ROE": fmt_pct(m.get("roe")),
        "自己資本比率": fmt_pct(m.get("equity_ratio")),
        "営業CF": fmt_money(m.get("ocf_latest"), cur),
        "PER": fmt_num(m.get("per")),
        "予想PER": fmt_num(m.get("forward_per")),
        "PSR": fmt_num(m.get("psr"), 2),
        "PEG": fmt_num(m.get("peg"), 2),
        "インサイダー保有比率": fmt_pct(m.get("insider_pct")),
        "52週高値比": fmt_pct(m.get("pct_of_52w_high")),
        "200日線より上": {True: "はい", False: "いいえ", None: "—"}[m.get("above_ma200")],
        "買いタイミングスコア": f"{m.get('timing_score') if m.get('timing_score') is not None else '—'}"
                              f"（{m.get('timing_verdict') or '—'}）",
    }
