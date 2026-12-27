"""試合の間が編集で詰められ、「CONTINUE?」が見出しに隠れる配信（バーサス東西戦など）の解析と試合の抽出

    試合の開始 = VS画面（無ければ最初に対戦が映った秒）
    試合の終了 = どちらかの勝ち星が2つになった秒。星が2つになった側の勝ち
    選手名     = 上部の選手名欄（メンバー表は行数が毎回変わり、途中で切り替わるため使わない）
    エキシビション = 見出しが「EAST vs WEST」でない試合

レイアウト設定に "extractor": "stars" と書いた大会だけで使う。TINK東西戦の処理（extract.py）とは独立。
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

from . import game, overlay
from .util import imread

STAR = {1: (0, 14, 48, 46), 2: (336, 14, 384, 46)}  # 勝ち星が並ぶ帯（画面位置の検出のずれを見込んで広めに取る）
STAR_GAP = 10       # 隣の星とみなす最小の間隔
STAR_MIN = 0.60
KO_MIN = 0.6
VS_MIN = 0.12       # VS画面の紫の地がこの割合を超える（対戦中は0.1未満。古い回は色が薄く0.1〜0.3）
NAME_DIFF = 3       # 選手名欄の画像の差がこれを超えれば別の表示（実測: 同じ名前は2.1以下、別の名前は3.9以上）
GAUGE_BOX = {1: (2, 250, 86, 286), 2: (300, 250, 384, 286)}  # ゲージの周り（位置のずれを見込んで広めに取る）
GAUGE_NEAR = 0.3    # ゲージの判別の中央値が0を超えればX版（実測: S版は-0.48以下、X版は0.42以上）。0との差がこれ以内なら目で確かめる
GAUGE_SAMPLES = 60  # ゲージの位置を測るのに使う対戦中の画面の数
KEYS = ("marker", "ko", "s11", "s12", "s21", "s22", "vs", "head", "shape1", "shape2")
_star = None
_shape = None


def star_scores(g):
    """勝ち星の一致度 [1Pの1番目, 1Pの2番目, 2Pの1番目, 2Pの2番目]。帯の中で星に似た場所を、似ている順に2か所探す"""
    global _star
    if _star is None:
        _star = imread(str(game.TPL / "star.png"))
    out = []
    for s in (1, 2):
        r = cv2.matchTemplate(game.crop(g, STAR[s]), _star, cv2.TM_CCOEFF_NORMED).max(axis=0)
        x = int(r.argmax())
        out.append(float(r[x]))
        r[max(0, x - STAR_GAP + 1):x + STAR_GAP] = -1
        out.append(float(r.max()))
    return out


def gauge_feat(c, side):
    """ゲージの周りの輪郭の向き（4画素マスごとに8方向）。2P側は左右を反転して1P側にそろえる"""
    c = cv2.resize(c[:, ::-1] if side == 2 else c, (84, 36))
    c = cv2.GaussianBlur(cv2.cvtColor(c, cv2.COLOR_BGR2GRAY).astype(np.float32), (3, 3), 0)
    x, y = cv2.Sobel(c, cv2.CV_32F, 1, 0), cv2.Sobel(c, cv2.CV_32F, 0, 1)
    m, t = np.hypot(x, y), ((np.arctan2(y, x) % np.pi) / np.pi * 8).astype(int) % 8
    h = np.stack([cv2.blur(m * (t == k), (5, 5))[2::4, 2::4] for k in range(8)], -1)
    return np.sqrt(h / (h.sum(-1, keepdims=True).mean() + 8)).ravel()


def _gauge_crop(g, side, off):
    (x0, y0, x1, y1), (dx, dy) = GAUGE_BOX[side], off
    p = 20   # ずらした枠が画面の外に出てもよいように、端を延ばしておく
    return cv2.copyMakeBorder(g, p, p, p, p, cv2.BORDER_REPLICATE)[y0 + dy + p:y1 + dy + p, x0 + dx + p:x1 + dx + p]


def gauge_scores(g, off=((0, 0), (0, 0))):
    """[1P, 2P] のゲージ（または「SUPER」の文字）がある側に正、ない側に負の値。
    枠の色は映像の取り込み方で変わり、白い床は枠の線と紛らわしいので、確認済みの試合から学習した輪郭の形で見分ける。
    off は gauge_offset で測った、その動画でのゲージの位置のずれ [1P, 2P]"""
    global _shape
    if _shape is None:
        z = np.load(game.TPL / "gauge_shape.npz")
        _shape = z["w"], float(z["r"])
    return [float(gauge_feat(_gauge_crop(g, s, off[s - 1]), s) @ _shape[0] - _shape[1]) for s in (1, 2)]


def gauge_offset(screens):
    """動画ごとのゲージの位置のずれ [(横, 縦), (横, 縦)]（1P, 2P）。画面の切り出し位置は動画ごとに数画素ずれ、
    そのままでは普通のキャラをS版と間違える。ほとんどの試合はX版なので、判定値の平均が一番高くなる位置を採る"""
    def mean(d):
        return np.mean([gauge_scores(g, (d, d)) for g in screens], axis=0)
    if not len(screens):
        return [(0, 0), (0, 0)]
    t = {(x, y): mean((x, y)) for x in range(-9, 10, 3) for y in range(-15, 13, 3)}
    out = []
    for s in (0, 1):
        bx, by = max(t, key=lambda d: t[d][s])
        for d in ((x, y) for x in range(bx - 2, bx + 3) for y in range(by - 2, by + 3)):
            if d not in t:
                t[d] = mean(d)
        best = max(t, key=lambda d: t[d][s])
        out.append(best if t[best][s] > 0 else (0, 0))   # ゲージのある画面が少なく、位置を決められないとき
    return out


def _find_gauge(frames, lay):
    """動画全体から対戦中の画面を等間隔に選び、ゲージの位置のずれを測る"""
    def one(f):
        im = imread(str(f))
        g = game.normalize(im, lay["game_rect"])
        return g if game.features(g)["ko"] > KO_MIN and overlay.marker_score(im, lay) >= lay["marker_min"] else None
    with ThreadPoolExecutor(4) as ex:
        gs = [g for g in ex.map(one, frames[::max(1, len(frames) // (GAUGE_SAMPLES * 3))]) if g is not None]
    return gauge_offset(gs[::max(1, len(gs) // GAUGE_SAMPLES)])


def vs_score(g):
    """VS画面の紫の地の割合（暗転の途中でも色合いで分かる）"""
    h = cv2.cvtColor(g[30:270], cv2.COLOR_BGR2HSV)
    return float(((h[..., 0] > 133) & (h[..., 0] < 152) & (h[..., 1] > 180) & (h[..., 2] > 35)).mean())


def scan(frames, lay, cache, rescan=False):
    cache = Path(cache)
    if cache.exists() and not rescan:
        z = np.load(cache, allow_pickle=True)
        if str(z["layout"]) == lay["name"] and len(z["ko"]) == len(frames) and "gauge_off" in z.files:
            return {k: z[k] for k in z.files}
    off = _find_gauge(frames, lay)
    head = imread(str(overlay.LAYOUT_DIR / lay["heading"]["image"]))

    def one(f):
        im = imread(str(f))
        g = game.normalize(im, lay["game_rect"])
        ft = game.features(g)
        hd = float(cv2.matchTemplate(overlay.px(im, lay["heading"]["rect"]), head, cv2.TM_CCOEFF_NORMED).max())
        v = [overlay.marker_score(im, lay), ft["ko"], *star_scores(g), vs_score(g), hd, *gauge_scores(g, off)]
        return v, (ft["por1"], ft["por2"]), (overlay.name_crop(im, lay, 1), overlay.name_crop(im, lay, 2))
    with ThreadPoolExecutor(4) as ex:
        rows = list(ex.map(one, frames))
    out = {k: np.array([r[0][i] for r in rows]) for i, k in enumerate(KEYS)}
    out.update(layout=lay["name"], gauge_off=np.array(off), por=np.array([r[1] for r in rows]), nb=np.array([r[2] for r in rows]))
    np.savez_compressed(cache, **out)
    return out


def find_games(F, lay):
    """[(開始秒, 決着秒, 勝った側)]。決着が映っていない対戦は勝った側を None とする"""
    n = len(F["ko"])
    inside = F["marker"] >= lay["marker_min"]
    ko = (F["ko"] > KO_MIN) & inside
    vs = (F["vs"] > VS_MIN) & inside
    # 星2つ。背景の見間違いを避けるため、1つ目の星も同時に見えていることを条件にする
    two = {s: ko & (F[f"s{s}1"] > STAR_MIN) & (F[f"s{s}2"] > STAR_MIN) for s in (1, 2)}
    games, start, seen, i = [], None, False, 0
    while i < n:
        if vs[i]:
            if seen:
                games.append((start, i, None))
            if start is None or seen:
                start = i
            seen = False
        elif ko[i]:
            w = next((s for s in (1, 2) if two[s][i] and two[s][i:i + 3].sum() >= 2), None)
            if w and seen:
                games.append((start, i, w))
                start, seen = None, False
                while i < n and (two[w][i] or not ko[i]) and not vs[i]:   # 決着後の画面を読み飛ばす
                    i += 1
                continue
            if not w:
                start, seen = (i if start is None else start), True
        i += 1
    if seen:
        games.append((start, n - 1, None))
    return games


def _changed(F, i, j, s):
    return np.abs(F["nb"][i, s - 1].astype(float) - F["nb"][j, s - 1].astype(float)).mean() > NAME_DIFF


def extract(F, lay):
    """試合の一覧。選手名は、名前を読むべき秒 pick{側} だけを決めて返す（読むのは read_names）"""
    games = find_games(F, lay)
    out = []
    for a, b, w in games:
        kidx = [i for i in range(a, b + 1) if F["ko"][i] > KO_MIN]
        m = {"start": a, "end": b, "winner": w, "unsure": [], "s1": None, "s2": None,
             "exhibition": bool(np.median(F["head"][kidx]) < lay["heading"]["min"])}
        if w is None:
            m["unsure"].append("決着の場面が映っていない")
        for s in (1, 2):
            # 試合中に直された名前が正しいので、決着の時点からさかのぼり、3秒続いた最後の表示を採る
            m[f"pick{s}"] = next((i for i in reversed(kidx) if i - 2 >= a and
                                  not _changed(F, i, i - 1, s) and not _changed(F, i, i - 2, s)), kidx[-1])
            por = np.median(F["por"][kidx[:40], s - 1], axis=0).astype(np.uint8)
            cid, _ = game.identify_char(por)
            m[f"c{s}"], m[f"por{s}"] = cid, por
            if cid is None:
                m["unsure"].append(f"{s}Pのキャラ不明")
            gs = float(np.median(F[f"shape{s}"][kidx]))
            m[f"v{s}"] = "X" if (cid == "akuma" or gs > 0) else "S"
            if cid != "akuma" and abs(gs) < GAUGE_NEAR:
                print(f"      版が微妙: {a}秒 {s}P {cid} {m[f'v{s}']} {gs:.3f}")
        out.append(m)
    # 決着後の画面が一瞬だけ対戦中に見えたもの（数秒で、決着もない）は試合ではない
    out = [m for m in out if m["winner"] or m["end"] - m["start"] >= 5]
    # 挑戦者が入る直前のCPU戦が映ることがある。決着がなく、両側の選手名が次の試合と同じなら除く
    out = [m for m, h in zip(out, out[1:] + [None]) if m["winner"] or h is None or
           any(_changed(F, m[f"pick{s}"], h[f"pick{s}"], s) for s in (1, 2))]
    # 動画の最後に、決着後のCPU戦などが映ることがある。最後に決着した試合より後で、両側の選手名がそのままなら除く
    last = max((i for i, m in enumerate(out) if m["winner"]), default=None)
    if last is not None:
        while len(out) > last + 1 and not any(_changed(F, out[last][f"pick{s}"], out[-1][f"pick{s}"], s) for s in (1, 2)):
            out.pop()
    # 東西戦では負けた側だけが交代する。合わないところは要確認にする（エキシビションは対象外）
    for g, h in zip(out, out[1:]):
        if g["exhibition"] or h["exhibition"] or g["winner"] is None:
            continue
        L, W = 3 - g["winner"], g["winner"]
        if not _changed(F, g[f"pick{L}"], h[f"pick{L}"], L):
            h["unsure"].append(f"{L}Pは前の試合で負けたのに選手名が変わっていない")
        if _changed(F, g[f"pick{W}"], h[f"pick{W}"], W):
            h["unsure"].append(f"{W}Pは前の試合で勝ったのに選手名が変わっている")
    return out


def read_names(matches, lay, full_frame, ai=True):
    """各試合の選手名を選手名欄から読んで m["p1"], m["p2"] に入れる。
    辞書にあれば照合で決め、無ければAIで読んで辞書に登録する。戻り値 = (AIが読んだ名前, 読めなかった画像)"""
    from . import llm
    use_ai, ai_names, unknown = None, set(), []
    for k, m in enumerate(matches, 1):
        for s in (1, 2):
            cell = overlay.px(full_frame(m[f"pick{s}"]), lay["names"][f"p{s}"])
            mask = overlay.name_mask(cell)
            if mask is None:
                m[f"p{s}"] = "Unknown"
                m["unsure"].append(f"{s}Pの選手名を読めない")
                continue
            name, sc = overlay.match_name(mask, lay)
            if sc < lay["name_min"]:
                if use_ai is None:
                    use_ai = ai and llm.available()
                name = clean_name(llm.read_name(cell), lay) if use_ai else None
                if name:
                    name = overlay.known_name(name, lay)
                    overlay.add_name(lay, name, mask, ai=True)
                    ai_names.add(name)
                else:
                    name = f"?{s}-{k}"
                    unknown.append((k, s, mask))
                    m["unsure"].append(f"{s}Pの選手名を読めない")
            m[f"p{s}"] = name
    return ai_names, unknown


def clean_name(name, lay):
    """「大将 」「副将 」など、名前の前に付く役職を除く"""
    import re
    return re.sub(lay.get("name_prefix", r"^$"), "", name).strip() or None if name else None
