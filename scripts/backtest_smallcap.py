"""小型株デイトレ観察の「別の式」を、5分足が残っている過去約60日分でまとめて試算する。

選び方（9:30時点で選ぶ）× 買う値段 × 利確の幅 の組み合わせごとに、
件数・約定率・勝率・平均損益・合計・前半/後半の合計を data/smallcap/backtest_summary.csv に残す。
損切りはどれも「買値−26円で発動 → −30円の指値」（損は最大3,000円）、11:30に不成で決済。
判定の決めごとは fetch_smallcap.simulate と同じ（迷うところは損の側に倒す）。

使い方: python scripts/backtest_smallcap.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_smallcap import (download, floor_tick, load_universe, simulate)  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "smallcap" / "backtest_summary.csv"
TRADES = ROOT / "data" / "smallcap" / "backtest_trades.csv"
TOP_N = 5

SELECTIONS = {
    "S1 値上がり率上位5": lambda f: f.sort_values("gain", ascending=False),
    "S2 値上がり率3〜8%で売買代金上位5": lambda f: f[(f.gain >= 0.03) & (f.gain <= 0.08)]
        .sort_values("turnover", ascending=False),
    "S3 値上がり率6〜10位": lambda f: f.sort_values("gain", ascending=False).iloc[5:],
    "S4 プラスの中で売買代金上位5": lambda f: f[f.gain > 0].sort_values("turnover", ascending=False),
    "S5 値下がり率上位5（反発狙い）": lambda f: f.sort_values("gain"),
    "S6 株価300〜2,670円・売買代金1億円以上の値上がり率上位5": lambda f:
        f[(f.p930 >= 300) & (f.p930 <= 2670) & (f.turnover >= 1)].sort_values("gain", ascending=False),
}
ENTRIES = {
    "E1 9:00〜9:30の値幅の半分押し": lambda r: floor_tick(r.p930 - r.rng / 2),
    "E2 VWAP（9:00〜9:30）": lambda r: floor_tick(r.vwap),
    "E3 9:30の値段": lambda r: floor_tick(r.p930),
    "E4 9:00〜9:30の安値": lambda r: floor_tick(r.low30),
}
TAKES = [30, 50]


def features(bars: pd.DataFrame, prev_close: float) -> dict | None:
    hhmm = bars.index.strftime("%H:%M")
    op = bars[(hhmm >= "09:00") & (hhmm < "09:30")]
    if op.empty or "09:25" not in set(hhmm) or op["Volume"].sum() <= 0:
        return None
    p930 = float(bars[hhmm == "09:25"]["Close"].iloc[-1])
    typ = (op["High"] + op["Low"] + op["Close"]) / 3
    return {"p930": p930, "gain": p930 / prev_close - 1,
            "rng": float(op["High"].max() - op["Low"].min()),
            "low30": float(op["Low"].min()),
            "vwap": float((typ * op["Volume"]).sum() / op["Volume"].sum()),
            "turnover": float((op["Close"] * op["Volume"]).sum()) / 1e8}


def main() -> int:
    uni = load_universe()
    symbols = [f"{c}.T" for c in uni["code"]]
    daily = download(symbols, "6mo", "1d")
    intra = download(symbols, "60d", "5m")
    print(f"日足 {len(daily)} / 5分足 {len(intra)}")

    feats, store = [], {}
    for s, bars in intra.items():
        d = daily.get(s)
        if d is None:
            continue
        idx = bars.index
        idx = idx.tz_convert("Asia/Tokyo") if idx.tz is not None else idx.tz_localize("Asia/Tokyo")
        bars = bars.set_axis(idx.tz_localize(None))
        bars = bars[bars.index.strftime("%H:%M") <= "11:25"]
        dd = d.copy()
        dd.index = pd.to_datetime(dd.index).tz_localize(None).normalize()
        for day, g in bars.groupby(bars.index.normalize()):
            prev = dd[dd.index < day]
            if prev.empty:
                continue
            pc = float(prev["Close"].iloc[-1])
            f = features(g, pc)
            if f is None:
                continue
            key = (day.strftime("%Y-%m-%d"), s)
            feats.append({"date": key[0], "sym": s, **f})
            store[key] = (g, pc)
    F = pd.DataFrame(feats)
    days = sorted(F["date"].unique())
    half = set(days[: len(days) // 2])
    print(f"{len(days)} 日分・{len(F)} 銘柄日")

    rows, trades = [], []
    for sname, sel in SELECTIONS.items():
        picks = pd.concat([sel(g).head(TOP_N) for _, g in F.groupby("date")])
        for ename, ent in ENTRIES.items():
            for take in TAKES:
                res = []
                for r in picks.itertuples():
                    g, pc = store[(r.date, r.sym)]
                    out = simulate(g, pc, buy=ent(r), take=take)
                    if out is None:
                        continue
                    res.append({"date": r.date, "code": r.sym.replace(".T", ""),
                                "result": out["result"], "pnl": out.get("pnl")})
                R = pd.DataFrame(res)
                f = R[R.result != "未約定"]
                byday = f.groupby("date")["pnl"].sum()
                first = f[f.date.isin(half)]["pnl"].sum()
                rows.append({
                    "選び方": sname, "買う値段": ename, "利確の幅": take,
                    "件数": len(R), "約定": len(f), "約定率": round(len(f) / max(len(R), 1), 3),
                    "利確": int((f.result == "利確").sum()),
                    "損切り": int(f.result.isin(["損切り発動", "ストップ安で売れず"]).sum()),
                    "引け決済": int((f.result == "引け決済（不成）").sum()),
                    "勝率": round(float((f.pnl > 0).mean()), 3) if len(f) else None,
                    "平均利益": round(float(f[f.pnl > 0].pnl.mean()), 0) if (f.pnl > 0).any() else None,
                    "平均損失": round(float(f[f.pnl < 0].pnl.mean()), 0) if (f.pnl < 0).any() else None,
                    "1回あたり": round(float(f.pnl.mean()), 0) if len(f) else None,
                    "合計": float(f.pnl.sum()),
                    "前半の合計": float(first), "後半の合計": float(f.pnl.sum() - first),
                    "プラスの日": int((byday > 0).sum()), "取引した日": int(len(byday)),
                    "1日5000円超の損の日": int((byday < -5000).sum()),
                })
                for t in res:
                    trades.append({"選び方": sname, "買う値段": ename, "利確の幅": take, **t})
                print(sname, ename, take, rows[-1]["合計"])
    S = pd.DataFrame(rows).sort_values("合計", ascending=False)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    S.to_csv(OUT, index=False)
    pd.DataFrame(trades).to_csv(TRADES, index=False)
    print(f"保存 {OUT}（{len(S)} 通り）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
