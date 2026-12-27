"""訂正用の管理ページ（手元のPCだけで動く）

    python admin.py        → http://127.0.0.1:8770/ をブラウザで開く（訂正.bat から起動）

公開サイト（docs/）とは別物で、GitHub Pages には載せない。
"""
import json
import subprocess
import threading
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import export
from analyzer import overlay
from db import ROOT, add_match, connect, player_id, recompute_scores

PORT = 8770
PAGE = ROOT / "admin" / "index.html"
LOCK = threading.Lock()
FIELDS = {"p1": "p1_player", "p2": "p2_player", "c1": "p1_char", "c2": "p2_char",
          "v1": "p1_ver", "v2": "p2_ver", "w": "winner"}


def rows(con, sql, args=()):
    cur = con.execute(sql, args)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def get_data(con):
    return {
        "videos": rows(con, "SELECT v.id, v.title, e.held_on, v.lives1, v.lives2 FROM videos v "
                            "JOIN events e ON e.id=v.event_id ORDER BY e.held_on DESC"),
        "players": [r["name"] for r in rows(con, "SELECT name FROM players ORDER BY name")],
        "characters": rows(con, "SELECT id, name_ja FROM characters ORDER BY sort"),
        "matches": rows(con, "SELECT m.id, m.video_id v, m.start_sec t, a.name p1, m.p1_char c1, m.p1_ver v1, "
                             "b.name p2, m.p2_char c2, m.p2_ver v2, m.winner w, m.team1_score s1, m.team2_score s2, "
                             "m.verified, m.hidden, m.note, m.exhibition x FROM matches m JOIN players a ON a.id=m.p1_player "
                             "JOIN players b ON b.id=m.p2_player JOIN videos v ON v.id=m.video_id JOIN events e ON e.id=v.event_id "
                             "ORDER BY e.held_on DESC, e.id DESC, v.title, m.video_id, m.start_sec"),
        "ai_names": sorted(overlay.ai_names()),
    }


def to_cols(con, body):
    vals = {}
    for k, col in FIELDS.items():
        if k not in body:
            continue
        v = body[k]
        if k in ("p1", "p2"):
            v = str(v).strip()
            if not v:
                raise ValueError("選手名が空です")
            v = player_id(con, v)
        elif k in ("c1", "c2"):
            v = v or None
        elif k in ("v1", "v2"):
            if v not in ("X", "S", "N", "D", "T"):
                raise ValueError("版は X・S・N・D・T のどれかです")
        elif k == "w":
            v = int(v)
            if v not in (1, 2):
                raise ValueError("勝った側は 1 か 2 です")
        vals[col] = v
    return vals


def names_of(con, mid):
    r = con.execute("SELECT a.name, b.name FROM matches m JOIN players a ON a.id=m.p1_player "
                    "JOIN players b ON b.id=m.p2_player WHERE m.id=?", (mid,)).fetchone()
    return set(r or ())


def video_of(con, mid):
    r = con.execute("SELECT video_id FROM matches WHERE id=?", (mid,)).fetchone()
    if not r:
        raise ValueError(f"試合ID {mid} はありません")
    return r[0]


def parse_time(s):
    sec = 0
    for part in str(s).strip().split(":"):
        sec = sec * 60 + int(part)
    return sec


