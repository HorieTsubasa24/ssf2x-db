"""登録済みの試合を人が確認・修正する

    python fix.py list [動画ID] [--unsure]      試合の一覧（--unsure で要確認だけ）
    python fix.py ok 試合ID [試合ID ...]        確認済みにする（内容はそのまま）
    python fix.py set 試合ID 項目=値 ...        内容を直して確認済みにする
    python fix.py hide 試合ID                   試合として数えない（公開データから外す）
    python fix.py unhide 試合ID                 hide を取り消す
    python fix.py add 動画ID 時刻 項目=値 ...   取りこぼした試合を手で追加する（時刻は 1:23:45 か秒数）
    python fix.py alias 別名 正式名             選手名の表記ゆれをまとめる（既存の試合も付け替える）
    python fix.py rename 旧名 新名              選手名を変える
    python fix.py lives 動画ID 1P側 2P側        東西戦の開始人数を直す

項目: p1 p2（選手名） c1 c2（キャラID: ryu ken guile …） v1 v2（X か S） w（勝った側 1 か 2）

確認済み・手入力・除外した試合は、ingest.py で同じ動画を処理し直しても上書きされない。
変更のたびに残り数を勝敗から計算し直し、公開用データ（docs/data/db.json）を書き出す。
"""
import sys

import export
from db import add_match, connect, player_id, recompute_scores

FIELDS = {"p1": "p1_player", "p2": "p2_player", "c1": "p1_char", "c2": "p2_char",
          "v1": "p1_ver", "v2": "p2_ver", "w": "winner"}


def fmt(t):
    return f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}"


def parse_time(s):
    sec = 0
    for part in s.split(":"):
        sec = sec * 60 + int(part)
    return sec


def parse_fields(con, args):
    vals = {}
    chars = {r[0] for r in con.execute("SELECT id FROM characters")}
    for a in args:
        if "=" not in a:
            sys.exit(f"項目=値 の形で指定してください: {a}")
        k, v = a.split("=", 1)
        if k not in FIELDS:
            sys.exit(f"知らない項目です: {k}（使えるのは {' '.join(FIELDS)}）")
        if k in ("p1", "p2"):
            v = player_id(con, v)
        elif k in ("c1", "c2") and v not in chars:
            sys.exit(f"知らないキャラIDです: {v}（{' '.join(sorted(chars))}）")
        elif k in ("v1", "v2") and v not in ("X", "S", "N", "D", "T"):
            sys.exit("版は X・S・N・D・T のどれかです")
        elif k == "w":
            if v not in ("1", "2"):
                sys.exit("勝った側は 1 か 2 です")
            v = int(v)
        vals[FIELDS[k]] = v
    return vals


def video_of(con, mid):
    row = con.execute("SELECT video_id FROM matches WHERE id=?", (mid,)).fetchone()
    if not row:
        sys.exit(f"試合ID {mid} はありません")
    return row[0]


