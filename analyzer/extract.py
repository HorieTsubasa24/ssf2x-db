"""本編区間の判定と、試合の抽出（選手・キャラ・版・勝敗・スコア）"""
from collections import Counter

import numpy as np

from . import game

UNKNOWN = "Unknown"
NAME_DIFF = 10   # 選手名欄の画像がこれ以上変われば、表示が切り替わったとみなす


def segments(F, lay):
    """本編の目印が映る秒をつなぎ、短い途切れは埋め、短すぎる区間は捨てる"""
    th = lay.get("thresholds", {})
    gap, min_len = th.get("merge_gap", 120), th.get("min_segment", 300)
    on = np.flatnonzero(F["marker"] >= lay["marker_min"])
    if not len(on):
        return []
    segs = [[on[0], on[0]]]
    for i in on[1:]:
        if i - segs[-1][1] <= gap:
            segs[-1][1] = i
        else:
            segs.append([i, i])
    return [(int(a), int(b)) for a, b in segs if b - a + 1 >= min_len]


def find_games(F, segs, opening=False):
    """「キャラ選択画面 → 対戦（KOマークあり）→ 負けた側にCONTINUE」を1試合とする。
    CONTINUE の後、次のキャラ選択までに出る対戦（CPU戦・乱入待ち）は数えない。
    opening=True なら、メンバー表が両側とも光り始めた秒も試合の区切りとみなす
    （練習対戦からキャラ選択なしで本編が始まったとき用）。"""
    sel, ko = F["sel"] > 0.6, F["ko"] > 0.6
    con = np.where(F["con1"] > 0.6, 1, np.where(F["con2"] > 0.6, 2, 0))
    # 対戦中に1秒だけ誤って検出されることがあるので、続けて映るもの（3秒のうち2秒以上）を使う。
    # 1秒だけのものは、すぐ（12秒以内に）キャラ選択へ移り、その間に続けて映るものがないときに限る
    held = np.array([bool(c) and (con[k:k + 3] == c).sum() >= 2 for k, c in enumerate(con)])
    con = np.array([c if held[k] or (c and sel[k:k + 13].any() and not held[k:k + 13].any()) else 0
                    for k, c in enumerate(con)])
    inside = np.zeros(len(ko), bool)
    for a, b in segs:
        inside[a:b + 1] = True
    first = -1
    if opening:
        both = (F["hl"] >= 0).all(axis=1) & inside
        first = next((k for k in np.flatnonzero(both) if both[k:k + 30].mean() > 0.9), -1)
    games, start, wait_select, i = [], None, False, 0
    while i < len(ko):
        if sel[i] or i == first:
            if sel[i] and start is not None:
                side = _replaced(F, start, i, ko)
                if side:
                    games.append((start, i, side))
            start, wait_select = None, False
        elif not wait_select:
            if ko[i] and start is None and not con[i] and inside[i]:
                start = i
            if start is not None and con[i]:
                games.append((start, i, int(con[i])))   # (開始秒, 終了秒, 負けた側)
                start, wait_select = None, True
        i += 1
    return games


def _replaced(F, start, end, ko):
    """CONTINUE が映らないままキャラ選択へ移った対戦（KOマークが30秒以上）で、負けた側を返す（分からなければ 0）。
    次の対戦でメンバー表の強調行が片側だけ別の行に移っていれば、その側が負けて交代したとみなす"""
    during = [i for i in range(start, end) if ko[i]]
    if len(during) < 30:
        return 0
    k = next((i for i in range(end, min(end + 60, len(ko))) if ko[i] and F["sel"][i] <= 0.6), None)
    if k is None:
        return 0
    row = lambda idx, s: _mode(F["hl"][idx, s].tolist())
    old = [row(during, s) for s in (0, 1)]
    new = [row(list(range(k, min(k + 20, len(ko)))), s) for s in (0, 1)]
    if min(old + new) < 0:
        return 0
    moved = [a != b for a, b in zip(old, new)]
    return 1 if moved == [True, False] else 2 if moved == [False, True] else 0


def _mode(vals, ignore=-1):
    c = Counter(v for v in vals if v != ignore)
    return c.most_common(1)[0][0] if c else ignore


def extract(F, segs, roster, bar=None):
    """試合の一覧を返す（引数は _extract と同じ）。どちらの残り数も0にならずに終わるときは、最初の試合が
    練習対戦と続いていて落ちた可能性があるので、それを足して決着がつく場合だけ足した結果を使う。"""
    out = _extract(F, segs, roster, bar)
    if not _decided(out):
        alt = _extract(F, segs, roster, bar, opening=True)
        if _decided(alt) and len(alt) == len(out) + 1:
            return alt
    return out


def _decided(out):
    return bool(out) and min(out[-1]["s1"], out[-1]["s2"]) <= 0


