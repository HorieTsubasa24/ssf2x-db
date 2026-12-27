"""YouTube配信から対戦を自動抽出してDBに登録する

使い方:
    python ingest.py https://www.youtube.com/watch?v=XXXXXXXXXXX
    python ingest.py "C:/.../動画.mp4"     # 手元の動画ファイル（ファイルは消さない）
    python ingest.py 動画.mp4 --url URL    # YouTubeの動画と結び付ける（時刻のリンクが付く）
    python ingest.py URL --dry-run      # DBに書かず結果だけ表示
    python ingest.py URL --rescan       # 画面解析をやり直す

流れ:
    1. 動画情報の取得（タイトル・開催日）
    2. 動画のダウンロード（videos/ に保存、既にあれば再利用）
    3. 1秒1枚の画像化と画面解析（cache/ に保存、再実行時は再利用）
    4. 本編（東西戦など）の範囲を自動判定
    5. 範囲内の試合を抽出（選手・キャラ・版・勝敗・スコア）
    6. DBに登録 → docs/data/db.json を書き出し
"""
import argparse
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from analyzer import extract, overlay, scan
from db import ROOT, connect, add_event, add_video, add_match, mark_similar, recompute_scores

VIDEO_DIR = ROOT / "videos"
CACHE_DIR = ROOT / "cache"
LOCAL = {}   # 手元の動画ファイルを渡されたとき：動画ID → ファイル



def yt_dlp(*args):
    """yt-dlp のコマンド。環境変数 YTDLP_COOKIES に cookies.txt の場所を入れると、ログインした状態で取得する"""
    ck = os.environ.get("YTDLP_COOKIES") if "twitch.tv" not in args[-1] else None   # YouTubeのCookieはYouTubeにだけ使う
    login = ["--cookies", ck, "--js-runtimes", "node", "--remote-components", "ejs:github"] if ck else []
    return [sys.executable, "-m", "yt_dlp", "--no-warnings", "--no-playlist", *login, *args]


def video_url(vid):
    """動画のURL。Twitchの動画のIDは「v＋数字」"""
    return f"https://www.twitch.tv/videos/{vid[1:]}" if re.fullmatch(r"v\d{8,}", vid) else f"https://www.youtube.com/watch?v={vid}"


def youtube_id(url):
    m = re.search(r"twitch\.tv/(?:videos|\w+/v(?:ideo)?)/(\d+)", url)
    if m:
        return "v" + m[1]
    m = re.search(r"(?:v=|youtu\.be/|/live/|/shorts/)([\w-]{11})", url) or re.fullmatch(r"([\w-]{11})", url)
    if not m:
        sys.exit(f"YouTubeの動画IDが読み取れません: {url}")
    return m.group(1)


