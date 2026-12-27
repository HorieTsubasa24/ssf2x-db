"""matches.db → docs/data/db.json （GitHub Pages用）"""
import json
import re
import unicodedata
from db import connect, ROOT


def aliases(con):
    """選手ID → 検索用の別名。「松(dhalsim)」「*村上*(*)」のような条件つきの書き方は、名前の部分だけにする"""
    chars = {r["id"] for r in con.execute("SELECT id FROM characters")}
    out = {}
    for r in con.execute("SELECT alias, player_id, name FROM player_aliases JOIN players ON players.id=player_id ORDER BY alias"):
        m = re.fullmatch(r"(.+)\(([^()]*)\)", r["alias"])
        a = m[1] if m and (m[2].startswith("*") or m[2] in chars or m[2][1:] in chars) else r["alias"]
        a = a.strip("*")
        if a != r["name"] and a not in out.setdefault(r["player_id"], []):
            out[r["player_id"]].append(a)
    # 試合で実際に使われた別名も足す
    for s in (1, 2):
        for r in con.execute(f"SELECT DISTINCT p{s}_player p, p{s}_shown a FROM matches WHERE hidden=0 AND p{s}_shown IS NOT NULL ORDER BY a"):
            if r["a"] not in out.setdefault(r["p"], []):
                out[r["p"]].append(r["a"])
    return out


def aka(shown, name):
    """名前の横に出す別名。記号・全角半角・大文字小文字だけの違いなら出さない"""
    key = lambda x: "".join(c for c in unicodedata.normalize("NFKC", x).casefold() if c.isalnum() or c == "ー")
    return shown if shown and key(shown) != key(name) else None


def main():
    con = connect()
    con.row_factory = lambda c, r: {d[0]: v for d, v in zip(c.description, r)}
    data = {
        "events": con.execute("SELECT * FROM events ORDER BY held_on DESC, id DESC").fetchall(),
        "videos": con.execute("SELECT id, event_id e, title FROM videos").fetchall(),
        "players": con.execute("SELECT id, name FROM players WHERE id IN (SELECT p1_player FROM matches WHERE hidden=0 UNION SELECT p2_player FROM matches WHERE hidden=0) ORDER BY name").fetchall(),
        "characters": con.execute("SELECT id, name_ja, name_en, sort, has_s FROM characters ORDER BY sort").fetchall(),
        "matches": con.execute(
            "SELECT m.id, video_id v, start_sec t, p1_player p1, p1_char c1, p1_ver v1, p1_team t1, "
            "p2_player p2, p2_char c2, p2_ver v2, p2_team t2, winner w, team1_score s1, team2_score s2, "
            "CASE WHEN verified=0 THEN note END n, NULLIF(exhibition, 0) x, p1_shown a1, p2_shown a2 "
            "FROM matches m JOIN videos ON videos.id=m.video_id JOIN events e ON e.id=videos.event_id WHERE hidden=0 "
            # 開催日の新しい順。同じイベントの中は動画・時刻の順
            "ORDER BY e.held_on DESC, e.id DESC, videos.title, video_id, start_sec").fetchall(),
    }
    official = {p["id"]: p["name"] for p in data["players"]}
    for m in data["matches"]:
        for s in (1, 2):
            a = aka(m.pop(f"a{s}"), official[m[f"p{s}"]])
            if a:
                m[f"a{s}"] = a   # 別名で出場した試合だけに付ける
    names = aliases(con)
    for p in data["players"]:
        if names.get(p["id"]):
            p["a"] = names[p["id"]]
    out = ROOT / "docs" / "data" / "db.json"
    out.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{out}  matches={len(data['matches'])} players={len(data['players'])}")


if __name__ == "__main__":
    main()
