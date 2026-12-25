"""② ゲーム画面（スパ2X）の解析。どの配信・大会でも共通。

ゲーム画面を 384x288（4:3）に正規化し、その座標でHUDなどの位置を決め打ちする。
見本画像は analyzer/templates/（画面の目印）と assets/chars/（キャラの顔アイコン）。
"""
from pathlib import Path

import cv2
import numpy as np

from .util import imread

ROOT = Path(__file__).resolve().parent.parent
TPL = Path(__file__).resolve().parent / "templates"
GW, GH = 384, 288

# 正規化ゲーム画面上の位置 (x0, y0, x1, y1)
KO = (176, 22, 208, 41)                                  # 体力ゲージ中央の「KO」＝対戦中
PORTRAIT = {1: (2, 40, 34, 80), 2: (350, 40, 382, 80)}   # 顔アイコン
GAUGE = {1: (12, 258, 74, 278), 2: (312, 258, 374, 278)}  # スーパーコンボゲージ（S版には無い）
SELECT_AREA = (100, 170, 290, 210)                       # 「PLAYER SELECT」
CONTINUE_AREA = {1: (0, 0, 160, 24), 2: (224, 0, 384, 24)}  # 負けた側に出る「CONTINUE?」

GAUGE_MIN = 0.25    # ゲージ枠らしさがこれ以上の秒をゲージありとみなす
GAUGE_FRAC = 0.2    # 試合中にゲージありの秒がこの割合を超えればX版（満タン時は「SUPER」点滅で枠が見えない）
CHAR_MIN = 0.70     # 顔アイコン照合の最低一致度


def _gray(img):
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img


_tpl = {k: _gray(imread(str(TPL / f"{k}.png"))) for k in ("ko", "select", "continue")}


def normalize(frame, rect):
    """配信画面からゲーム画面を切り出して 384x288 にする。rect は配信画面に対する割合"""
    h, w = frame.shape[:2]
    x0, y0, x1, y1 = rect
    g = frame[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]
    return cv2.resize(g, (GW, GH), interpolation=cv2.INTER_AREA)


def crop(g, box, pad=0):
    x0, y0, x1, y1 = box
    return g[max(0, y0 - pad):y1 + pad, max(0, x0 - pad):x1 + pad]


def _match(img, tpl):
    return float(cv2.matchTemplate(_gray(img), tpl, cv2.TM_CCOEFF_NORMED).max())


def gauge_score(c):
    """ゲージ枠の上下の灰色の線の強さ（X版は0.4前後、S版は0.1以下）"""
    h = cv2.cvtColor(c, cv2.COLOR_BGR2HSV)
    g = ((h[..., 1] < 60) & (h[..., 2] > 140)).mean(axis=1)
    return float(min(g[3:7].max(), g[14:18].max()))


def features(g):
    """正規化ゲーム画面1枚から、判定に使う値を取り出す"""
    return {
        "ko": _match(crop(g, KO, 6), _tpl["ko"]),
        "sel": _match(crop(g, SELECT_AREA), _tpl["select"]),
        "con1": _match(crop(g, CONTINUE_AREA[1]), _tpl["continue"]),
        "con2": _match(crop(g, CONTINUE_AREA[2]), _tpl["continue"]),
        "gauge1": gauge_score(crop(g, GAUGE[1])),
        "gauge2": gauge_score(crop(g, GAUGE[2])),
        "por1": crop(g, PORTRAIT[1]).copy(),
        "por2": crop(g, PORTRAIT[2])[:, ::-1].copy(),   # 2P側は左右反転して1P側の向きに揃える
    }


_chars = None


def identify_char(portrait):
    """顔アイコン（1P向き）からキャラIDを返す。(id, 一致度)。見本に無ければ (None, 一致度)
    見本は assets/chars/<キャラID>.png。同じキャラの見本を増やすときは <キャラID>_2.png のように付ける"""
    global _chars
    if _chars is None:
        _chars = [(p.stem.split("_")[0], imread(str(p))) for p in sorted((ROOT / "assets" / "chars").glob("*.png"))]
    best, score = None, -1.0
    for cid, t in _chars:
        s = float(cv2.matchTemplate(portrait, t[4:-4, 4:-4], cv2.TM_CCOEFF_NORMED).max())
        if s > score:
            best, score = cid, s
    return (best if score >= CHAR_MIN else None), score


def add_char_sample(cid, portrait):
    """顔アイコンをキャラの見本に加える"""
    global _chars
    from .util import imwrite
    d = ROOT / "assets" / "chars"
    d.mkdir(parents=True, exist_ok=True)
    path, n = d / f"{cid}.png", 1
    while path.exists():
        n += 1
        path = d / f"{cid}_{n}.png"
    imwrite(path, portrait)
    _chars = None
    return path


def detect_rect(frames, min_score=0.7):
    """配信画面からゲーム画面の位置を自動で探す。体力ゲージ中央の「KO」を大きさを変えながら探し、
    見つかった位置と大きさからゲーム画面（4:3）の範囲を、配信画面に対する割合 (x0, y0, x1, y1) で返す。
    見つからなければ None"""
    tpl = _tpl["ko"]
    found = []
    for f in frames:
        g = _gray(f)
        h, w = g.shape
        best = (0, None, None)
        for s in np.arange(0.45, 1.35, 0.01) * (h / 360):
            t = cv2.resize(tpl, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
            if t.shape[0] < 8 or t.shape[0] >= h // 2 or t.shape[1] >= w:
                continue
            r = cv2.matchTemplate(g[:h // 2], t, cv2.TM_CCOEFF_NORMED)
            _, mx, _, loc = cv2.minMaxLoc(r)
            if mx > best[0]:
                best = (mx, s, loc)
        if best[0] >= min_score:
            mx, s, (x, y) = best
            # KO の位置は正規化画面 384x288 の (176, 22) なので、そこから逆算する
            x0, y0 = x - KO[0] * s, y - KO[1] * s
            found.append((x0 / w, y0 / h, (x0 + GW * s) / w, (y0 + GH * s) / h))
    if len(found) < 3:
        return None
    return tuple(float(v) for v in np.median(np.array(found), axis=0))