def local_video(path, url=None):
    """手元の動画ファイルの動画IDを決め、動画情報を cache/ に書く。YouTubeには接続しない。
    ID: --url の指定 > ファイル名の [ID] > 同じフォルダの youtube_videos*.csv で題名が同じ動画 > ファイルから作る「file-…」"""
    path = Path(path).resolve()
    key = lambda s: re.sub(r"[\W_]", "", s).lower()   # ファイル名に使えない記号の違いは無視する
    title, vid = path.stem, None
    m = re.search(r"\s*\[([\w-]{11})\]$", title)
    if m:
        title, vid = title[:m.start()], m[1]
    hits = {}
    for f in sorted(path.parent.glob("youtube_videos*.csv")):
        with open(f, encoding="utf-8-sig", newline="") as fp:
            for r in csv.DictReader(fp):
                if r.get("URL") and key(r.get("Title") or "") == key(title):
                    hits[youtube_id(r["URL"])] = r["Title"]
    if url:
        vid = youtube_id(url)
    elif not vid and len(hits) > 1:
        sys.exit(f"同じ題名の動画が一覧に {len(hits)} 本あります。--url で指定してください: {'、'.join(hits)}")
    elif not vid and hits:
        vid = next(iter(hits))
    if vid in hits:
        title = hits[vid]
    else:   # 「2026_09_01」「 _East」のように置き換わった記号を戻す
        title = re.sub(r"(20\d\d)_(\d{1,2})_(\d{1,2})", r"\1/\2/\3", title)
        title = re.sub(r"(?<=\s)(\d+)_(\d+)$", r"\1/\2", title).replace(" _", " :")
    if not vid:
        with open(path, "rb") as fp:
            vid = "file-" + hashlib.sha1(str(path.stat().st_size).encode() + fp.read(1 << 20)).hexdigest()[:10]
    LOCAL[vid] = path
    meta = CACHE_DIR / vid / "meta.json"
    if not meta.exists():
        dur = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                             capture_output=True, text=True, check=True).stdout
        meta.parent.mkdir(parents=True, exist_ok=True)
        meta.write_text(json.dumps({"title": title, "duration": int(float(dur)),
                                    "upload_date": datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y%m%d")},
                                   ensure_ascii=False), encoding="utf-8")
    print(f"動画ファイル: {path.name} → " + ("YouTubeのIDが分からないので、時刻のリンクは付きません" if vid.startswith("file-") else f"YouTube {vid}"))
    return vid


def fetch_meta(vid):
    path = CACHE_DIR / vid / "meta.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        out = subprocess.run(yt_dlp("-j", video_url(vid)),
                             capture_output=True, text=True, encoding="utf-8", check=True).stdout
        path.write_text(out, encoding="utf-8")
    d = json.loads(path.read_text(encoding="utf-8"))
    # 開催日: タイトル中の日付 > 配信開始時刻 > 投稿日
    m = re.search(r"(20\d\d)[/.\-年](\d{1,2})[/.\-月](\d{1,2})", d["title"])
    if not m:   # 「20260924」のような区切りのない日付。「202200929」のように0が1つ多い題名もある
        m = re.search(r"(?<!\d)(20\d\d)0?(0[1-9]|1[0-2])([0-3]\d)(?!\d)", d["title"])
    if m:
        held = f"{m[1]}-{int(m[2]):02d}-{int(m[3]):02d}"
    elif d.get("extractor_key") == "TwitchVod" and d.get("timestamp"):
        held = datetime.fromtimestamp(d["timestamp"]).strftime("%Y-%m-%d")
    elif d.get("release_timestamp"):
        held = datetime.fromtimestamp(d["release_timestamp"]).strftime("%Y-%m-%d")
    else:
        held = datetime.strptime(d["upload_date"], "%Y%m%d").strftime("%Y-%m-%d")
    return {"id": vid, "title": d["title"], "held_on": held, "duration": d["duration"]}


def download(vid):
    if vid in LOCAL:
        return LOCAL[vid]
    found = [p for p in VIDEO_DIR.glob(f"{vid}.*") if p.suffix in (".mp4", ".webm", ".mkv")]
    if found:
        return found[0]
    VIDEO_DIR.mkdir(exist_ok=True)
    # 解析には720p・音声なしで十分
    subprocess.run(yt_dlp("-f", "136/bv*[height<=720][ext=mp4]/bv*[height<=720]/b[height<=720]",
                    "-o", str(VIDEO_DIR / "%(id)s.%(ext)s"), video_url(vid)), check=True)
    return download(vid)


def full_frame(vid, t, near=False):
    """元の解像度の画面を1枚取り出す。cache/ に残すので、動画を消した後のやり直しでも使える。
    near=True なら、動画を消した後は近い時刻の画面で代えてよい（配信中ほぼ変わらないメンバー表用）"""
    from analyzer.util import imread, imwrite
    f = CACHE_DIR / vid / "full" / f"{int(t):05d}.png"
    if not f.exists():
        saved = sorted(f.parent.glob("*.png"), key=lambda p: abs(int(p.stem) - t))
        if near and saved and not list(VIDEO_DIR.glob(f"{vid}.*")):
            return imread(str(saved[0]))
        im = scan.full_frame(download(vid), t)
        f.parent.mkdir(exist_ok=True)
        imwrite(str(f), im)
    return imread(str(f))


def extract_stars(vid, frames, lay, rescan):
    """レイアウト設定が "extractor": "stars" の大会（バーサス東西戦など）の試合の抽出"""
    from analyzer import llm, stars
    from analyzer.util import imwrite
    F = stars.scan(frames, lay, CACHE_DIR / vid / "scan.npz", rescan=rescan)
    print(f"[3/6] 画面解析: {len(frames)} 秒分（レイアウト: {lay['name']}）")
    matches = stars.extract(F, lay)
    if not matches:
        sys.exit("試合が見つかりませんでした")
    print(f"[4/6] 試合の範囲: {fmt(matches[0]['start'])} 〜 {fmt(matches[-1]['end'])}")
    ai_names, unknown = stars.read_names(matches, lay, lambda t: full_frame(vid, t))
    if ai_names:
        print(f"      AI（{llm.MODEL}）が読んだ名前: {'、'.join(sorted(ai_names))}（辞書に登録済み）")
    if unknown:
        new_dir = CACHE_DIR / vid / "new_names"
        new_dir.mkdir(exist_ok=True)
        for k, s, mask in unknown:
            imwrite(str(new_dir / f"{s}P_{k:02d}.png"), mask)
        print(f"      ※読めない名前が {len(unknown)} 件あります。python names.py {vid} {lay['name']} で登録してから再実行してください")
    return matches


