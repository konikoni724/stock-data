"""小型株デイトレ観察：グロース・スタンダードの全銘柄から、9:30時点の値上がり率上位5銘柄を選び、
決まった式の「仮のIFDOCO注文」を5分足でシミュレーションして data/smallcap/observations.csv に残す。

お金は使わない観察用。結果はClaudeの予約タスクが「小型株デイトレ観察」シートへ書き写す。

仮の注文（2026-12-08にKasumiが決定）
- 対象：9:30時点（9:25〜9:30の5分足の終値）の前日比で上位5銘柄。条件はつけない
- 買い（IFD1）：9:30の値段 −（9:00〜9:30の高値−安値）÷2 の指値（呼値で切り捨て）。9:30〜11:00に約定しなければ未約定
- 利確（OCO1）：買値+30円・不成
- 損切り（OCO2）：買値−26円で発動 → 買値−30円の指値・不成（損は最大3,000円）
- 11:30（前場の引け）まで残ったら不成で決済

5分足で判定するときの決めごと（分からないところは損の側に倒す）
- 同じ5分足で利確と損切りの両方に届いたら、損切りが先とみなす
- 買いが約定した5分足では、利確は判定しない（損切りだけ判定する）
- 利確は利確の値段に「届いたら」約定とみなす
- 損切りの発動は約定値で判定する。発動した足の安値が指値より上なら発動値段で売れたとみなす（12/8の野村の実例）
- 足の始値がいきなり指値より下だった（窓を開けて下げた）ときは、指値以上に戻るまで売れない。戻らなければ11:30の値段
- 11:30に値幅制限の下限（ストップ安）なら「ストップ安で売れず」

使い方:
  python scripts/fetch_smallcap.py            # 今日の分（大引け後に実行）
  python scripts/fetch_smallcap.py backfill   # 5分足が残っている過去の分（約60日）をまとめて
"""
from __future__ import annotations

import io
import math
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "smallcap" / "observations.csv"
JST = timezone(timedelta(hours=9))
UA = {"User-Agent": "Mozilla/5.0"}
JPX_PAGE = "https://www.jpx.co.jp/markets/statistics-equities/misc/01.html"
TARGET_MARKETS = {"グロース（内国株式）": "グロース", "スタンダード（内国株式）": "スタンダード"}
TOP_N = 5
TAKE = 30      # 利確の幅（円）
TRIGGER = 26   # 損切り発動の幅（円）
LIMIT = 30     # 損切り指値の幅（円）
COLUMNS = ["date", "time", "code", "name", "market", "gain", "price930", "buy", "target",
           "stop_trigger", "stop_limit", "result", "sell", "pnl", "turnover_oku",
           "limit_range", "close", "stop_filled", "fill_time", "exit_time", "memo"]
errors: list[str] = []


# ---------- 取引所のきまり ----------
def tick(price: float) -> float:
    """呼値の単位（TOPIX500以外）。"""
    for upper, t in ((3000, 1), (5000, 5), (30000, 10), (50000, 50), (300000, 100),
                     (500000, 500), (3000000, 1000)):
        if price <= upper:
            return t
    return 5000


def price_limit(prev_close: float) -> float:
    """制限値幅（基準値段=前日終値）。"""
    table = ((100, 30), (200, 50), (500, 80), (700, 100), (1000, 150), (1500, 300),
             (2000, 400), (3000, 500), (5000, 700), (7000, 1000), (10000, 1500),
             (15000, 3000), (20000, 4000), (30000, 5000), (50000, 7000), (70000, 10000),
             (100000, 15000), (150000, 30000), (200000, 40000), (300000, 50000))
    for upper, width in table:
        if prev_close < upper:
            return width
    return 70000


def floor_tick(price: float) -> float:
    t = tick(price)
    return math.floor(price / t + 1e-9) * t


