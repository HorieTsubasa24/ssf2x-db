"""matches.db → docs/data/db.json （GitHub Pages用）"""
import json
from db import connect, ROOT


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
            "CASE WHEN verified=0 THEN note END n, NULLIF(exhibition, 0) x "
            "FROM matches m JOIN videos ON videos.id=m.video_id JOIN events e ON e.id=videos.event_id WHERE hidden=0 "
            # 開催日の新しい順。同じイベントの中は動画・時刻の順
            "ORDER BY e.held_on DESC, e.id DESC, videos.title, video_id, start_sec").fetchall(),
    }
    out = ROOT / "docs" / "data" / "db.json"
    out.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{out}  matches={len(data['matches'])} players={len(data['players'])}")


if __name__ == "__main__":
    main()
