"""③ オーバーレイ（配信画面の装飾）の解析。レイアウト設定ファイル（layouts/*.json）に従って動く。"""
import json
import re
from pathlib import Path

import cv2
import numpy as np

from .util import imread

ROOT = Path(__file__).resolve().parent.parent
LAYOUT_DIR = ROOT / "layouts"


def load_layouts():
    out = []
    for p in sorted(LAYOUT_DIR.glob("*.json")):
        lay = json.loads(p.read_text(encoding="utf-8"))
        # image は一覧でもよい（ロゴが回によって違う場合）。どれか1つに合えばよい
        lay["_markers"] = [(m["rect"], [imread(str(LAYOUT_DIR / i)) for i in
                                        ([m["image"]] if isinstance(m["image"], str) else m["image"])]) for m in lay["markers"]]
        out.append(lay)
    return out


def px(frame, rect):
    h, w = frame.shape[:2]
    x0, y0, x1, y1 = rect
    return frame[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)]


def marker_score(frame, lay):
    """本編の目印（例: 東・西のマーク）との一致度。複数ある場合は最小値"""
    s = []
    for rect, tpls in lay["_markers"]:
        s.append(max(float(cv2.matchTemplate(px(frame, rect), t, cv2.TM_CCOEFF_NORMED).max()) for t in tpls))
    return min(s)


def choose_layout(title, frames, layouts):
    """タイトルのパターンと、抽出した画面での目印の一致度からレイアウトを選ぶ"""
    best, best_score = None, -1
    for lay in layouts:
        score = max(marker_score(f, lay) for f in frames)
        if lay.get("match_title") and re.search(lay["match_title"], title):
            score += 0.2
        if score > best_score:
            best, best_score = lay, score
    return (best if best_score >= best["marker_min"] else None), best_score


def highlight_rows(frame, lay):
    """メンバー表で強調（黄色）されている行。{1: 行番号 or -1, 2: ...}"""
    h, w = frame.shape[:2]
    hl = lay["highlight"]
    out = {}
    for side, key in ((1, "p1"), (2, "p2")):
        r = lay["rosters"][key]
        x0, x1 = int(r["x"][0] * w), int(r["x"][1] * w)
        fr = []
        for i in range(r["rows"]):
            ya = int((r["y0"] + r["pitch"] * i) * h)
            b = frame[ya + 1:ya + int(r.get("row_h", r["pitch"]) * h) - 1, x0:x1].reshape(-1, 3).astype(int)
            fr.append(np.mean((b[:, 2] > hl["min_r"]) & (b[:, 1] > hl["min_g"]) & (b[:, 0] < hl["max_b"])))
        # 長い名前は黄色の地を隠すので（実測 0.3〜0.5）、低めの基準と2番目の行との差で決める
        i = int(np.argmax(fr))
        out[side] = i if fr[i] > hl["min_frac"] and fr[i] >= 2 * sorted(fr)[-2] else -1
    return out


def count_rows(frame, r):
    """メンバー表の文字の縦の並びから枠数を求める。(枠数, 2番目の候補との差, 点数)"""
    h, w = frame.shape[:2]
    y0, y1 = r["y0"] * h, (r["y0"] + r["pitch"] * r["rows"]) * h
    g = frame[int(round(y0)):int(round(y1)), int(r["x"][0] * w):int(r["x"][1] * w)].min(axis=2).astype(np.float32)
    # 文字は横方向に細かく明暗が変わる。枠の線や背景の光は横に長くなだらか
    p = np.minimum(np.abs(np.diff(g, axis=1)), 60).mean(axis=1)
    p = cv2.GaussianBlur(p[:, None], (1, 3), 0)[:, 0]
    N = 2400
    q = np.interp(np.linspace(0, len(p) - 1, N), np.arange(len(p)), p)
    q = q / (np.percentile(q, 95) + 1e-6)
    out = []
    for n in range(6, 25):
        f = np.stack([np.interp(np.linspace(i * N / n, (i + 1) * N / n - 1, 40), np.arange(N), q) for i in range(n)])
        # 枠の中央に文字があり、枠の境目に文字がないほど高い点
        d = f[:, 15:25].mean(1) - np.concatenate([f[:, :5], f[:, -5:]], 1).mean(1)
        out.append((float(np.mean(np.clip(d, -1, .6))) + .3 * float(np.percentile(d, 15)), n))
    out.sort(reverse=True)
    return out[0][1], out[0][0] - out[1][0], out[0][0]