# ---------- シミュレーション ----------
def simulate(bars: pd.DataFrame, prev_close: float, buy: float | None = None,
             take: float = TAKE) -> dict | None:
    """1銘柄・1日分の5分足（indexは足の始まりの時刻、前場だけ）から仮の注文を判定する。"""
    hhmm = bars.index.strftime("%H:%M")
    opening = bars[(hhmm >= "09:00") & (hhmm < "09:30")]
    if opening.empty or "09:25" not in set(hhmm):
        return None
    p930 = float(bars[hhmm == "09:25"]["Close"].iloc[-1])
    rng = float(opening["High"].max() - opening["Low"].min())
    if buy is None:
        buy = floor_tick(p930 - rng / 2)
    if buy <= 0:
        return None
    target, trig, lim = buy + take, buy - TRIGGER, buy - LIMIT
    floor_price = prev_close - price_limit(prev_close)
    turnover = float((opening["Close"] * opening["Volume"]).sum()) / 1e8
    res = {"price930": p930, "buy": buy, "target": target, "stop_trigger": trig,
           "stop_limit": lim, "turnover_oku": round(turnover, 2),
           "limit_range": f"{floor_price:g}〜{prev_close + price_limit(prev_close):g}",
           "gain": p930 / prev_close - 1, "result": "", "sell": None, "stop_filled": "",
           "fill_time": "", "exit_time": "", "memo": ""}

    session = bars[(hhmm >= "09:30") & (hhmm <= "11:25")]
    entry = session[session.index.strftime("%H:%M") <= "10:55"]
    hit = entry[entry["Low"] <= buy]
    if hit.empty:
        res["result"] = "未約定"
        return res
    fill_at = hit.index[0]
    res["fill_time"] = fill_at.strftime("%H:%M")
    after = session[session.index >= fill_at]

    state, prev_bar_close = "holding", None
    for ts, b in after.iterrows():
        first = ts == fill_at
        if state == "holding":
            if b["Low"] <= trig:
                gapped = (not first and prev_bar_close is not None and prev_bar_close > trig
                          and b["Open"] < lim)
                res["exit_time"] = ts.strftime("%H:%M")
                if gapped:
                    state = "pending"
                elif b["Low"] > lim:
                    res.update(result="損切り発動", sell=trig, stop_filled="売れた")
                    break
                else:
                    res.update(result="損切り発動", sell=lim, stop_filled="売れた")
                    break
            elif not first and b["High"] >= target:
                res.update(result="利確", sell=target, stop_filled="発動せず",
                           exit_time=ts.strftime("%H:%M"))
                break
        elif state == "pending" and b["High"] >= lim:
            res.update(result="損切り発動", sell=lim, stop_filled="売れた",
                       memo="窓を開けて指値の下まで下げたが、指値まで戻って売れた")
            break
        prev_bar_close = float(b["Close"])
    else:
        last = float(after["Close"].iloc[-1])
        if state == "pending":
            res.update(sell=last, stop_filled="売れなかった", exit_time="11:30")
            if last <= floor_price:
                res.update(result="ストップ安で売れず", memo="11:30にストップ安")
            else:
                res.update(result="損切り発動",
                           memo="窓を開けて指値の下まで下げ、指値で売れず11:30の値段で決済")
        else:
            res.update(result="引け決済（不成）", sell=last, stop_filled="発動せず",
                       exit_time="11:30")
    if res["sell"] is not None:
        res["pnl"] = round((res["sell"] - buy) * 100)
    return res


