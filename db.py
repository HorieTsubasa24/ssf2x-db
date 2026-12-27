"""DBの初期化と登録用ヘルパー"""
import os
import sqlite3
import unicodedata
from pathlib import Path

ROOT = Path(__file__).parent
DB_PATH = Path(os.environ.get("SSF2X_DB", ROOT / "matches.db"))


def connect():
    con = sqlite3.connect(DB_PATH)
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
    # 古いDBに後から足した列
    cols = {r[1] for r in con.execute("PRAGMA table_info(matches)")}
    for col, ddl in (("hidden", "INTEGER NOT NULL DEFAULT 0"), ("note", "TEXT"),
                     ("exhibition", "INTEGER NOT NULL DEFAULT 0"), ("p1_shown", "TEXT"), ("p2_shown", "TEXT")):
        if col not in cols:
            con.execute(f"ALTER TABLE matches ADD COLUMN {col} {ddl}")
    vcols = {r[1] for r in con.execute("PRAGMA table_info(videos)")}
    for col in ("lives1", "lives2"):
        if col not in vcols:
            con.execute(f"ALTER TABLE videos ADD COLUMN {col} INTEGER")
    return con


def player_id(con, name, char=None, ver=None):
    """表記ゆれ表を見てから、なければ選手を新規登録してIDを返す。別名は次の書き方もできる
    - 「松(dhalsim)」「松(Sken)」: そのキャラの試合だけをまとめる（同じ名前の別人がいるとき。S付きはSキャラ限定）
    - 「*PECO*(*ken)」: 「PECO」を含む名前で、ケン（Sケンも）の試合をまとめる"""
    full = f"S{char}" if ver == "S" else char
    row = con.execute("SELECT player_id FROM player_aliases WHERE alias IN (?,?,?) ORDER BY alias=? DESC, alias=? DESC",
                      (f"{name}({full})", f"{name}({char})", name, f"{name}({full})", f"{name}({char})")).fetchone()
    if not row and char:
        row = con.execute("SELECT player_id FROM player_aliases WHERE alias LIKE '*%' AND ? GLOB alias ORDER BY length(alias) DESC",
                          (f"{unicodedata.normalize('NFKC', name).upper()}({full})",)).fetchone()
    if row:
        return row[0]
    con.execute("INSERT OR IGNORE INTO players(name) VALUES (?)", (name,))
    return con.execute("SELECT id FROM players WHERE name=?", (name,)).fetchone()[0]


MISREAD = {"2回覧", "グリゲラ"}   # 別名の表にあるが、読み取りの癖で実際の表示ではない名前


def shown_name(con, name, pid):
    """画面の名前が登録名と違えば（別名での出場なら）その名前、同じなら None"""
    official = con.execute("SELECT name FROM players WHERE id=?", (pid,)).fetchone()[0]
    return None if name == official or name in MISREAD else name


def drop_shown(con, mid, vals):
    """選手を別の人に直すときは、前の選手の別名も消す（vals は matches の列 → 新しい値）"""
    for s in (1, 2):
        new = vals.get(f"p{s}_player")
        if new is not None and new != con.execute(f"SELECT p{s}_player FROM matches WHERE id=?", (mid,)).fetchone()[0]:
            vals[f"p{s}_shown"] = None


def merge_player(con, alias, old, new):
    """選手 old の試合を new にまとめる。まとめる前の名前は、その試合に別名として残す"""
    for s in (1, 2):
        con.execute(f"UPDATE matches SET p{s}_player=?, p{s}_shown=COALESCE(p{s}_shown, ?) WHERE p{s}_player=?",
                    (new, shown_name(con, alias, new), old))
    con.execute("UPDATE player_aliases SET player_id=? WHERE player_id=?", (new, old))
    con.execute("DELETE FROM players WHERE id=?", (old,))