def cmd_list(con, args):
    unsure = "--unsure" in args
    args = [a for a in args if a != "--unsure"]
    q = ("SELECT m.id, m.video_id, m.start_sec, a.name, m.p1_char, m.p1_ver, b.name, m.p2_char, m.p2_ver, m.winner, "
         "m.team1_score, m.team2_score, m.verified, m.hidden, m.note, m.exhibition FROM matches m "
         "JOIN players a ON a.id=m.p1_player JOIN players b ON b.id=m.p2_player WHERE 1=1")
    params = []
    if args:
        q += " AND m.video_id=?"
        params.append(args[0])
    if unsure:
        q += " AND m.verified=0 AND m.note IS NOT NULL"
    for (mid, vid, t, p1, c1, v1, p2, c2, v2, w, s1, s2, ver, hid, note, ex) in con.execute(q + " ORDER BY m.video_id, m.start_sec", params):
        mark = "除外" if hid else ("確認済" if ver else ("要確認" if note else ""))
        score = "エキシビション" if ex else f"残り{s1}-{s2}"
        cn = lambda c, v: (v if v and v != "X" else "") + (c or "?")
        print(f"{mid:5d}  {vid} {fmt(t)}  {p1}({cn(c1, v1)}) vs {p2}({cn(c2, v2)})  {w}P勝ち  {score}  "
              f"{mark}{'：' + note if note and not ver else ''}")


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    cmd, args = sys.argv[1], sys.argv[2:]
    con = connect()
    if cmd == "list":
        cmd_list(con, args)
        return
    videos = set()
    if cmd == "ok":
        for mid in map(int, args):
            videos.add(video_of(con, mid))
            con.execute("UPDATE matches SET verified=1, note=NULL WHERE id=?", (mid,))
    elif cmd == "set":
        mid = int(args[0])
        videos.add(video_of(con, mid))
        vals = parse_fields(con, args[1:])
        sets = ", ".join(f"{k}=?" for k in vals)
        con.execute(f"UPDATE matches SET {sets}, verified=1, note=NULL WHERE id=?", (*vals.values(), mid))
    elif cmd in ("hide", "unhide"):
        for mid in map(int, args):
            videos.add(video_of(con, mid))
            con.execute("UPDATE matches SET hidden=?, verified=1, note=NULL WHERE id=?", (int(cmd == "hide"), mid))
    elif cmd == "add":
        vid, t = args[0], parse_time(args[1])
        if not con.execute("SELECT 1 FROM videos WHERE id=?", (vid,)).fetchone():
            sys.exit(f"動画 {vid} は未登録です。先に ingest.py で登録してください")
        vals = parse_fields(con, args[2:])
        need = {"p1_player", "p2_player", "winner"} - set(vals)
        if need:
            sys.exit("追加には p1 p2 w が必要です")
        name = lambda pid: con.execute("SELECT name FROM players WHERE id=?", (pid,)).fetchone()[0]
        teams = con.execute("SELECT e.team1_label, e.team2_label FROM videos v JOIN events e ON e.id=v.event_id "
                            "WHERE v.id=?", (vid,)).fetchone()
        add_match(con, vid, t, name(vals["p1_player"]), vals.get("p1_char"), name(vals["p2_player"]),
                  vals.get("p2_char"), p1_ver=vals.get("p1_ver"), p2_ver=vals.get("p2_ver"),
                  p1_team=teams[0], p2_team=teams[1], winner=vals["winner"], verified=1)
        videos.add(vid)
    elif cmd == "alias":
        alias, official = args
        new = player_id(con, official)
        old = con.execute("SELECT id FROM players WHERE name=?", (alias,)).fetchone()
        con.execute("INSERT OR REPLACE INTO player_aliases(alias, player_id) VALUES (?,?)", (alias, new))
        if old and old[0] != new:
            for col in ("p1_player", "p2_player"):
                con.execute(f"UPDATE matches SET {col}=? WHERE {col}=?", (new, old[0]))
            con.execute("UPDATE player_aliases SET player_id=? WHERE player_id=?", (new, old[0]))
            con.execute("DELETE FROM players WHERE id=?", (old[0],))
        print(f"「{alias}」を「{official}」にまとめました")
    elif cmd == "rename":
        old, new = args
        if con.execute("SELECT 1 FROM players WHERE name=?", (new,)).fetchone():
            sys.exit(f"「{new}」は既にいます。まとめるときは alias を使ってください")
        if not con.execute("UPDATE players SET name=? WHERE name=?", (new, old)).rowcount:
            sys.exit(f"「{old}」はいません")
    elif cmd == "lives":
        vid, l1, l2 = args[0], int(args[1]), int(args[2])
        con.execute("UPDATE videos SET lives1=?, lives2=? WHERE id=?", (l1, l2, vid))
        videos.add(vid)
    else:
        sys.exit(__doc__)
    # 確認・修正した試合の選手名は人が確かめたので、AIが読んだ印を消す
    if cmd in ("ok", "set", "add"):
        from analyzer import overlay
        ids = [int(a) for a in args if a.isdigit()] if cmd != "add" else []
        q = "SELECT a.name, b.name FROM matches m JOIN players a ON a.id=m.p1_player JOIN players b ON b.id=m.p2_player WHERE m.id=?"
        overlay.confirm_names({n for mid in ids for n in (con.execute(q, (mid,)).fetchone() or ())})
    for vid in videos:
        recompute_scores(con, vid)
    con.commit()
    if cmd in ("ok", "set", "hide", "unhide", "add"):
        cmd_list(con, [videos.pop()] if len(videos) == 1 else [])
    export.main()


if __name__ == "__main__":
    main()
