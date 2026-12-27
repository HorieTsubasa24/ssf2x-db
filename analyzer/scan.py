"""画面解析：動画を1秒1枚の画像にし、各秒の判定材料を取り出してキャッシュに保存する。"""
import math
import subprocess
from concurrent.futures import ThreadPoolExecutor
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
    pack = packed(out_dir)
    if pack.exists():   # 圧縮して残した静止画から戻す
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(pack), "-fps_mode", "passthrough", "-q:v", "2",
                        "-start_number", "0", str(out_dir / "%05d.jpg")], check=True)
        done.touch()
        return sorted(out_dir.glob("*.jpg"))
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
                               capture_output=True, text=True, check=True).stdout)
    n = 4   # 4つの区間に分けて同時に変換する（1本で通すより速く、書き出す静止画は同じ）
    step = max(1, math.ceil(dur / n))

    def part(k):
        a = k * step   # 1秒前から読み、最初の1枚を捨てると、通しで変換したときと同じ場面になる
        vf = "fps=1," + ("select=gte(n\\,1)," if a else "") + "scale=640:360"
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-threads", "4", "-ss", str(max(0, a - 1)), "-i", str(video), "-vf", vf,
                        "-fps_mode", "passthrough", *(["-frames:v", str(step)] if k < n - 1 else []), "-q:v", "4",
                        "-start_number", str(a), str(out_dir / "%05d.jpg")], check=True)
    with ThreadPoolExecutor(n) as ex:
        list(ex.map(part, [k for k in range(n) if k * step < dur]))
    got = [int(p.stem) for p in sorted(out_dir.glob("*.jpg"))]
    if got != list(range(len(got))) or len(got) < dur - 5:
        raise RuntimeError(f"静止画への変換に抜けがあります: {len(got)} 枚 / {dur:.0f} 秒")
    done.touch()
    return sorted(out_dir.glob("*.jpg"))


def packed(out_dir):
    """圧縮した静止画の置き場所（f1/ に対して f1.mp4）"""
    return Path(out_dir).with_suffix(".mp4")


def pack_frames(out_dir):
    """登録が終わった動画の静止画を、H.265の動画1本にまとめて約1/10にする。枚数が合うのを確かめてから元の静止画を消す"""
    out_dir = Path(out_dir)
    files, out = sorted(out_dir.glob("*.jpg")), packed(out_dir)
    if not files or not (out_dir / ".done").exists():
        return
    src = ["ffmpeg", "-loglevel", "error", "-y", "-framerate", "1", "-start_number", "0", "-i", str(out_dir / "%05d.jpg")]
    enc = ["-c:v", "hevc_nvenc", "-preset", "p5", "-rc", "constqp", "-qp", "30"]
    tmp = out.with_suffix(".tmp.mp4")
    if subprocess.run([*src, *enc, "-pix_fmt", "yuv420p", str(tmp)], capture_output=True).returncode:   # GPUが使えないとき
        subprocess.run([*src, "-c:v", "libx265", "-crf", "27", "-pix_fmt", "yuv420p", "-x265-params", "log-level=error", str(tmp)], check=True)
    n = subprocess.run(["ffprobe", "-v", "error", "-count_packets", "-select_streams", "v", "-show_entries", "stream=nb_read_packets",
                        "-of", "csv=p=0", str(tmp)], capture_output=True, text=True, check=True).stdout.strip().strip(",")
    if int(n) != len(files):
        tmp.unlink()
        raise RuntimeError(f"圧縮した枚数が合いません: {n} / {len(files)}")
    tmp.replace(out)
    for f in files:
        f.unlink()
    (out_dir / ".done").unlink()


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