# ---------- データ取得 ----------
def load_universe() -> pd.DataFrame:
    # 一覧ファイルの名前（.xls/.xlsx）や置き場所が変わることがあるので、案内ページからリンクを探す
    page = requests.get(JPX_PAGE, headers=UA, timeout=60)
    page.raise_for_status()
    m = re.search(r'href="([^"]*data_j\.xlsx?)"', page.text)
    if not m:
        raise RuntimeError("JPXの上場銘柄一覧のリンクが見つかりませんでした")
    url = requests.compat.urljoin(JPX_PAGE, m.group(1))
    r = requests.get(url, headers=UA, timeout=60)
    r.raise_for_status()
    df = pd.read_excel(io.BytesIO(r.content), dtype={"コード": str})
    df = df[df["市場・商品区分"].isin(TARGET_MARKETS)]
    df["market"] = df["市場・商品区分"].map(TARGET_MARKETS)
    return df[["コード", "銘柄名", "market"]].rename(columns={"コード": "code", "銘柄名": "name"})


def download(symbols: list[str], period: str, interval: str) -> dict[str, pd.DataFrame]:
    import yfinance as yf
    out: dict[str, pd.DataFrame] = {}
    for i in range(0, len(symbols), 80):
        chunk = symbols[i:i + 80]
        for attempt in range(3):
            try:
                df = yf.download(chunk, period=period, interval=interval, group_by="ticker",
                                 auto_adjust=False, progress=False, threads=True)
                break
            except Exception as e:  # noqa: BLE001
                errors.append(f"{interval} {i}: {e}")
                time.sleep(10)
        else:
            continue
        for s in chunk:
            try:
                d = df[s] if isinstance(df.columns, pd.MultiIndex) else df
                d = d.dropna(subset=["Close"])
                if not d.empty:
                    out[s] = d
            except KeyError:
                pass
        time.sleep(2)
    return out


def main() -> int:
    backfill = len(sys.argv) > 1 and sys.argv[1] == "backfill"
    today = datetime.now(JST).date()
    uni = load_universe()
    symbols = [f"{c}.T" for c in uni["code"]]
    print(f"対象 {len(symbols)} 銘柄")
    daily = download(symbols, "6mo", "1d")
    intra = download(symbols, "60d" if backfill else "1d", "5m")
    print(f"日足 {len(daily)} / 5分足 {len(intra)}")

    per_day: dict[str, list[tuple]] = {}
    for s, bars in intra.items():
        idx = bars.index
        idx = idx.tz_convert("Asia/Tokyo") if idx.tz is not None else idx.tz_localize("Asia/Tokyo")
        bars = bars.set_axis(idx.tz_localize(None))
        bars = bars[bars.index.strftime("%H:%M") <= "11:25"]
        d = daily.get(s)
        if d is None:
            continue
        dd = d.copy()
        dd.index = pd.to_datetime(dd.index).tz_localize(None).normalize()
        for day, g in bars.groupby(bars.index.normalize()):
            if not backfill and day.date() != today:
                continue
            prev = dd[dd.index < day]
            if prev.empty:
                continue
            res = simulate(g, float(prev["Close"].iloc[-1]))
            if res is None:
                continue
            close = dd.loc[dd.index == day, "Close"]
            res["close"] = float(close.iloc[-1]) if not close.empty else None
            per_day.setdefault(day.strftime("%Y-%m-%d"), []).append((s, res))

    names = uni.set_index("code")
    rows = []
    for day, items in per_day.items():
        items.sort(key=lambda x: x[1]["gain"], reverse=True)
        for s, res in items[:TOP_N]:
            code = s.replace(".T", "")
            rows.append({"date": day, "time": "09:30", "code": code,
                         "name": names.loc[code, "name"], "market": names.loc[code, "market"],
                         **{k: res.get(k) for k in COLUMNS if k in res}})
    new = pd.DataFrame(rows, columns=COLUMNS)
    if OUT.exists():
        old = pd.read_csv(OUT, dtype={"code": str})
        old = old[~old["date"].isin(new["date"].unique())]
        new = pd.concat([old, new], ignore_index=True)
    new = new.sort_values(["date", "gain"], ascending=[True, False])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    new.to_csv(OUT, index=False)
    print(f"保存 {len(rows)} 行（{len(per_day)} 日分）→ {OUT}")
    for e in errors[:20]:
        print("ERR", e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