def handle(path, body):
    con = connect()
    vid = None
    parts = path.strip("/").split("/")   # api/<action>[/<id>]
    action = parts[1] if len(parts) > 1 else ""
    if action == "data":
        return get_data(con)
    if action == "publish":
        return publish()
    if action in ("save", "ok", "hide", "unhide"):
        mid = int(parts[2])
        vid = video_of(con, mid)
        if action == "save":
            vals = to_cols(con, body)
            sets = ", ".join(f"{k}=?" for k in vals)
            con.execute(f"UPDATE matches SET {sets}, verified=1, note=NULL WHERE id=?", (*vals.values(), mid))
        elif action == "ok":
            con.execute("UPDATE matches SET verified=1, note=NULL WHERE id=?", (mid,))
        else:
            con.execute("UPDATE matches SET hidden=?, verified=1, note=NULL WHERE id=?", (int(action == "hide"), mid))
        if action in ("save", "ok"):
            overlay.confirm_names(names_of(con, mid))   # 人が確かめた選手名からAIの印を消す
    elif action == "add":
        vid = body["v"]
        teams = con.execute("SELECT e.team1_label, e.team2_label FROM videos v JOIN events e ON e.id=v.event_id "
                            "WHERE v.id=?", (vid,)).fetchone()
        if not teams:
            raise ValueError("動画が未登録です")
        for k in ("p1", "p2", "w"):
            if not str(body.get(k, "")).strip():
                raise ValueError("追加には 1P・2Pの選手名と勝った側が必要です")
        add_match(con, vid, parse_time(body["t"]), body["p1"].strip(), body.get("c1") or None, body["p2"].strip(),
                  body.get("c2") or None, p1_ver=body.get("v1") or "X", p2_ver=body.get("v2") or "X",
                  p1_team=teams[0], p2_team=teams[1], winner=int(body["w"]), verified=1)
    elif action == "alias":
        alias, official = body["alias"].strip(), body["official"].strip()
        if not alias or not official or alias == official:
            raise ValueError("別名と正式名を入れてください")
        new = player_id(con, official)
        old = con.execute("SELECT id FROM players WHERE name=?", (alias,)).fetchone()
        con.execute("INSERT OR REPLACE INTO player_aliases(alias, player_id) VALUES (?,?)", (alias, new))
        if old and old[0] != new:
            for col in ("p1_player", "p2_player"):
                con.execute(f"UPDATE matches SET {col}=? WHERE {col}=?", (new, old[0]))
            con.execute("UPDATE player_aliases SET player_id=? WHERE player_id=?", (new, old[0]))
            con.execute("DELETE FROM players WHERE id=?", (old[0],))
        overlay.confirm_names({official})
    elif action == "lives":
        vid = body["v"]
        con.execute("UPDATE videos SET lives1=?, lives2=? WHERE id=?", (int(body["l1"]), int(body["l2"]), vid))
    else:
        raise ValueError("不明な操作です")
    for v in ([vid] if vid else [r[0] for r in con.execute("SELECT id FROM videos")]):
        recompute_scores(con, v)
    con.commit()
    export.main()
    return get_data(con)


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")


def publish():
    git("add", "matches.db", "docs/data/db.json")
    if git("diff", "--cached", "--quiet").returncode == 0:
        return {"message": "反映する変更はありません"}
    git("commit", "-m", f"手修正 {datetime.now():%Y-%m-%d %H:%M}")
    r = git("push")
    if r.returncode != 0:
        raise ValueError("GitHubへの反映に失敗しました: " + r.stderr.strip()[-300:])
    return {"message": "公開サイトに反映しました（数分で更新されます）"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, data, ctype="application/json; charset=utf-8"):
        b = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self.send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        elif self.path.startswith("/api/data"):
            self.api({})
        else:
            self.send(404, {"error": "not found"})

    def do_POST(self):
        # 他のサイトからの書き込みを防ぐ（このページ自身からの要求だけ受け付ける）
        if self.headers.get("X-Admin") != "1":
            return self.send(403, {"error": "forbidden"})
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self.send(400, {"error": "送られたデータを読めません"})
        self.api(body)

    def api(self, body):
        try:
            with LOCK:
                self.send(200, handle(self.path, body))
        except (ValueError, KeyError) as e:
            self.send(400, {"error": str(e)})


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    url = f"http://127.0.0.1:{PORT}/"
    print(f"訂正ページ: {url}  （終わるときはこの画面を閉じる）")
    threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    srv.serve_forever()


if __name__ == "__main__":
    main()