def fit_rosters(frames, lay, vid=None):
    """メンバー表の枠数は回によって違う（表全体の高さは同じ）ので、画面から求めて lay を書き換える。
    layouts/*.json の "videos" にその動画の設定があれば、それを使う。各側の枠数を返す"""
    from collections import Counter
    special = lay.get("videos", {}).get(vid, {})
    for key, r in lay["rosters"].items():
        if key in special:
            r.update(special[key])
            continue
        votes = Counter(n for n, gap, sc in (count_rows(f, r) for f in frames) if sc > 0.15 and gap > 0.05)
        if votes:
            n = votes.most_common(1)[0][0]
            r["pitch"], r["rows"] = r["pitch"] * r["rows"] / n, n
    return [lay["rosters"][k]["rows"] for k in ("p1", "p2")]


def name_crop(frame, lay, side):
    """選手名欄の縮小グレー画像（表示の切り替わり検出用）"""
    c = px(frame, lay["names"]["p1" if side == 1 else "p2"])
    return cv2.resize(cv2.cvtColor(c, cv2.COLOR_BGR2GRAY), (80, 12), interpolation=cv2.INTER_AREA)


# ---- 選手名の辞書（名前の見た目の画像 → 名前）----
# 配信のフォントは毎回同じなので、一度登録した名前は画像の照合で確実に判定できる。
# 辞書は layouts/<レイアウト名>/names/<選手名>/<番号>.png
NAME_H, NAME_W = 24, 120
NAME_MIN = 0.80   # これ未満の一致度なら辞書にない名前とみなす


def name_mask(c, threshold=150):
    """名前の画像から白い文字だけを取り出し、文字の範囲で切り詰めて大きさをそろえる。
    行の縁の線や細かな点は、文字より背が低い・小さい塊として取り除く"""
    m = (c.min(axis=2) > threshold).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(m, 8)
    h = m.shape[0]
    def noise(k):
        x, y, cw, ch, area = st[k]
        edge = y == 0 or y + ch >= h                       # 行の上下の縁に接する線
        return area < 3 or cw >= m.shape[1] * 0.6 or (edge and ch < h * 0.3)
    keep = [k for k in range(1, n) if not noise(k)]
    if not keep:
        return None
    m = np.isin(lab, keep).astype(np.uint8)
    ys, xs = np.nonzero(m)
    if len(xs) < 15:
        return None
    m = m[ys.min():ys.max() + 1, xs.min():xs.max() + 1] * 255
    return cv2.resize(m, (NAME_W, NAME_H), interpolation=cv2.INTER_AREA)


def name_dict(lay):
    if "_names" not in lay:
        lay["_names"] = []
        for d in sorted((LAYOUT_DIR / lay["name"] / "names").glob("*")):
            for f in d.glob("*.png"):
                lay["_names"].append((d.name, imread(f, cv2.IMREAD_GRAYSCALE)))
    return lay["_names"]


def match_name(mask, lay):
    """(名前, 一致度)。辞書が空なら (None, 0)"""
    best, sc = None, 0.0
    for name, t in name_dict(lay):
        s = float(cv2.matchTemplate(mask, t, cv2.TM_CCOEFF_NORMED).max())
        if s > sc:
            best, sc = name, s
    return best, sc


def roster_cells(frame, lay, side):
    """メンバー表の各行の画像"""
    h, w = frame.shape[:2]
    r = lay["rosters"]["p1" if side == 1 else "p2"]
    y0, p = r["y0"] * h, r["pitch"] * h
    x0, x1 = int(r["x"][0] * w), int(r["x"][1] * w)
    rh = r.get("row_h", r["pitch"]) * h
    return [frame[int(y0 + p * i) + 2:int(y0 + p * i + rh) - 2, x0:x1] for i in range(r["rows"])]


def roster_names(frames_full, lay, new_dir=None):
    """メンバー表の各行の名前を、名前画像の辞書との照合で決める（複数の画面で多数決）。
    辞書にない名前の行は "?行番号" とし、その画像を new_dir に書き出す。
    unknown = [(側, 行, 名前の白黒画像, 元のカラー画像), ...]"""
    from collections import Counter
    names, unknown = {}, []
    for side in (1, 2):
        col = []
        for i in range(lay["rosters"]["p1" if side == 1 else "p2"]["rows"]):
            votes, best_mask, best_sc, best_cell = Counter(), None, -1, None
            for f in frames_full:
                cell = roster_cells(f, lay, side)[i]
                m = name_mask(cell)
                if m is None:
                    continue
                n, sc = match_name(m, lay)
                if sc >= NAME_MIN:
                    votes[n] += 1
                elif sc > best_sc or best_mask is None:
                    best_mask, best_sc, best_cell = m, sc, cell
            if votes:
                col.append(votes.most_common(1)[0][0])
            elif best_mask is not None:
                col.append(f"?{side}-{i + 1}")
                unknown.append((side, i, best_mask, best_cell))
            else:
                col.append("")
        names[side] = _fill_groups(col)
    if new_dir and unknown:
        from .util import imwrite
        Path(new_dir).mkdir(parents=True, exist_ok=True)
        for side, i, m, _ in unknown:
            imwrite(Path(new_dir) / f"{side}P_{i + 1:02d}.png", m)
    return names, unknown


