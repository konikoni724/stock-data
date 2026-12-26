"""押し目の水準と取り消しの期限を出す（2026-12-26決定の「押し目の決まり」。株マスター・ルールブック）

押し目と呼ぶところ：上がってきた株（高値をつけた日に、終値が75日線の上・25日線が5営業日前より上）が、
高値（直近20営業日でいちばん高い高値）をつけてから3〜5営業日目に、高値からATR(14)×2〜3下、または25日線まで下げたところ。
1〜2営業日目は「まだ早い」、6営業日目からは押し目と呼ばない。
効き目は試算で確かめられていない（言葉をそろえるための形）。「押し目だから買う」という理由にはしない。

使い方:
  python scripts/pullback_level.py 5803
  python scripts/pullback_level.py 5803 7267 --csv-dir /tmp/stock-data/data/daily
最後にJSONを表示する（レポート・分析でそのまま使える）。日付の期限は、土日・祝日・東証の休みを除いて数えること。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def analyze(code: str, csv_dir: Path) -> dict:
    df = pd.read_csv(csv_dir / f"{code}.csv", parse_dates=["Date"]).set_index("Date").sort_index()
    df = df[["Open", "High", "Low", "Close"]].dropna()
    n = len(df)
    if n < 100:
        return {"code": code, "error": "日足が100日分ない"}
    o, h, l, c = (df[k].values.astype(float) for k in ("Open", "High", "Low", "Close"))
    ma25 = pd.Series(c).rolling(25).mean().values
    ma75 = pd.Series(c).rolling(75).mean().values
    pc = np.concatenate([[np.nan], c[:-1]])
    tr = np.fmax(h - l, np.fmax(np.abs(h - pc), np.abs(l - pc)))
    atr = pd.Series(tr).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean().values
    i = n - 1
    w = h[i - 19:i + 1]
    hh = float(w.max())
    hp = i - 19 + int(np.where(w == hh)[0][-1])
    d = i - hp
    up = bool(c[hp] > ma75[hp] and ma25[hp] > ma25[hp - 5])
    a = float(atr[hp])
    lv2, lv3 = hh - 2 * a, hh - 3 * a

    def ref_high(k: int) -> int:
        """k の日の時点で「前の20営業日でいちばん高い高値」をつけた日（同じ値なら新しい方）"""
        ww = h[k - 20:k]
        return k - 20 + int(np.where(ww == ww.max())[0][-1])

    # その高値について、水準に初めて届いた日（届いた日の時点でも、その高値が20営業日の高値だった場合だけ数える）
    t2 = next((k for k in range(hp + 1, i + 1) if ref_high(k) == hp and l[k] <= lv2), None)
    tm = next((k for k in range(hp + 1, i + 1) if ref_high(k) == hp and c[hp] > ma25[hp] and l[k] <= ma25[k - 1]), None)
    nxt = d + 1

    def touched(k, name):
        """その水準に初めて届いた日の言い方"""
        if k is None:
            return f"{name}：まだ届いていない"
        n_ = k - hp
        kind = "まだ早い（押し目の形に当たらない）" if n_ <= 2 else ("押し目の形" if n_ <= 5 else "6営業日目より後（押し目と呼ばない）")
        return f"{name}：{df.index[k].date()}に届いた（高値から{n_}営業日目＝{kind}）"

    if not up:
        window = "前提に合わない"
        state = "押し目の前提に合わない（高値の日に、終値が75日線の上・25日線が上向き、ではない）"
    else:
        if nxt <= 2:
            window = "まだ早い"
            state = f"まだ早い（次の営業日は高値から{nxt}営業日目。押し目の期間は3〜5営業日目）"
        elif nxt <= 5:
            window = "押し目の期間"
            state = f"押し目の期間（次の営業日は高値から{nxt}営業日目。5営業日目まで）"
        else:
            window = "期限切れ"
            state = f"期限切れ（次の営業日は高値から{nxt}営業日目。押し目とは呼ばない）"
        state += "。" + touched(t2, "値幅2日分の水準") + "。" + (touched(tm, "25日線") if c[hp] > ma25[hp] else "25日線：使わない（高値の日の終値が25日線より下）")
    day = lambda k: None if k is None else {"date": str(df.index[k].date()), "days_from_high": int(k - hp)}
    return {
        "code": code,
        "asof": str(df.index[i].date()),
        "close": round(float(c[i]), 1),
        "high": round(hh, 1),
        "high_date": str(df.index[hp].date()),
        "days_from_high_today": int(d),
        "uptrend_at_high": up,
        "atr14_at_high": round(a, 1),
        "level_atr2": round(lv2, 1),
        "level_atr3": round(lv3, 1),
        "ma25_today": round(float(ma25[i]), 1),
        "ma75_today": round(float(ma75[i]), 1),
        "window": window,
        "state": state,
        "deadline": "高値の日から5営業日目" + (f"＝{df.index[hp + 5].date()}（もう過ぎた）" if hp + 5 <= i else f"（今日からあと{hp + 5 - i}営業日。土日・祝日・東証の休みを除いて数える）"),
        "first_touch_level_atr2": day(t2),
        "first_touch_ma25": day(tm),
        "note": "押し目待ちと書けるのは、window が「まだ早い」か「押し目の期間」で、まだ届いていない水準があるときだけ。効き目は試算で確かめられていない（言葉をそろえるための形）。",
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("codes", nargs="+")
    ap.add_argument("--csv-dir", default=str(ROOT / "data" / "daily"))
    args = ap.parse_args()
    out = [analyze(code, Path(args.csv_dir)) for code in args.codes]
    print(json.dumps(out if len(out) > 1 else out[0], ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
