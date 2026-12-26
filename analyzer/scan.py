"""画面解析：動画を1秒1枚の画像にし、各秒の判定材料を取り出してキャッシュに保存する。"""
import subprocess
from pathlib import Path

import cv2
import numpy as np

from .util import imread

from . import game, overlay


def extract_frames(video, out_dir):
    """1秒に1枚、640x360 のJPEGに書き出す（既にあれば何もしない）"""
    out_dir = Path(out_dir)
    done = out_dir / ".done"
    if done.exists():
        return sorted(out_dir.glob("*.jpg"))
    out_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-hwaccel", "auto", "-i", str(video),
                    "-vf", "fps=1,scale=640:360", "-q:v", "4", "-start_number", "0",
                    str(out_dir / "%05d.jpg")], check=True)
    done.touch()
    return sorted(out_dir.glob("*.jpg"))


def full_frame(video, t):
    """元の解像度の画面を1枚取り出す（メンバー表の名前の照合用）"""
    r = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", str(t), "-i", str(video), "-frames:v", "1",
                        "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, check=True)
    im = cv2.imdecode(np.frombuffer(r.stdout, np.uint8), cv2.IMREAD_COLOR)
    # 名前の見本は720pで作ってあるので、手元の1080pの動画なども720pにそろえる
    return cv2.resize(im, (1280, 720), interpolation=cv2.INTER_AREA) if im.shape[0] > 720 else im


def scan(frames, lay, cache, rescan=False, margin=60):
    """各秒の判定材料を返す。目印が出ている時間帯（前後 margin 秒を含む）だけ詳しく調べる"""
    cache = Path(cache)
    # 解析のしかた・枠数・ゲーム画面の位置が同じときだけ、前の結果を使い回す
    rows_key = [2, *(lay["rosters"][k]["rows"] for k in ("p1", "p2")), *(round(float(v), 4) for v in lay["game_rect"])]
    if cache.exists() and not rescan:
        z = np.load(cache, allow_pickle=True)
        if str(z["layout"]) == lay["name"] and "rows" in z.files and list(z["rows"]) == rows_key:
            return {k: z[k] for k in z.files}
    n = len(frames)
    marker = np.zeros(n)
    for i, f in enumerate(frames):
        marker[i] = overlay.marker_score(imread(str(f)), lay)
    on = marker >= lay["marker_min"]
    want = np.zeros(n, bool)
    for i in np.flatnonzero(on):
        want[max(0, i - margin):i + margin + 1] = True

    keys = ("ko", "sel", "con1", "con2", "gauge1", "gauge2")
    F = {k: np.zeros(n) for k in keys}
    hl = np.full((n, 2), -1, int)
    por = np.zeros((n, 2, 40, 32, 3), np.uint8)
    nb = np.zeros((n, 2, 12, 80), np.uint8)
    for i in np.flatnonzero(want):
        im = imread(str(frames[i]))
        g = game.normalize(im, lay["game_rect"])
        ft = game.features(g)
        for k in keys:
            F[k][i] = ft[k]
        por[i, 0], por[i, 1] = ft["por1"], ft["por2"]
        rows = overlay.highlight_rows(im, lay)
        hl[i] = rows[1], rows[2]
        nb[i, 0], nb[i, 1] = overlay.name_crop(im, lay, 1), overlay.name_crop(im, lay, 2)
    out = dict(layout=lay["name"], rows=rows_key, marker=marker, scanned=want, hl=hl, nb=nb, por=por, **F)
    np.savez_compressed(cache, **out)
    return out
