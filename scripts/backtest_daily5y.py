"""小型株デイトレ観察の式を、日足5年×全銘柄で近い形にして試算する（2026-12-08、Kasumiの依頼）。

5分足は約60日分しか無いので、日足で次のように置きかえる。
- 選ぶ時刻：9:30 → 寄り付き（始値の前日比）
- 買う値段：9:00〜9:30の値幅の半分押し → 始値 − 前日までのATR(14)×係数（E3は始値で買う）
- 決済：11:30の前場の引け → 大引け（15:30）
- 利確：買値+30円か+50円、損切り：買値−26円で発動 → −30円の指値（損は3,000円とみなす）
- 日足では利確と損切りのどちらが先か、高値が買う前か後かも分からないので、2通りで数える。
  「悲観」＝損切りに届いた日は損切り。利確は終値も利確の値段以上だった日だけ。
  「楽観」＝利確に届いた日は利確。本当の成績はその間。
- ストップ安で引けた日に損切りに届いていたら、その日の終値で売ったとみなす（実際は翌日以降になる）。
注意：今上場している銘柄だけが対象（上場廃止になった銘柄は入らない）。分割の調整で古い値段は実際と少し違う。

使い方: python scripts/backtest_daily5y.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_smallcap as fs  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "smallcap" / "backtest_daily5y.csv"
fs.TARGET_MARKETS = {"プライム（内国株式）": "プライム", "スタンダード（内国株式）": "スタンダード",
                     "グロース（内国株式）": "グロース"}
TOP_N = 5


def limit_width(pc: pd.Series) -> pd.Series:
    bins = [0, 100, 200, 500, 700, 1000, 1500, 2000, 3000, 5000, 7000, 10000, 15000, 20000,
            30000, 50000, 70000, 100000, 150000, 200000, 300000, np.inf]
    widths = [30, 50, 80, 100, 150, 300, 400, 500, 700, 1000, 1500, 3000, 4000, 5000, 7000,
              10000, 15000, 30000, 40000, 50000, 70000]
    return pd.cut(pc, bins=bins, labels=widths, right=False).astype(float)


def floor_tick(p: pd.Series) -> pd.Series:
    t = np.select([p <= 3000, p <= 5000, p <= 30000, p <= 50000], [1, 5, 10, 50], 100)
    return np.floor(p / t + 1e-9) * t


SELECTIONS = {
    "D1 寄り付きの値上がり率上位5": ("gap", False, lambda f: f),
    "D2 寄り付きの値下がり率上位5（反発狙い）": ("gap", True, lambda f: f),
    "D3 値下がり率上位5（株価300〜2,670円・前日売買代金1億円以上）": (
        "gap", True, lambda f: f[(f.Open >= 300) & (f.Open <= 2670) & (f.pturn >= 1)]),
    "D4 値上がり率上位5（株価300〜2,670円・前日売買代金1億円以上）": (
        "gap", False, lambda f: f[(f.Open >= 300) & (f.Open <= 2670) & (f.pturn >= 1)]),
    "D5 寄り付き−3〜−8%で前日売買代金上位5": (
        "pturn", False, lambda f: f[(f.gap <= -0.03) & (f.gap >= -0.08)]),
}
ENTRIES = {"E1 始値−ATR×0.25": 0.25, "E2 始値−ATR×0.5": 0.5, "E3 始値で買う": 0.0}
UNIVERSES = {"全市場": None, "グロース・スタンダード": {"グロース", "スタンダード"}}
TAKES = [30, 50]


def main() -> int:
    uni = fs.load_universe()
    mk = dict(zip(uni["code"] + ".T", uni["market"]))
    daily = fs.download(list(mk), "5y", "1d")
    print(f"日足 {len(daily)} / {len(mk)} 銘柄")
    parts = []
    for s, d in daily.items():
        d = d.copy()
        d.index = pd.to_datetime(d.index).tz_localize(None).normalize()
        d = d[["Open", "High", "Low", "Close", "Volume"]].astype(float)
        d = d[(d.Open > 0) & (d.Volume > 0)]
        pc = d.Close.shift(1)
        tr = pd.concat([d.High - d.Low, (d.High - pc).abs(), (d.Low - pc).abs()], axis=1).max(axis=1)
        d["pc"] = pc
        d["atr"] = tr.rolling(14).mean().shift(1)
        d["pturn"] = (d.Close * d.Volume).shift(1) / 1e8
        d["gap"] = d.Open / pc - 1
        d["sym"], d["market"] = s, mk[s]
        parts.append(d.dropna(subset=["pc", "atr"]))
    A = pd.concat(parts).rename_axis("date").reset_index()
    A = A[A.gap.abs() < 0.5]  # 分割・併合のずれを除く
    A["floor"] = A.pc - limit_width(A.pc)
    A["year"] = A.date.dt.year
    years = sorted(A.year.unique())
    print(f"{A.date.nunique()} 営業日・{len(A)} 銘柄日（{A.date.min().date()}〜{A.date.max().date()}）")

    rows = []
    for uname, ms in UNIVERSES.items():
        U = A if ms is None else A[A.market.isin(ms)]
        for sname, (key, asc, filt) in SELECTIONS.items():
            F = filt(U)
            F = F.sort_values(["date", key], ascending=[True, asc]).groupby("date").head(TOP_N)
            for ename, k in ENTRIES.items():
                buy = floor_tick(F.Open - k * F.atr)
                ok = (buy > 0) & (F.Low <= buy)
                for take in TAKES:
                    T = F[ok].assign(buy=buy[ok])
                    hit_t = T.High >= T.buy + take
                    hit_s = T.Low <= T.buy - 26
                    stuck = hit_s & (T.Close <= T["floor"])
                    close_pnl = (T.Close - T.buy) * 100
                    stop_pnl = np.where(stuck, close_pnl, -3000)
                    # 悲観：損切りに届いた日は損切り。高値が買いより前だったかもしれないので、
                    # 利確は「終値も利確の値段以上」で、買ったあとに届いたと確かな日だけ数える
                    sure_t = T.Close >= T.buy + take
                    pes = np.where(hit_s, stop_pnl, np.where(sure_t, take * 100, close_pnl))
                    opt = np.where(hit_t, take * 100, np.where(hit_s, stop_pnl, close_pnl))
                    T = T.assign(pes=pes, opt=opt)
                    row = {"対象": uname, "選び方": sname, "買う値段": ename, "利確の幅": take,
                           "件数": len(F), "約定": len(T), "約定率": round(len(T) / max(len(F), 1), 3),
                           "両方に届いた割合": round(float((hit_t & hit_s).mean()), 3) if len(T) else None,
                           "悲観 1回あたり": round(float(T.pes.mean()), 0) if len(T) else None,
                           "楽観 1回あたり": round(float(T.opt.mean()), 0) if len(T) else None,
                           "悲観 合計": float(T.pes.sum()), "楽観 合計": float(T.opt.sum()),
                           "悲観 勝率": round(float((T.pes > 0).mean()), 3) if len(T) else None,
                           "楽観 勝率": round(float((T.opt > 0).mean()), 3) if len(T) else None,
                           "ストップ安で売れず": int(stuck.sum())}
                    for y in years:
                        Y = T[T.year == y]
                        row[f"{y} 悲観"] = float(Y.pes.sum())
                        row[f"{y} 楽観"] = float(Y.opt.sum())
                    rows.append(row)
                    print(uname, sname, ename, take, row["悲観 合計"], row["楽観 合計"])
    S = pd.DataFrame(rows).sort_values("悲観 合計", ascending=False)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    S.to_csv(OUT, index=False)
    print(f"保存 {OUT}（{len(S)} 通り）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
