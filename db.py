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
                     ("exhibition", "INTEGER NOT NULL DEFAULT 0")):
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
        row = con.execute("SELECT player_id FROM player_aliases WHERE alias LIKE '*%' AND ? GLOB alias",
                          (f"{unicodedata.normalize('NFKC', name).upper()}({full})",)).fetchone()
    if row:
        return row[0]
    con.execute("INSERT OR IGNORE INTO players(name) VALUES (?)", (name,))
    return con.execute("SELECT id FROM players WHERE name=?", (name,)).fetchone()[0]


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
    con.execute(
        "INSERT INTO matches(video_id,start_sec,end_sec,p1_player,p1_char,p1_ver,p1_team,p2_player,p2_char,p2_ver,"
        "p2_team,winner,team1_score,team2_score,note,verified,exhibition) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(video_id,start_sec) DO UPDATE SET end_sec=excluded.end_sec, p1_player=excluded.p1_player, "
        "p1_char=excluded.p1_char, p1_ver=excluded.p1_ver, p1_team=excluded.p1_team, p2_player=excluded.p2_player, "
        "p2_char=excluded.p2_char, p2_ver=excluded.p2_ver, p2_team=excluded.p2_team, winner=excluded.winner, "
        "team1_score=excluded.team1_score, team2_score=excluded.team2_score, note=excluded.note, exhibition=excluded.exhibition WHERE verified=0",
        (video_id, start_sec, end_sec, player_id(con, p1, p1_char, p1_ver), p1_char, p1_ver, p1_team, player_id(con, p2, p2_char, p2_ver), p2_char,
         p2_ver, p2_team, winner, team1_score, team2_score, note, verified, exhibition),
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
