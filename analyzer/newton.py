"""木曜東西戦（ゲームニュートン）の解析と試合の抽出

    試合の開始 = キャラ選択画面（合間のCPU戦は、選択画面を通らないので数えない）
    試合の終了 = どちらかの勝ち星が2つになった秒
    選手名     = 画面下の選手名欄。「1P TEAM」などで名前が出ない回は、左のメンバー表で四角に囲まれた行
    本編の範囲 = 画面下の残り人数が両側とも1以上で、選手が決まっている試合。どちらかが0になったら本編は終わり

2020年3月〜2026年9月の全77か月の画面で、ゲーム画面と選手名欄の位置が同じことを確かめてある。
左に黒い帯がある回（2021/03/18）は、帯を除いて引き伸ばすと同じ位置になる（fix_band）。
"""
import contextlib
import os
import time
import re
import subprocess
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

from . import game, overlay, stars
from .util import imread, imwrite

SEL_MIN = 0.65
NAME_BOX = {1: (352, 674, 632, 716), 2: (1034, 674, 1280, 716)}   # 以下は1280x720での位置
MID_BOX = (700, 674, 985, 716)
DIGIT_BOX = {1: (590, 672, 700, 718), 2: (970, 672, 1075, 718)}
ROSTER_X = {1: (4, 174), 2: (180, 348)}
ROSTER_Y = (208, 668)
PLACEHOLDER = re.compile(r"^([12]\s*P?\s*(TE?AM)?\s*(\d+\s*[-－]\s*\d+)?\s*([側チ]ーム|側|チーム)?\s*(勝利)?|[ab]|[-－ー―—・.\s]*|[01]?0{5,}|野試合.*|.*勝利|.*配信中)$", re.I)
PREFIX = re.compile(r"^\s*(wild\s*card|ワイルドカード|WC|R|TL|[12]P\s*L)\s*[:：;・\s]\s*(?=\S)|^\s*(WC|wild\s*card|ワイルドカード)(?=[^\s:：;])|^\s*(TL\s*|L[\s　:：]+)(?=[^\x00-\x7f])", re.I)
LIFE = re.compile(r"[\s　]*([●○◯◎⚫⚪•・*＊※✱]+|[①②③④⑤⑥⑦⑧⑨]+|[xX×][23])[\s　]*$")
NOT_NAME = re.compile(r"wild\s*card|ワイルドカード|WC|[0-4]?\d", re.I)
SAME = 0.93   # 文字の画像の一致度がこれ以上なら、同じ文字とみなす
LATE = 20     # 決着の前この秒数以内に変わった表示は、次の試合の選手とみなす
ROW_FILL = False   # True なら、四角ではなく黄色で塗られた行を今の選手とみなす
COUNTS = True      # 残り人数の表示があるか
MID = True         # 案内欄（実況・野試合など）があるか
RETRY = False      # True なら、同じ選手が続けて2回挑める（負けたあとも同じ名前なのが正しい）
KEYS = ("ko", "sel", "s11", "s12", "s21", "s22")
_dig = None


def configure(lay):
    """画面の作りが違う大会（忘年会など）は、レイアウト設定の "geometry" で位置（1280x720）と読み方を差し替える"""
    global NAME_BOX, ROSTER_X, ROSTER_Y, ROW_FILL, COUNTS, MID, RETRY
    g = lay.get("geometry")
    if g:
        NAME_BOX = {1: g["name1"], 2: g["name2"]}
        ROSTER_X, ROSTER_Y = {1: g["roster1"], 2: g["roster2"]}, g["roster_y"]
        ROW_FILL, COUNTS = g["row_fill"], g["counts"]
        MID, RETRY = g.get("mid", COUNTS), g.get("retry", False)


def clean(name):
    """画面の文字から選手名だけを残す。残りライフ（①・●●・＊＊）と「WildCard:」などの前置きを落とす"""
    if not name:
        return None
    # 半角カナは全角にそろえる（ｺﾊﾞﾙﾄ → コバルト）
    name = re.sub(r"[｡-ﾟ]+", lambda m: unicodedata.normalize("NFKC", m[0]), name).strip()
    name = re.sub(r"(?<=[ぁ-んァ-ヶー])[－―‐–—-](?=[ぁ-んァ-ヶー●*＊]|$)", "ー", name)      # 長音を横線と読んだもの
    old = None
    while old != name:
        old = name
        name = re.sub(r"^[●◎⚫⚪]+\s*(?=\S)", "", PREFIX.sub("", LIFE.sub("", name)).strip())      # 残りライフが名前の頭に付く回もある
    return re.sub(r"\s*[:：;]$", "", name) or None