def mark_similar(con, vid, matches):
    """初めて出た選手名が、同じキャラを使う登録済みの選手名と似ていたら、同一人物か分からないので要確認にする（1人1試合だけ）"""
    from difflib import SequenceMatcher
    def key(s):   # 全角半角・大文字小文字・ひらがなカタカナ・記号の違いを無視する
        s = unicodedata.normalize("NFKC", s).casefold()
        return "".join(chr(ord(x) - 96) if "ァ" <= x <= "ヶ" else x for x in s if x.isalnum() or x == "ー")
    known = {}
    for name, char in con.execute(
            "SELECT p.name, char FROM (SELECT video_id, verified, p1_player p, p1_char char FROM matches WHERE hidden=0 "
            "UNION ALL SELECT video_id, verified, p2_player, p2_char FROM matches WHERE hidden=0) m "
            "JOIN players p ON p.id=m.p WHERE video_id<>? OR verified=1", (vid,)):
        known.setdefault(name, set()).add(char)
    done = set()
    for m in matches:
        for s in (1, 2):
            pid = player_id(con, m[f"p{s}"], m[f"c{s}"], m[f"v{s}"])
            name = con.execute("SELECT name FROM players WHERE id=?", (pid,)).fetchone()[0]
            if name in known or name in done or name == "Unknown" or name.startswith("?"):
                continue
            if con.execute("SELECT 1 FROM player_aliases WHERE player_id=?", (pid,)).fetchone():
                continue   # 人が表記をまとめた選手は確認済み
            done.add(name)
            like = [(SequenceMatcher(None, *sorted((key(name), key(n)), key=len)).ratio(), n)
                    for n, chars in known.items() if m[f"c{s}"] in chars]
            like = [n for r, n in sorted(like, reverse=True) if r >= 0.6][:3]
            if like:
                m["unsure"].append(f"「{name}」は「{'」「'.join(like)}」と同一人物か未確認")
    con.rollback()   # 名前を調べるために作られた選手を残さない


def add_event(con, name, held_on=None, *, series=None, format=None, team1="東", team2="西"):
    """イベントを登録（同名・同日なら更新）してIDを返す"""
    con.execute(
        "INSERT INTO events(name,series,held_on,format,team1_label,team2_label) VALUES (?,?,?,?,?,?) "
        "ON CONFLICT(name,held_on) DO UPDATE SET series=excluded.series, format=excluded.format, "
        "team1_label=excluded.team1_label, team2_label=excluded.team2_label",
        (name, series, held_on, format, team1, team2),
    )
    return con.execute("SELECT id FROM events WHERE name=? AND held_on IS ?", (name, held_on)).fetchone()[0]


def add_video(con, vid, event_id, title, lives1=None, lives2=None):
    con.execute(
        "INSERT INTO videos(id,event_id,title,lives1,lives2) VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
        "event_id=excluded.event_id, title=excluded.title, lives1=excluded.lives1, lives2=excluded.lives2",
        (vid, event_id, title, lives1, lives2),
    )


def add_match(con, video_id, start_sec, p1, p1_char, p2, p2_char, *, p1_ver=None, p2_ver=None,
              p1_team=None, p2_team=None, winner=None, team1_score=None, team2_score=None, end_sec=None,
              note=None, verified=0, exhibition=0):
    """p1_ver / p2_ver: 'X'（スーパーコンボゲージあり）か 'S'（なし＝Sキャラ）"""
    id1, id2 = player_id(con, p1, p1_char, p1_ver), player_id(con, p2, p2_char, p2_ver)
    con.execute(
        "INSERT INTO matches(video_id,start_sec,end_sec,p1_player,p1_char,p1_ver,p1_team,p2_player,p2_char,p2_ver,"
        "p2_team,winner,team1_score,team2_score,note,verified,exhibition,p1_shown,p2_shown) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(video_id,start_sec) DO UPDATE SET end_sec=excluded.end_sec, p1_player=excluded.p1_player, "
        "p1_char=excluded.p1_char, p1_ver=excluded.p1_ver, p1_team=excluded.p1_team, p2_player=excluded.p2_player, "
        "p2_char=excluded.p2_char, p2_ver=excluded.p2_ver, p2_team=excluded.p2_team, winner=excluded.winner, "
        "team1_score=excluded.team1_score, team2_score=excluded.team2_score, note=excluded.note, exhibition=excluded.exhibition, "
        "p1_shown=excluded.p1_shown, p2_shown=excluded.p2_shown WHERE verified=0",
        (video_id, start_sec, end_sec, id1, p1_char, p1_ver, p1_team, id2, p2_char,
         p2_ver, p2_team, winner, team1_score, team2_score, note, verified, exhibition,
         shown_name(con, p1, id1), shown_name(con, p2, id2)),
    )


def recompute_scores(con, video_id):
    """チームスコア（残り数）を勝敗から計算し直す。画面の数字は手動更新で遅れるため使わない。
    残り数 = 開始人数（videos.lives1/lives2）− それまでの負け数。除外した試合とエキシビションは数えない。"""
    lives = con.execute("SELECT lives1, lives2 FROM videos WHERE id=?", (video_id,)).fetchone()
    if not lives or lives[0] is None:
        return
    lost = [0, 0]
    for mid, w in con.execute("SELECT id, winner FROM matches WHERE video_id=? AND hidden=0 AND exhibition=0 ORDER BY start_sec",
                              (video_id,)).fetchall():
        if w in (1, 2):
            lost[2 - w] += 1
        con.execute("UPDATE matches SET team1_score=?, team2_score=? WHERE id=?",
                    (lives[0] - lost[0], lives[1] - lost[1], mid))