def extract_newton(vid, frames, lay, rescan):
    """レイアウト設定が "extractor": "newton" の大会（ゲームニュートン 木曜東西戦）の試合の抽出"""
    from analyzer import newton
    d = CACHE_DIR / vid
    newton.configure(lay)
    F = newton.scan(frames, lay, d / "scan.npz", rescan=rescan)
    print(f"[3/6] 画面解析: {len(frames)} 秒分（レイアウト: {lay['name']}）")
    R = newton.Reader(vid, next(iter(VIDEO_DIR.glob(f"{vid}.mp4")), None), F, lay, d)
    main_games, rest, top = newton.extract(F, R)
    ex = newton.exhibitions(F, rest, main_games)
    if not main_games and not ex:
        sys.exit("本編の試合が見つかりませんでした")
    con = connect()
    known = {r[0] for r in con.execute("SELECT name FROM players UNION SELECT alias FROM player_aliases")}
    for a, b in newton.fix_names(main_games + ex, known).items():
        print(f"      読み違いとみて直した名前: {a} → {b}")
    if main_games:
        print(f"[4/6] 本編の範囲: {fmt(main_games[0]['start'])} 〜 {fmt(main_games[-1]['end'])}")
    print(f"      エキシビション {len(ex)} 件（ほかの {len(rest) - len(ex)} 件は、だれの対戦か分からない野試合なので登録しない）")
    # 点検用：試合ごとの残り人数の表示と、登録済みの選手にない名前の画像
    log = [{k: m[k] for k in ("start", "end", "winner", "n", "t", "p1", "p2", "src1", "src2", "mid")} for m in main_games + rest]
    (d / "newton.json").write_text(json.dumps({"main": len(main_games), "top": top, "ex": [m["start"] for m in ex], "games": log}, ensure_ascii=False, default=int), encoding="utf-8")
    return sorted(main_games + ex, key=lambda m: m["start"]), list(top)