def _extract(F, segs, roster, bar=None, opening=False):
    """試合の一覧を返す。roster = {1: [行ごとの名前], 2: [...]}
    bar(秒, 側) は選手名欄から読んだ名前（読めなければ None）。メンバー表の強調行より確実なので優先する"""
    ko = F["ko"] > 0.6
    raw = find_games(F, segs, opening)
    # 表示の状態 = (強調行, 選手名欄の画像)。どちらかが変われば「切り替わった」とみなす
    state = lambda i, s: (int(F["hl"][i, s - 1]), F["nb"][i, s - 1].astype(float))
    changed = lambda st, ref: ref is None or st[0] != ref[0] or np.abs(st[1] - ref[1]).mean() > NAME_DIFF

    # 1) 各対戦の、試合終盤で3秒以上続いた表示（表示の修正は試合の途中でも起こるため）
    games = []
    for a, b, loser in raw:
        kidx = [i for i in range(a, b) if ko[i]]
        if not kidx:
            continue
        # 試合終了直前（CONTINUE の数秒前）の修正も拾えるよう、安定の確認は試合後の数秒も含めて見る
        tail = range(kidx[0], min(b + 4, len(ko)))
        pick = {s: next((i for i in reversed(tail) if i <= b and
                         all(not changed(state(j, s), state(i, s)) for j in range(i + 1, min(i + 4, len(ko))))), kidx[0])
                for s in (1, 2)}
        games.append({"a": a, "b": b, "loser": int(loser), "kidx": kidx, "pick": pick})
    # 本編の試合は、試合中ずっと両側のメンバー表が強調されている（それ以前は練習・待機中の対戦）。
    # 開始直後に前回の表示の名残が一瞬出ることがあるため、試合中の半分以上で強調されているかで見る
    def live(g):
        hl = F["hl"][g["kidx"]]
        return np.mean((hl[:, 0] >= 0) & (hl[:, 1] >= 0)) >= 0.5
    while games and not live(games[0]):
        games.pop(0)
    # 2) 東西戦のルールと矛盾する対戦を除く：次の対戦で「勝った側だけ」が交代していれば、
    #    その対戦は数に入らなかった（やり直し・練習など）とみなす
    k = 0
    while k + 1 < len(games):
        g, h = games[k], games[k + 1]
        L, W = g["loser"], 3 - g["loser"]
        st = lambda x, s: state(x["pick"][s], s)
        if changed(st(h, W), st(g, W)) and not changed(st(h, L), st(g, L)):
            games.pop(k)
            k = max(0, k - 1)
        else:
            k += 1

    out, prev, prev_loser = [], {1: None, 2: None}, None
    for gi, g in enumerate(games):
        a, b, loser, kidx = g["a"], g["b"], g["loser"], g["kidx"]
        nxt = games[gi + 1] if gi + 1 < len(games) else None
        m = {"start": a, "end": b, "winner": 2 if loser == 1 else 1, "unsure": []}
        for s in (1, 2):
            pick = g["pick"][s]
            # 前の試合で負けた側が、試合の最後まで前の試合と同じ表示なら Unknown
            if prev_loser == s and not changed(state(pick, s), prev[s]):
                pick = None
                # 試合後、次の試合までの間に「前の試合とも次の試合とも違う表示」が出ていれば、
                # 終わった試合の分の遅れた修正とみなす（推定なので要確認にする）
                end = nxt["a"] if nxt else min(b + 60, len(ko))
                nstate = state(nxt["pick"][s], s) if nxt else None
                for i in range(b, end - 2):
                    st = state(i, s)
                    if (st[0] >= 0 and changed(st, prev[s]) and (nstate is None or changed(st, nstate))
                            and not changed(state(i + 1, s), st) and not changed(state(i + 2, s), st)):
                        pick = i
                        m["unsure"].append(f"{s}Pの選手名は試合後に修正された表示から推定")
                        break
            if pick is None:
                m[f"p{s}"] = UNKNOWN
                m["unsure"].append(f"{s}Pの選手名の切り替わりなし")
            else:
                row = int(F["hl"][pick, s - 1])
                listed = roster[s][row] if row >= 0 and roster[s][row] else UNKNOWN
                shown = bar(pick, s) if bar else None
                m[f"p{s}"] = shown or listed
                if shown and listed != UNKNOWN and not listed.startswith("?") and shown != listed:
                    m["unsure"].append(f"{s}Pの選手名がメンバー表（{listed}）と違う")
                if m[f"p{s}"] == UNKNOWN:
                    m["unsure"].append(f"{s}Pの選手名を読めない")
                prev[s] = state(pick, s)
            # キャラ（顔アイコン）と版（スーパーコンボゲージの有無）
            por = np.median(F["por"][kidx[:40], s - 1], axis=0).astype(np.uint8)
            cid, _ = game.identify_char(por)
            m[f"c{s}"] = cid
            m[f"por{s}"] = por
            if cid is None:
                m["unsure"].append(f"{s}Pのキャラ不明")
            frac = float(np.mean(F[f"gauge{s}"][kidx] >= game.GAUGE_MIN))
            m[f"v{s}"] = "X" if (cid == "akuma" or frac > game.GAUGE_FRAC) else "S"
        prev_loser = loser
        out.append(m)

    return _scores_and_end(out, roster)


def _scores_and_end(out, roster):
    """残り数は画面の数字を使わず（表示が遅れる・更新されないことがある）、勝敗から計算する。
    開始人数 = メンバー表の枠の数。負け数が開始人数に達した試合で東西戦は決着とし、それ以降の試合は除く。"""
    lives = {s: sum(1 for n in roster[s] if n) for s in (1, 2)}
    lost = {1: 0, 2: 0}
    for k, m in enumerate(out):
        lost[2 if m["winner"] == 1 else 1] += 1
        m["s1"], m["s2"] = lives[1] - lost[1], lives[2] - lost[2]
        if m["s1"] <= 0 or m["s2"] <= 0:
            return out[:k + 1]
    return out