def read_unknown_names(unknown, roster, lay):
    """辞書にない名前をAI（llm.py）で読み、辞書に登録して roster を書き換える。読んだ名前の集合を返す。
    同じ選手の枠は続けて並ぶので、隣り合う行で見た目が同じものはまとめて多数決する"""
    from collections import Counter
    from . import llm
    groups = []
    for u in unknown:
        side, i, m, _ = u
        g = groups[-1] if groups else None
        if g and g[0][0] == side and g[-1][1] == i - 1 and \
                float(cv2.matchTemplate(m, g[0][2], cv2.TM_CCOEFF_NORMED).max()) >= NAME_MIN:
            g.append(u)
        else:
            groups.append([u])
    read = set()
    for g in groups:
        votes = Counter(n for n in (llm.read_name(cell) for *_, cell in g) if n)
        if not votes:
            continue
        name = known_name(votes.most_common(1)[0][0], lay)
        for side, i, m, _ in g:
            add_name(lay, name, m, ai=True)
            roster[side][i] = name
        read.add(name)
    return read


def known_name(name, lay):
    """大文字・小文字、全角・半角、空白だけが違う名前が辞書にあれば、その表記にそろえる（tani → Tani）"""
    import unicodedata
    key = lambda s: "".join(unicodedata.normalize("NFKC", s).casefold().split())
    name = name.rstrip(" .") or name   # 辞書のフォルダ名にそろえる（add_name と同じ）
    return next((n for n, _ in name_dict(lay) if key(n) == key(name)), name)


def reread_later(unknown, roster, lay, frames):
    """序盤の画面で名前にならなかった枠を、後の試合の画面で読み直す。AIが読んだ名前の集合を返す。
    選手が未発表の枠は「???」と表示され、配信の途中で名前に書き換わることがあるため"""
    read = set()
    for f in frames:
        rest = []
        for side, i, *_ in unknown:
            if not roster[side][i].startswith("?"):
                continue
            cell = roster_cells(f, lay, side)[i]
            m = name_mask(cell)
            if m is None:
                continue
            n, sc = match_name(m, lay)
            if sc >= NAME_MIN:
                roster[side][i] = n
            else:
                rest.append((side, i, m, cell))
        if rest:
            read |= read_unknown_names(rest, roster, lay)
    return read


def bar_name(frame, lay, side, ai=False):
    """選手名欄から読んだ選手名。辞書にあれば照合で決め、ai=True なら無いものをAIで読んで辞書に加える。
    (名前 or None, AIが読んだか)"""
    cell = px(frame, lay["name_text"][f"p{side}"])
    m = name_mask(cell)
    if m is None:
        return None, False
    n, sc = match_name(m, lay)
    if sc >= NAME_MIN:
        return n, False
    if ai:
        from . import llm
        n = llm.read_name(cell) if llm.available() else None
        if n and not re.search(lay.get("not_name", r"^$"), n):   # 選手が決まるまでチーム名が出ている
            n = known_name(n, lay)
            add_name(lay, n, m, ai=True)
            return n, True
    return None, False


def add_name(lay, name, mask, ai=False):
    """名前画像を辞書に登録する。ai=True はAIが読んだ名前で、人が確かめるまで印（AIファイル）を残す"""
    from .util import imwrite
    name = name.rstrip(" .")   # Windowsのフォルダ名は末尾の「.」と空白が落ちるので、読んだ名前の側でも除く
    d = LAYOUT_DIR / lay["name"] / "names" / name
    new = not d.exists()
    d.mkdir(parents=True, exist_ok=True)
    imwrite(d / f"{len(list(d.glob('*.png'))) + 1:02d}.png", mask)
    if ai and new:
        (d / "AI").write_text("AIが読んだ名前。人が確かめたら fix.py ok などで消える", encoding="utf-8")
    lay.pop("_names", None)


def ai_names():
    """AIが読んで、まだ人が確かめていない選手名"""
    return {p.parent.name for p in LAYOUT_DIR.glob("*/names/*/AI")}


def confirm_names(names):
    """人が確かめた選手名から、AIが読んだ印を消す"""
    for n in names:
        for p in LAYOUT_DIR.glob(f"*/names/{n}/AI"):
            p.unlink()


def _fill_groups(col):
    """読めなかった行は、上下の行と同じ名前で埋める（同じ選手の枠は連続して並ぶ）"""
    out = list(col)
    for i, v in enumerate(out):
        if not v:
            up = next((out[j] for j in range(i - 1, -1, -1) if out[j]), "")
            dn = next((col[j] for j in range(i + 1, len(col)) if col[j]), "")
            out[i] = up if up and (up == dn or not dn) else dn or up
    return out