def fmt(t):
    return f"{int(t) // 3600}:{int(t) // 60 % 60:02d}:{int(t) % 60:02d}"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url", help="YouTubeのURL、または動画ファイル")
    ap.add_argument("--url", dest="link", help="動画ファイルを渡すとき、同じ動画のYouTubeのURL")
    ap.add_argument("--dry-run", action="store_true", help="DBに書き込まない")
    ap.add_argument("--rescan", action="store_true", help="画面解析をやり直す")
    a = ap.parse_args()

    import numpy as np
    from analyzer.util import imread, imwrite
    vid = local_video(a.url, a.link) if Path(a.url).is_file() else youtube_id(a.url)
    meta = fetch_meta(vid)
    print(f"[1/6] {meta['title']}（{meta['held_on']}、{fmt(meta['duration'])}）")
    # 静止画への変換が済んでいれば、動画が消してあってもダウンロードし直さない
    done = (CACHE_DIR / vid / "f1" / ".done").exists() or scan.packed(CACHE_DIR / vid / "f1").exists()
    path = None if done else download(vid)
    print(f"[2/6] 動画: {path.name if path else '変換済みの静止画を使います'}")

    frames = scan.extract_frames(path, CACHE_DIR / vid / "f1")
    sample = [imread(str(frames[i])) for i in range(0, len(frames), max(1, len(frames) // 80))]
    lay, score = overlay.choose_layout(meta["title"], sample, overlay.load_layouts())
    if lay is None:
        out = CACHE_DIR / vid / "unknown_layout"
        out.mkdir(exist_ok=True)
        for i in range(0, len(frames), max(1, len(frames) // 12)):
            imwrite(str(out / f"{i:05d}.jpg"), imread(str(frames[i])))
        sys.exit(f"合うレイアウトがありません。代表画面を {out} に書き出しました。layouts/ に設定を追加してください")
    # ゲーム画面の位置：レイアウトで "auto"（または未指定）なら配信ごとに自動で検出する
    if lay.get("game_rect", "auto") == "auto":
        from analyzer import game
        rect_file = CACHE_DIR / vid / "game_rect.json"
        if rect_file.exists() and not a.rescan:
            lay["game_rect"] = json.loads(rect_file.read_text())
        else:
            # 本編の目印が映っている画面だけで探す（本編以外は画面の構成が違うことがある）
            step = max(1, len(frames) // 1500)
            cand = [im for im in (imread(str(f)) for f in frames[::step])
                    if overlay.marker_score(im, lay) >= lay["marker_min"]]
            rect = game.detect_rect(cand[::max(1, len(cand) // 300)])
            if rect is None:
                sys.exit("ゲーム画面が見つかりませんでした")
            lay["game_rect"] = list(rect)
            rect_file.write_text(json.dumps(lay["game_rect"]))
        print(f"      ゲーム画面の位置: {', '.join(f'{v:.3f}' for v in lay['game_rect'])}（自動検出）")
        # 検出は少しずれることがあるので、いつもの位置でも「KO」がよく合うなら、そちらを使う
        if "game_rect_known" in lay:
            on = [im for im in (imread(str(f)) for f in frames[::60]) if overlay.marker_score(im, lay) >= lay["marker_min"]]
            fit = lambda rc: np.percentile([game.features(game.normalize(im, rc))["ko"] for im in on], 75) if on else 0
            if fit(lay["game_rect_known"]) >= fit(lay["game_rect"]) - 0.03:
                lay["game_rect"] = lay["game_rect_known"]
            print(f"      使う位置: {'いつもの位置' if lay['game_rect'] is lay['game_rect_known'] else '検出した位置'}")
    if lay.get("extractor") == "newton":
        matches, lives = extract_newton(vid, frames, lay, a.rescan)
        register(a, vid, meta, lay, matches, lives)
        return
    if lay.get("extractor") == "stars":
        register(a, vid, meta, lay, extract_stars(vid, frames, lay, a.rescan), [None, None])
        return
    on = [im for im in (imread(str(f)) for f in frames[::60]) if overlay.marker_score(im, lay) >= lay["marker_min"]]
    n1, n2 = overlay.fit_rosters(on, lay, vid)
    print(f"      メンバー表の枠数: 1P側 {n1}、2P側 {n2}")
    F = scan.scan(frames, lay, CACHE_DIR / vid / "scan.npz", rescan=a.rescan)
    print(f"[3/6] 画面解析: {len(frames)} 秒分（レイアウト: {lay['name']}）")

    segs = extract.segments(F, lay)
    if not segs:
        sys.exit("本編の画面が見つかりませんでした")
    for s, e in segs:
        print(f"[4/6] 本編の範囲: {fmt(s)} 〜 {fmt(e)}")

    # メンバー表の名前（高解像度の画面を数枚読んで多数決）
    games = extract.find_games(F, segs)
    # 枠が消えていく前の、本編序盤の画面で読む
    live = [g for g in games if F["hl"][g[0] + 8, 0] >= 0 and F["hl"][g[0] + 8, 1] >= 0]
    times = [g[0] + 8 for g in live[:3]] or [segs[0][0] + 60]
    new_dir = CACHE_DIR / vid / "new_names"
    roster, unknown = overlay.roster_names([full_frame(vid, t, near=True) for t in times], lay, new_dir)

    ai_names = set()
    if unknown:
        from analyzer import llm
        if llm.available():
            print(f"      辞書にない名前が {len(unknown)} 行あります。AI（{llm.MODEL}）で読み取ります…")
            ai_names = overlay.read_unknown_names(unknown, roster, lay)
            if any(roster[side][i].startswith("?") for side, i, *_ in unknown) and len(live) > 3:
                print("      名前にならない枠（「???」など）を、後の試合の画面で読み直します…")
                later = [full_frame(vid, live[k][0] + 8, near=True) for k in sorted({len(live) // 2, len(live) - 1})]
                ai_names |= overlay.reread_later(unknown, roster, lay, later)
            for side, i, *_ in unknown:
                if not roster[side][i].startswith("?"):
                    (new_dir / f"{side}P_{i + 1:02d}.png").unlink(missing_ok=True)
            unknown = [u for u in unknown if roster[u[0]][u[1]].startswith("?")]
            if ai_names:
                print(f"      AIが読んだ名前: {'、'.join(sorted(ai_names))}（辞書に登録済み）")
    for s in (1, 2):
        print(f"      {s}P側のメンバー表: {'、'.join(dict.fromkeys(n for n in roster[s] if n))}")
    if unknown:
        print(f"      ※辞書にない名前が {len(unknown)} 行あります（画像: {new_dir}）。")
        print(f"        python names.py {vid} で名前を登録してから再実行してください（今回は ?1P-行番号 として扱います）")
    bar, seen = None, {}
    if "name_text" in lay:
        def bar(t, s):
            if (t, s) not in seen:
                seen[t, s], by_ai = overlay.bar_name(imread(str(frames[t])), lay, s, ai=True)
                if by_ai:
                    ai_names.add(seen[t, s])
            return seen[t, s]
    matches = extract.extract(F, segs, roster, bar)
    lives = [sum(1 for n in roster[side] if n) for side in (1, 2)]
    register(a, vid, meta, lay, matches, lives)


def register(a, vid, meta, lay, matches, lives):
    """抽出した試合を表示し、DBに登録する（どの大会でも共通）"""
    from analyzer.util import imwrite
    # キャラの見本に無い顔アイコンは書き出して、chars.py で登録できるようにする
    char_dir = CACHE_DIR / vid / "new_chars"
    unknown_chars = [(k, s_, m[f"por{s_}"]) for k, m in enumerate(matches, 1) for s_ in (1, 2) if m[f"c{s_}"] is None]
    if unknown_chars:
        char_dir.mkdir(parents=True, exist_ok=True)
        for k, s_, por in unknown_chars:
            imwrite(str(char_dir / f"{k:03d}_{s_}P.png"), por)
        print(f"      ※キャラを判定できない顔アイコンが {len(unknown_chars)} 件あります（画像: {char_dir}）。")
        print(f"        python chars.py {vid} でキャラを登録してから再実行してください")
    print(f"[5/6] 試合: {len(matches)} 件")
    cname = lambda c, v: ("S" if v == "S" else "") + (c or "?")
    mark_similar(connect(), vid, matches)
    for k, m in enumerate(matches, 1):
        w = {1: "1P勝ち", 2: "2P勝ち", None: "勝敗不明"}[m["winner"]]
        ex = "  [エキシビション]" if m.get("exhibition") else ""
        sc = f"{m['s1']}-{m['s2']}" if m["s1"] is not None else "?"
        note = f"  ※{' / '.join(m['unsure'])}" if m["unsure"] else ""
        print(f"   {k:2d}. {fmt(m['start'])}  {m['p1']}({cname(m['c1'], m['v1'])}) vs "
              f"{m['p2']}({cname(m['c2'], m['v2'])})  {w}  残り{sc}{ex}{note}")

    if a.dry_run:
        print("[6/6] --dry-run のため登録しません")
        return
    ev = lay.get("event", {})
    con = connect()
    eid = add_event(con, re.sub(ev.get("part", r"$^"), "", meta["title"]), meta["held_on"], series=ev.get("series"), format=ev.get("format"),
                    team1=ev.get("team1"), team2=ev.get("team2"))
    add_video(con, vid, eid, meta["title"], *lives)
    con.execute("DELETE FROM matches WHERE video_id=? AND verified=0", (vid,))  # 再実行時は未確認分を入れ直す
    # 人が確認・追加・除外した試合と同じ試合（開始が前後30秒以内）は、自動抽出の結果で増やさない
    kept = [r[0] for r in con.execute("SELECT start_sec FROM matches WHERE video_id=?", (vid,))]
    added = 0
    for m in matches:
        if any(abs(t - m["start"]) <= 30 for t in kept):
            continue
        add_match(con, vid, int(m["start"]), m["p1"], m["c1"], m["p2"], m["c2"], p1_ver=m["v1"], p2_ver=m["v2"],
                  p1_team=ev.get("team1"), p2_team=ev.get("team2"), winner=m["winner"],
                  team1_score=m["s1"], team2_score=m["s2"], end_sec=int(m["end"]),
                  exhibition=int(m.get("exhibition", False)),
                  note=" / ".join(m["unsure"]) or None)
        added += 1
    recompute_scores(con, vid)
    con.commit()
    if kept:
        print(f"      確認済み・手入力の {len(kept)} 試合はそのまま残しました")
    print(f"[6/6] DBに登録しました（自動抽出 {added} 試合）")
    import export
    export.main()


if __name__ == "__main__":
    main()