def band(frames):
    """左端の黒い帯の幅（画面に対する割合）。帯がなければ0"""
    pick = frames[len(frames) // 4:len(frames) * 3 // 4:max(1, len(frames) // 40)]
    w = []
    for f in pick:
        im = imread(str(f))
        dark = im[20:-20].max(axis=(0, 2)) < 40
        w.append((int(np.argmin(dark)) if not dark.all() else 0) / im.shape[1])
    m = float(np.median(w))
    return m if m > 0.02 else 0.0


def fix_band(im, b):
    if not b:
        return im
    h, w = im.shape[:2]
    return cv2.resize(im[:, int(round(b * w)):], (w, h), interpolation=cv2.INTER_CUBIC)


def box_row(im, side):
    """メンバー表の四角（1P=ピンク、2P=黄）の (上端, 下端)。720pの画素。無ければ (-1, -1)"""
    k = im.shape[1] / 1280
    (x0, x1), (y0, y1) = ROSTER_X[side], ROSTER_Y
    c = im[int(y0 * k):int(y1 * k), int(x0 * k):int(x1 * k)].astype(int)
    b, g, r = c[..., 0], c[..., 1], c[..., 2]
    if ROW_FILL:
        ys = np.flatnonzero(((r > 150) & (g > 140) & (b < 110)).mean(axis=1) > 0.4)
        return (int(ys[0] / k + y0), int((ys[-1] + 1) / k + y0)) if len(ys) and (ys[-1] - ys[0]) / k <= 30 else (-1, -1)
    m = (r > 130) & (b > 130) & (np.minimum(r, b) - g > 50) if side == 1 else (r > 130) & (g > 130) & (np.minimum(r, g) - b > 70)
    ys = np.flatnonzero(m.mean(axis=1) > 0.85)
    if not len(ys) or not 7 <= (ys[-1] - ys[0]) / k <= 45:
        return -1, -1
    return int(ys[0] / k + y0), int((ys[-1] + 1) / k + y0)


def bar_small(im, side):
    h, w = im.shape[:2]
    x0, y0, x1, y1 = NAME_BOX[side]
    c = im[y0 * h // 720:y1 * h // 720, x0 * w // 1280:x1 * w // 1280]
    return cv2.resize(cv2.cvtColor(c, cv2.COLOR_BGR2GRAY), (100, 15), interpolation=cv2.INTER_AREA)


def read_count(im, side):
    """残り人数（720pの画面から）。読めなければ None"""
    global _dig
    if _dig is None:
        z = np.load(game.TPL / "newton_digits.npz")
        t = z["t"].reshape(len(z["t"]), -1)
        t = t - t.mean(1, keepdims=True)
        _dig = t / np.linalg.norm(t, axis=1, keepdims=True), z["n"]
    x0, y0, x1, y1 = DIGIT_BOX[side]
    c = im[y0:y1, x0:x1].astype(int)
    b, g, r = c[..., 0], c[..., 1], c[..., 2]
    m = (g > 110) & (g - b > 60) & (g - r > 15) if side == 1 else (r > 140) & (r - g > 50)
    n, lab, st, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8), 8)
    out = ""
    for x, k in sorted((st[k][0], k) for k in range(1, n) if st[k][3] >= 11 and st[k][4] >= 18 and st[k][2] <= 22):
        _, y, w, h, _ = st[k]
        d = (lab == k)[y:y + h, x:x + w].astype(np.float32)
        w = min(20, max(2, round(w * 24 / h)))
        v = np.zeros((24, 20), np.float32)
        v[:, (20 - w) // 2:(20 - w) // 2 + w] = cv2.resize(d, (w, 24), interpolation=cv2.INTER_AREA)
        v = v.ravel() - v.mean()
        s = _dig[0] @ (v / (np.linalg.norm(v) + 1e-6))
        if s.max() < 0.7:
            return None
        out += str(_dig[1][s.argmax()])
    return int(out) if 0 < len(out) <= 2 else None


def fit_rect(ims, rect):
    """ゲーム画面の範囲。いつもの位置より小さく映っていて黒い縁がある回は、実際の縁に合わせる"""
    q = np.percentile(np.stack([im.max(2) for im in ims]), 80, axis=0)
    h, w = q.shape
    x0, y0, x1, y1 = (int(round(v * k)) for v, k in zip(rect, (w, h, w, h)))
    c, r = q[y0 + 40:y1 - 40].mean(0), q[:, x0 + 40:x1 - 40].mean(1)
    mc, mr = np.median(c[x0 + 20:x1 - 20]) / 2, np.median(r[y0 + 20:y1 - 20]) / 2
    left = next((i for i in range(x0, x0 + 30) if c[i] > mc), x0)
    right = next((i for i in range(x1 - 1, x1 - 30, -1) if c[i] > mc), x1 - 1) + 1
    top = next((i for i in range(y0, y0 + 30) if r[i] > mr), y0)
    bottom = next((i for i in range(y1 - 1, y1 - 30, -1) if r[i] > mr), y1 - 3) + 3
    if max(abs(left - x0), abs(right - x1), abs(top - y0), abs(bottom - y1)) < 4:
        return rect
    return [(left - 1) / w, top / h, right / w, bottom / h]


def scan(frames, lay, cache, rescan=False):
    cache = Path(cache)
    if cache.exists() and not rescan:
        z = np.load(cache, allow_pickle=True)
        if str(z["layout"]) == lay["name"] and len(z["ko"]) == len(frames):
            return {k: z[k] for k in z.files}
    b, rect = band(frames), lay["game_rect"]
    mid = frames[len(frames) // 4:len(frames) * 3 // 4]
    if mid:
        rect = fit_rect([fix_band(imread(str(f)), b) for f in mid[::max(1, len(mid) // 60)]], rect)
        if rect is not lay["game_rect"]:
            print(f"      ゲーム画面の位置を合わせました: {', '.join(f'{v:.3f}' for v in rect)}")

    def norm(f):
        im = fix_band(imread(str(f)), b)
        return im, game.normalize(im, rect)

    def cand(f):
        g = norm(f)[1]
        return g if game.features(g)["ko"] > 0.6 else None
    with ThreadPoolExecutor(6) as ex:
        gs = [g for g in ex.map(cand, frames[::max(1, len(frames) // 180)]) if g is not None]
        off = stars.gauge_offset(gs[::max(1, len(gs) // 60)])

        def one(f):
            im, g = norm(f)
            ft = game.features(g)
            return ([ft["ko"], ft["sel"], *stars.star_scores(g)], stars.gauge_scores(g, off), (ft["por1"], ft["por2"]),
                    [box_row(im, s) for s in (1, 2)], [bar_small(im, s) for s in (1, 2)])
        rows = list(ex.map(one, frames))
    out = {k: np.array([r[0][i] for r in rows]) for i, k in enumerate(KEYS)}
    out.update(layout=lay["name"], band=b, gauge_off=np.array(off), shape=np.array([r[1] for r in rows]),
               por=np.array([r[2] for r in rows]), box=np.array([r[3] for r in rows]), nb=np.array([r[4] for r in rows]))
    np.savez_compressed(cache, **out)
    return out


def find_games(F):
    """[(開始秒, 決着秒, 勝った側 or None)]。キャラ選択画面から始まった対戦だけを返す"""
    n = len(F["ko"])
    ko, sel = F["ko"] > stars.KO_MIN, F["sel"] > SEL_MIN
    two = {s: ko & (F[f"s{s}1"] > stars.STAR_MIN) & (F[f"s{s}2"] > stars.STAR_MIN) for s in (1, 2)}
    out, start, seen, i = [], None, 0, 0
    while i < n:
        if sel[i]:
            if seen >= 20:
                out.append((start, i, None))
            if start is None or seen:
                start = i
            seen = 0
        elif ko[i] and start is not None:
            w = next((s for s in (1, 2) if two[s][i] and two[s][i:i + 3].sum() >= 2), None)
            if w and seen:
                out.append((start, i, w))
                start, seen = None, 0
            elif not w:
                seen += 1
        i += 1
    if seen >= 20:
        out.append((start, n - 1, None))
    return out


@contextlib.contextmanager
def book_lock(book):
    """読みの記録を書き換えるあいだ、ほかの処理を待たせる"""
    f = Path(book).with_suffix(".lock")
    for _ in range(600):
        try:
            os.close(os.open(f, os.O_CREAT | os.O_EXCL))
            break
        except (FileExistsError, PermissionError):
            time.sleep(0.1)
    else:
        raise TimeoutError(f"{f} が残っています。ほかに動いている処理がなければ消してください")
    try:
        yield
    finally:
        f.unlink()


def book_write(book, **z):
    """書きかけを読まれないよう、別名で書いてから置き換える"""
    tmp = Path(book).with_suffix(".tmp.npz")
    np.savez_compressed(tmp, **z)
    for k in range(50):
        try:
            return os.replace(tmp, book)
        except PermissionError:      # ほかの処理が読んでいる
            time.sleep(0.1)
    raise PermissionError(f"{book} を書き換えられません")


class Reader:
    """720pの画面から名前と残り人数を読む。切り出した画像は cache/<id>/panel に残す"""

    def __init__(self, vid, video, F, lay, cache, ai=True):
        self.video, self.F, self.lay, self.ai = video, F, lay, ai
        self.dir = Path(cache) / "panel"
        self.dir.mkdir(exist_ok=True)
        self.seen, self.groups = {}, []
        # 以前の動画で読んだ文字（見た目 → 読み）。同じ見た目ならAIで読み直さない
        self.book = overlay.LAYOUT_DIR / lay["name"] / "read.npz"
        if self.book.exists():
            with book_lock(self.book), np.load(self.book, allow_pickle=True) as f:
                z = {k: f[k] for k in f.files}
            self.groups = [{"mask": m, "asp": float(a), "text": str(t) or None} for m, a, t in zip(z["mask"], z["asp"], z["text"])]

    def save(self):
        """初めて読んだ文字を次の動画のために残す。別の処理が書き足していても消さないよう、今の記録に付け足す"""
        new = [g for g in self.groups if "cell" in g]
        if not new:
            return
        d = self.book.parent / "read"      # 人が見比べて確かめるための画像（番号は read.npz の並び順）
        d.mkdir(parents=True, exist_ok=True)
        with book_lock(self.book):
            z = {"mask": [], "asp": [], "text": []}
            if self.book.exists():
                with np.load(self.book, allow_pickle=True) as f:
                    z = {k: f[k] for k in f.files}
            n = len(z["text"])
            for k, g in enumerate(new):
                imwrite(str(d / f"{n + k:05d}.png"), g.pop("cell"))
            book_write(self.book, mask=np.array([*z["mask"], *(g["mask"] for g in new)]),
                       asp=np.array([*z["asp"], *(g["asp"] for g in new)]),
                       text=np.array([*map(str, z["text"]), *(g["text"] or "" for g in new)]))

    def load(self, times):
        """必要な秒の画面をまとめて取り出す（左のメンバー表と下の欄だけを残す）"""
        def one(t):
            f = self.dir / f"{t:05d}.webp"
            if not f.exists() and self.video:
                r = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", str(t), "-i", str(self.video), "-frames:v", "1",
                                    "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, check=True)
                im = cv2.imdecode(np.frombuffer(r.stdout, np.uint8), cv2.IMREAD_COLOR)
                if im.shape[1] != 1280:
                    im = cv2.resize(im, (1280, 720), interpolation=cv2.INTER_AREA)
                im = fix_band(im, float(self.F["band"]))
                im[:640, ROSTER_X[1][1] + 8 if ROW_FILL else 352:ROSTER_X[2][0] - 8 if ROW_FILL else 1280] = 0   # ゲーム画面は要らないので消して小さくする
                imwrite(str(f), im)
        with ThreadPoolExecutor(6) as ex:
            list(ex.map(one, sorted(set(times))))

    def panel(self, t, s):
        """t 秒の画面。動画を消した後で控えがなければ、s 側の名前と四角が同じ、一番近い時刻の控えを使う"""
        if (t, s) not in self.seen:
            f = self.dir / f"{t:05d}.webp"
            if not f.exists():
                have = sorted((int(p.stem) for p in self.dir.glob("*.webp")), key=lambda u: abs(u - t))
                u = next((u for u in have if same_view(self.F, t, u, s)), None)
                f = self.dir / f"{u:05d}.webp" if u is not None else self.dir.parent / "f1" / f"{t:05d}.jpg"
                if not f.exists():
                    raise FileNotFoundError(f"{t}秒の画面の控えがありません（動画を取得し直してください）")
            im = imread(str(f))
            if im.shape[1] != 1280:   # 360pの静止画で代えるとき
                im = fix_band(cv2.resize(im, (1280, 720), interpolation=cv2.INTER_CUBIC), float(self.F["band"]))
            self.seen[t, s] = im
        return self.seen[t, s]

    def still(self, t):
        """t 秒の720pの画面。動画も控えもなければ None"""
        if self.video:
            self.load([t])
        f = self.dir / f"{t:05d}.webp"
        return imread(str(f)) if f.exists() else None

    def counts(self, t):
        """t 秒の両側の数字。360pの静止画では2桁の数字がつぶれて「17」が「1」と読めるので、720pの画面だけで読む"""
        im = self.still(t)
        return (None, None) if im is None else (read_count(im, 1), read_count(im, 2))

    def changed(self, t, u):
        """t 秒と u 秒で、両側の数字の見た目が変わったか"""
        pair = [self.still(x) for x in (t, u)]
        if any(im is None for im in pair):      # どちらも同じ種類の画面で比べる
            pair = [fix_band(cv2.resize(imread(str(self.dir.parent / "f1" / f"{x:05d}.jpg")), (1280, 720), interpolation=cv2.INTER_CUBIC),
                             float(self.F["band"])) for x in (t, u)]
        a, b = [cv2.GaussianBlur(im.max(axis=2), (0, 0), 1.5).astype(int) for im in pair]
        return [np.abs(a[y0:y1, x0:x1] - b[y0:y1, x0:x1]).max() > 90 for x0, y0, x1, y1 in (DIGIT_BOX[1], DIGIT_BOX[2])]

    def text(self, cell):
        """文字の画像を読む。同じ見た目は1回だけ読み、辞書とAIの読みが食い違えば覚えておく"""
        if cell.size == 0:
            return None
        big = cv2.resize(cell, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC) if cell.shape[0] < 30 else cell
        m = overlay.name_mask(big)
        if m is None:
            return None
        ys, xs = np.nonzero(big.min(axis=2) > 150)
        asp = (np.percentile(xs, 99.5) - np.percentile(xs, .5) + 1) / (np.percentile(ys, 99) - np.percentile(ys, 1) + 1)
        best = (0, None)
        for g in self.groups:
            if abs(g["asp"] / asp - 1) < 0.06:
                sc = float(cv2.matchTemplate(m, g["mask"], cv2.TM_CCOEFF_NORMED).max())
                if sc >= SAME and sc > best[0]:
                    best = sc, g["text"]
        if best[0]:
            return best[1]
        from . import llm
        raw = llm.read_name(big) if self.ai else None
        self.groups.append({"mask": m, "asp": asp, "text": raw, "cell": big})
        return raw

    def bar(self, t, s):
        x0, y0, x1, y1 = NAME_BOX[s]
        return self.text(self.panel(t, s)[y0:y1, x0:x1])

    def mid(self, t):
        x0, y0, x1, y1 = MID_BOX
        return self.text(self.panel(t, 1)[y0:y1, x0:x1]) or ""

    def boxed(self, t, s, dy=0):
        """メンバー表で四角に囲まれた行（dy を付けると、そこからずらした行）の文字"""
        im = self.panel(t, s)
        a, b = box_row(im, s)
        if a < 0:
            return None
        x0, x1 = ROSTER_X[s]
        c = im[a + dy + 4:b + dy - 4, x0 + 5:x1 - 5]
        return self.text(c)


def same_view(F, i, j, s):
    """i 秒と j 秒で、s 側の選手名欄と四角の位置が同じか"""
    nb, bx = F["nb"], F["box"]
    return abs(int(bx[i, s - 1, 0]) - int(bx[j, s - 1, 0])) <= 3 and \
        np.abs(nb[i, s - 1].astype(float) - nb[j, s - 1].astype(float)).mean() < 3


def stable(F, a, b, s, lost=None):
    """その試合の選手が表示されている秒。試合中に直された表示が正しいので、終わりからさかのぼって3秒続いた最後の表示を採る。
    ただし決着の間際（LATE秒以内）に変わった表示は、次の選手への更新なので、その前の表示を採る。
    lost は、前の試合で負けた側なら前の試合の秒。前の選手の名前のまま始まっていたなら、間際の変更は遅れた訂正とみなす"""
    same = lambda i, j: same_view(F, i, j, s)
    ok = [i for i in range(b, a + 1, -1) if same(i, i - 1) and same(i, i - 2)]
    if not ok:
        return b
    # 名前と四角は数秒ずれて順に変わることがあるので、LATE秒より前の表示と比べる
    first, old = ok[0], next((i for i in ok if i <= b - LATE), None)
    if old is None or same(old, first) or (lost is not None and same(old, lost)):
        return first
    return old


def fix_names(main, known):
    """登録済みの選手にない名前が、同じ側・同じキャラで出た登録済みの名前とよく似ていれば、読み違いとみてそろえる
    （「グッチ」を「クチ」と読むなど）。直した内容を返す"""
    from collections import Counter
    from difflib import SequenceMatcher
    seen, fixed = {}, {}
    # 大文字・小文字、全角・半角、空白だけの違いは、登録済みの表記にそろえる（tani → Tani）
    key = lambda x: "".join(unicodedata.normalize("NFKC", x).casefold().split())
    same = {key(k): k for k in known}
    for m in main:
        for s in (1, 2):
            n = m[f"p{s}"]
            if n not in known and key(n) in same:
                m[f"p{s}"] = fixed[n] = same[key(n)]
    for m in main:
        for s in (1, 2):
            seen.setdefault((s, m[f"c{s}"]), Counter())[m[f"p{s}"]] += 1
    for m in main:
        for s in (1, 2):
            n = m[f"p{s}"]
            if n in known or n == "Unknown":
                continue
            c = [(SequenceMatcher(None, n, k).ratio(), k) for k in seen[s, m[f"c{s}"]] if k in known]
            if c and len(n) >= 4 and max(c)[0] >= 0.8:
                m[f"p{s}"] = fixed[n] = max(c)[1]
    return fixed


def name_at(R, t, s):
    """(選手名 or None, どこから読んだか)"""
    raw = R.bar(t, s)
    nm = clean(raw)
    if raw and nm and nm.upper() != "WC" and not PLACEHOLDER.match(nm) and not PLACEHOLDER.match(raw.strip()):
        return nm, "bar"
    nm = clean(R.boxed(t, s))
    # 名前のない「WildCard」だけの行は、だれか分からない。01〜49は名簿を入れる前の番号（「89」という選手はいる）
    if nm and not NOT_NAME.fullmatch(nm):
        return nm, "box"
    return None, ""


def lives(R, m, s):
    """メンバー表の名前に付いた残りライフの印（●●など）。同じ選手が続けて出ても、印が減っていれば更新忘れではない"""
    x = LIFE.search(R.boxed(m["t"][s], s) or "")
    return x[1] if x else ""


def looks(F, m):
    """その試合のキャラと、スーパーコンボゲージの有無（Sキャラか）"""
    kidx = [i for i in range(m["start"], m["end"] + 1) if F["ko"][i] > stars.KO_MIN]
    m.update(unsure=[], s1=None, s2=None, exhibition=False)
    for s in (1, 2):
        por = np.median(F["por"][kidx[:40], s - 1], axis=0).astype(np.uint8)
        cid, _ = game.identify_char(por)
        gs = float(np.median(F["shape"][kidx, s - 1]))
        m[f"c{s}"], m[f"por{s}"], m[f"gs{s}"] = cid, por, gs
        m[f"v{s}"] = "X" if cid == "akuma" or gs > 0 else "S"
        if cid is None:
            m["unsure"].append(f"{s}Pのキャラ不明")


def count_up(R, games):
    """10先などの、勝つたびに数字が増える対戦を見つける。g["up"] に数字が増えた側、g["set"] にその並びかどうかを入れる。
    （東西戦の残り人数は、負けるたびに減る）"""
    names = lambda g: frozenset((g["bar1"], g["bar2"])) if g.get("bar1") and g.get("bar2") else None
    for k, g in enumerate(games):
        g["up"], g["set"] = None, False
        if names(g) and None in g["n"]:      # 暗転などで読めなければ、試合中のほかの場面で読む
            c = [x for t in range(g["start"] + 5, g["end"], 10) for x in [R.counts(t)] if None not in x]
            g["n"] = max(set(c), key=c.count) if c else g["n"]
        if not names(g) or None in g["n"]:
            continue
        h = games[k + 1] if k + 1 < len(games) else None
        now = {g["bar1"]: g["n"][0], g["bar2"]: g["n"][1]}
        if h and names(h) == names(g) and None not in h["n"]:      # 席を入れ替えることがあるので、名前ごとに比べる
            nexts = [{h["bar1"]: h["n"][0], h["bar2"]: h["n"][1]}]
        else:                                                      # 最後の1試合は、決着のあとの画面の数字と比べる
            nexts = []
            for t in range(g["end"] + 5, min(g["end"] + 90, h["start"] + 20 if h else 10 ** 9, len(R.F["ko"])), 5):
                c = R.counts(t)
                if None not in c:
                    nexts.append({g["bar1"]: c[0], g["bar2"]: c[1]})
        for n in nexts:
            d = [n[g[f"bar{s}"]] - now[g[f"bar{s}"]] for s in (1, 2)]
            if d in ([1, 0], [0, 1]):
                g["up"] = 1 if d == [1, 0] else 2
                break
        if g["up"] is None and not (h and names(h) == names(g) and None not in h["n"]) and g["winner"]:
            # 数字が読めなくても、決着のあとに勝った側の数字の見た目だけが変わっていれば、増えたとみなす
            for t in range(g["end"] + 5, min(g["end"] + 60, h["start"] + 20 if h else 10 ** 9, len(R.F["ko"])), 5):
                ch = R.changed((g["start"] + g["end"]) // 2, t)
                if ch[g["winner"] - 1] and not ch[2 - g["winner"]]:
                    g["up"] = g["winner"]
                    break
    # 数字の更新が遅れて2試合分まとめて増えたとき：同じ数字のまま続いた試合の勝ち数が、増えた数と合えば採る
    score = lambda g: {g["bar1"]: g["n"][0], g["bar2"]: g["n"][1]} if names(g) and None not in g["n"] else None
    i = 0
    while i < len(games):
        j = i
        # 数字を読めなかった試合は、同じ並びの中にあるものとして扱う
        while j + 1 < len(games) and score(games[i]) and (score(games[j + 1]) == score(games[i]) or
                                                          names(games[j + 1]) == names(games[i]) and not score(games[j + 1])):
            j += 1
        run, h = games[i:j + 1], games[j + 1] if j + 1 < len(games) else None
        if len(run) > 1 and h and score(h) and names(h) == names(run[0]) and all(g["winner"] for g in run):
            won = [g[f"bar{g['winner']}"] for g in run]
            if all(score(h)[k] - v == won.count(k) for k, v in score(run[0]).items()):
                for g in run:
                    g["up"] = g["winner"]
        i = j + 1
    i = 0
    while i < len(games):
        j = i
        while j + 1 < len(games) and names(games[i]) and names(games[j + 1]) == names(games[i]):
            j += 1
        if sum(g["up"] is not None for g in games[i:j + 1]) >= 2:
            for g in games[i:j + 1]:
                g["set"] = True
        i = j + 1


def exhibitions(F, games, main=()):
    """本編のほかの試合から、だれの対戦か分かるエキシビションを選ぶ。前の名前が出たままの野試合は選ばない"""
    out = []
    team = {s: {m[f"p{s}"] for m in main} - {"Unknown"} for s in (1, 2)}
    last = {main[-1]["p1"], main[-1]["p2"]} if main else None
    for g in games:
        # 「エキシビション」と出していなくても、本編のあとに同じチームどうしの名前へ入れ替えてあれば、エキシビション
        pair = {g.get("bar1"), g.get("bar2")}
        mates = bool(main and g["start"] > main[-1]["start"] and len(pair) == 2 and None not in pair and pair != last and
                     any(pair <= team[s] for s in (1, 2)) and not re.search("野試合|終了|casual", g["mid"], re.I))
        if main and g["start"] > main[-1]["start"] and None not in pair:
            last = pair
        if not g.get("bar1") or not g.get("bar2"):
            continue
        up = g["up"] if g["set"] else None
        if up:
            w = up
        elif g["winner"] and (re.search(r"エキ[シジビ]|exhibi", g["mid"], re.I) or g["set"] and None in g["n"] or mates):
            w = g["winner"]
        else:
            continue
        looks(F, g)
        g["exhibition"] = True
        if up and g["winner"] and g["winner"] != up:
            g["unsure"].append("勝敗が画面の数字と合わない")
        g["winner"] = w
        out.append(g)
    return out


def fill_unknown(R, main):
    """表示の更新忘れでだれか分からない選手を、次の試合の名前（勝って残った場合）か、メンバー表の順番で補う"""
    for s in (1, 2):
        ys = sorted({m["bx"][s - 1] for m in main if m["bx"][s - 1] >= 0})
        gaps = [b - a for a, b in zip(ys, ys[1:]) if b - a > 8]
        pitch = min(gaps) if gaps else 0
        for k in range(len(main) - 2, -1, -1):
            m, h = main[k], main[k + 1]
            if m[f"p{s}"] != "Unknown" or h[f"p{s}"] == "Unknown":
                continue
            drop = lambda x: x.startswith(f"{s}P") and ("更新されていない" in x or "選手名" in x)
            if m["winner"] == s:
                if h[f"c{s}"] == m[f"c{s}"]:
                    m[f"p{s}"] = h[f"p{s}"]
                    m["unsure"] = [x for x in m["unsure"] if not drop(x)]
            elif k and s in m["stale"] and pitch:
                a, b = main[k - 1]["bx"][s - 1], h["bx"][s - 1]
                if a >= 0 and abs(b - a - 2 * pitch) <= 4:      # 表示が1人飛んでいる
                    nm = clean(R.boxed(h["t"][s], s, -pitch))
                    if nm and not NOT_NAME.fullmatch(nm):
                        m[f"p{s}"] = nm
                        m["unsure"] = [x for x in m["unsure"] if not drop(x)] + [f"{s}Pは表示が更新されていないため、メンバー表の順番から補った"]


def last_game(R, p, g):
    """人数の片方が0の試合が、本編の最後の1試合か（決着と同時に表示が0に変わった）。そうなら人数と勝敗を試合中のものに直す"""
    if g["n"].count(0) != 1 or None in g["n"] or 0 in p["n"]:
        return False
    s = g["n"].index(0)      # 0になった（負けた）側
    a, t = g["start"] + 40, g["t"][s + 1]
    if a >= t or not R.changed(a, t)[s] or g["winner"] == s + 1:
        return False
    n = R.counts(a)
    g["n"] = n if None not in n else tuple(1 if k == s else x for k, x in enumerate(g["n"]))
    g["winner"] = 2 - s
    return 0 not in g["n"]


def extract(F, R):
    """(本編の試合, 本編の前後の試合, 開始人数)"""
    global COUNTS
    games = []
    for a, b, w in find_games(F):
        p = games[-1] if games else None
        t = {s: stable(F, a, b, s, p["t"][s] if p and p["winner"] == 3 - s else None) for s in (1, 2)}
        games.append({"start": a, "end": b, "winner": w, "t": t})
    # 更新忘れ：負けた側の表示が、次の試合の最後まで前の選手のまま。または決着の間際に、もう次の試合の選手へ変わっていた
    for k, g in enumerate(games):
        p, h = games[k - 1] if k else None, games[k + 1] if k + 1 < len(games) else None
        g["stale"] = set()
        for s in (1, 2):
            if p and p["winner"] == 3 - s:
                t, before = g["t"][s], max(g["start"], g["end"] - LATE)
                if same_view(F, t, p["t"][s], s) or (t > before and same_view(F, before, p["t"][s], s) and
                                                     g["winner"] == 3 - s and h and same_view(F, t, h["t"][s], s)):
                    g["stale"].add(s)
    R.load([x for g in games for x in g["t"].values()])
    if COUNTS == "auto":      # 残り人数が半分以上の試合で読めるなら、表示がある回
        COUNTS = sum(all(read_count(R.panel(g["t"][s], s), s) for s in (1, 2)) for g in games) * 2 >= len(games)
    over = False
    for k, g in enumerate(games):
        g["n"] = tuple(read_count(R.panel(g["t"][s], s), s) for s in (1, 2)) if COUNTS else (None, None)
        g["bx"] = tuple(int(F["box"][g["t"][s], s - 1, 0]) for s in (1, 2))
        g["mid"] = R.mid(g["t"][1]) if MID else ""
        # 決着後の野試合は名前が出ないので読まない（エキシビションは名前が出る）
        skip = over and re.search("野試合|終了|casual", g["mid"], re.I)
        for s in (1, 2):
            g[f"p{s}"], g[f"src{s}"] = (None, "") if skip else name_at(R, g["t"][s], s)
            g[f"bar{s}"] = g[f"p{s}"] if g[f"src{s}"] == "bar" else None
            p = games[k - 1] if k else None
            if p and g[f"bar{s}"] and g[f"bar{s}"] == p.get(f"bar{s}"):
                # 下の欄が前の選手のままで、メンバー表の四角だけ次の選手へ進んでいるなら、四角のほうが正しい
                step = g["bx"][s - 1] >= 0 and p["bx"][s - 1] >= 0 and abs(g["bx"][s - 1] - p["bx"][s - 1]) > 3
                if step and p["winner"] == 3 - s:
                    nm = clean(R.boxed(g["t"][s], s))
                    if nm and not NOT_NAME.fullmatch(nm):
                        g[f"p{s}"], g[f"src{s}"] = nm, "box"
                elif not step and p[f"src{s}"] == "box":
                    g[f"p{s}"], g[f"src{s}"] = p[f"p{s}"], "box"
        over = over or (0 in g["n"] and None not in g["n"] and g["n"] != (0, 0))
    R.save()
    if COUNTS:
        count_up(R, games)
    else:
        for g in games:
            g.update(up=None, set=False)
    # 本編 = 残り人数が両側1以上で、両側の選手が分かり、待機中の表示でない試合の並び
    live = [bool((not COUNTS or (g["n"][0] and g["n"][1])) and g["p1"] and g["p2"] and not g["set"] and
                 not re.search(r"もなく東西戦|開始します|エキ[シジビ]|exhibi", g["mid"], re.I)) for g in games]
    # 「野試合」と出ているうちは本編ではない。ただし、負けた側の人数が減っていれば、表示の消し忘れ
    for k, g in enumerate(games):
        if "野試合" in g["mid"]:
            h, w = games[k + 1] if k + 1 < len(games) else None, g["winner"]
            live[k] = bool(live[k] and h and w and None not in h["n"] and
                           g["n"][w - 1] == h["n"][w - 1] and g["n"][2 - w] > h["n"][2 - w])
    # 「まもなく東西戦を開始します」が出ているうちは、名前や人数が出ていても練習試合
    wait = max((i for i, g in enumerate(games) if re.search(r"もなく東西戦|開始します", g["mid"])), default=-1)
    first = next((i for i, v in enumerate(live) if v and i > wait), None)
    if first is None:
        return [], games, (None, None)
    top = [max((g["n"][s] for g, v in zip(games, live) if v)) for s in (0, 1)] if COUNTS else [None, None]
    # 本編の前に名前と人数だけ先に出ていた練習試合：次の試合でも名前と人数が両側とも同じなら数えない
    early = first
    while not RETRY and first + 1 < len(games) and live[first + 1] and \
            all(games[first][k] == games[first + 1][k] for k in ("p1", "p2", "n", "bx")):
        first += 1
    last = first
    for i in range(first, len(games)):
        if re.search(r"エキ[シジビ]|exhibi|終了", games[i]["mid"], re.I):
            break
        if 0 in games[i]["n"]:
            last = i if i > first and last_game(R, games[i - 1], games[i]) else last
            break
        last = i
        # 残り1人の側が負けて、次の試合ではその側の四角が消えているなら、ここで決着（人数と名前の表示は残っていることがある）
        g, h = games[i], games[i + 1] if i + 1 < len(games) else None
        w = g["winner"]
        if h and w and g["n"][2 - w] == 1 and g["bx"][2 - w] >= 0 and h["bx"][2 - w] < 0:
            break
    # 開始直後は表示の更新が遅れて、練習試合と見分けにくい。最後の試合の人数と計算が合うなら、数えなかった試合も本編に入れる
    def gap(f):
        lost = [sum(g["winner"] == 3 - s for g in games[f:last]) for s in (1, 2)]
        return [top[s] - lost[s] - games[last]["n"][s] for s in (0, 1)]
    if COUNTS and None not in games[last]["n"] and early < first and any(gap(first)):
        first = next((f for f in range(first - 1, early - 1, -1) if not any(gap(f))), first)
    while not COUNTS and last > first and not (games[last]["p1"] and games[last]["p2"]):
        last -= 1      # 決着後の、名前の出ていない野試合
    main, rest = games[first:last + 1], games[last + 1:]
    others = games[:first] + rest
    for k, m in enumerate(main):
        looks(F, m)
        nxt = main[k + 1] if k + 1 < len(main) else (rest[0] if rest else None)
        fell = None
        if nxt and None not in m["n"] and None not in nxt["n"]:
            d = [m["n"][s] - nxt["n"][s] for s in (0, 1)]
            fell = 1 if d == [1, 0] else 2 if d == [0, 1] else None
        if m["winner"] is None:
            if fell:
                m["winner"] = 3 - fell
            else:
                m["unsure"].append("決着の場面が映っていない")
        elif fell and fell != 3 - m["winner"]:
            m["unsure"].append("勝敗が残り人数の表示と合わない")
        m["fell"] = fell
        prev = main[k - 1] if k else None
        for s in (1, 2):
            if m[f"p{s}"] is None:
                m[f"p{s}"] = "Unknown"
                m["unsure"].append(f"{s}Pの選手名を読めない")
            elif prev and prev["winner"]:
                same = m[f"p{s}"] == prev[f"p{s}"]
                moved = m["bx"][s - 1] >= 0 and prev["bx"][s - 1] >= 0 and abs(m["bx"][s - 1] - prev["bx"][s - 1]) > 3
                if RETRY and same and m[f"c{s}"] == prev[f"c{s}"] and prev["winner"] != s and \
                        not (k > 1 and main[k - 2]["winner"] == 3 - s and main[k - 2][f"p{s}"] == m[f"p{s}"]):
                    pass      # 2回目の挑戦
                elif s in m["stale"]:
                    # キャラも同じなら、同じ選手の2つ目のライフかもしれないので名前を残す
                    if m[f"c{s}"] != prev[f"c{s}"] or not same:
                        m[f"p{s}"] = "Unknown"
                    m["unsure"].append(f"{s}Pは前の試合で負けたのに表示が更新されていない")
                elif prev["winner"] != s and same and not moved and lives(R, prev, s) == lives(R, m, s):
                    m["unsure"].append(f"{s}Pは前の試合で負けたのに選手名が変わっていない")
                if prev["winner"] == s and not same and prev[f"c{s}"] == m[f"c{s}"] and s not in prev["stale"] and \
                        prev[f"p{s}"] != "Unknown" and same_view(F, min(m["start"] + 20, m["end"]), prev["t"][s], s):
                    m[f"p{s}"], same = prev[f"p{s}"], True      # 勝ち残った選手の試合中に、表示だけ早く次の選手へ変わった
                if prev["winner"] == s and not same and "Unknown" not in (m[f"p{s}"], prev[f"p{s}"]):
                    m["unsure"].append(f"{s}Pは前の試合で勝ったのに選手名が変わっている")
    fill_unknown(R, main)
    return main, others, tuple(top)
