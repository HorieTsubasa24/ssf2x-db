-- スパ2X 対戦データベース
PRAGMA foreign_keys = ON;

-- イベント（大会・企画）。1イベントに複数の動画（前編/後編など）がありうる
CREATE TABLE IF NOT EXISTS events (
  id          INTEGER PRIMARY KEY,
  name        TEXT NOT NULL,            -- 例: 水曜TINK-スパ2X東西戦
  series      TEXT,                     -- 例: 水曜TINK（シリーズでまとめて検索する用）
  held_on     TEXT,                     -- 開催日 YYYY-MM-DD
  format      TEXT,                     -- 例: 東西戦 / トーナメント
  team1_label TEXT,                     -- 例: 東
  team2_label TEXT,                     -- 例: 西
  UNIQUE (name, held_on)
);

CREATE TABLE IF NOT EXISTS videos (
  id       TEXT PRIMARY KEY,            -- YouTube動画ID
  event_id INTEGER NOT NULL REFERENCES events(id),
  title    TEXT NOT NULL,
  lives1   INTEGER,                     -- 東西戦の開始人数（1P側＝チーム1 / 2P側＝チーム2）
  lives2   INTEGER
);

CREATE TABLE IF NOT EXISTS players (
  id   INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE             -- 正式表記
);

-- OCRの読み間違い・表記ゆれ → 正式な選手
CREATE TABLE IF NOT EXISTS player_aliases (
  alias     TEXT PRIMARY KEY,
  player_id INTEGER NOT NULL REFERENCES players(id)
);

CREATE TABLE IF NOT EXISTS characters (
  id      TEXT PRIMARY KEY,             -- 例: cammy
  name_ja TEXT NOT NULL,
  name_en TEXT NOT NULL,
  sort    INTEGER NOT NULL,
  has_s   INTEGER NOT NULL DEFAULT 1    -- S版（スーパーコンボゲージなし）があるか。豪鬼のみ0
);

CREATE TABLE IF NOT EXISTS matches (
  id          INTEGER PRIMARY KEY,
  video_id    TEXT NOT NULL REFERENCES videos(id),
  start_sec   INTEGER NOT NULL,         -- 動画内の開始秒（YouTubeの &t= に使う）
  end_sec     INTEGER,
  p1_player   INTEGER NOT NULL REFERENCES players(id),
  p1_char     TEXT REFERENCES characters(id),
  p1_ver      TEXT CHECK (p1_ver IN ('X', 'S', 'N', 'D', 'T')),  -- X=スーパーコンボゲージあり / S=なし（Sキャラ） / Hyper SF2 は N=ノーマル D=ダッシュ T=ターボ も
  p1_shown    TEXT,                     -- 別名で出場していたときの画面の名前（登録名と同じ・不明なら NULL）
  p1_team     TEXT,                     -- 1P側のチーム（東/西）
  p2_player   INTEGER NOT NULL REFERENCES players(id),
  p2_char     TEXT REFERENCES characters(id),
  p2_ver      TEXT CHECK (p2_ver IN ('X', 'S', 'N', 'D', 'T')),
  p2_shown    TEXT,
  p2_team     TEXT,
  winner      INTEGER CHECK (winner IN (1, 2)),  -- 1=1P勝ち 2=2P勝ち NULL=不明
  team1_score INTEGER,                  -- 試合後のチームスコア
  team2_score INTEGER,
  verified    INTEGER NOT NULL DEFAULT 0,  -- 人が確認済みなら1（自動抽出で上書きしない）
  hidden      INTEGER NOT NULL DEFAULT 0,  -- 1=試合として数えない（人が除外した。公開データに出さない）
  note        TEXT,                     -- 要確認の理由（自動抽出が付ける。確認済みにすると消える）
  exhibition  INTEGER NOT NULL DEFAULT 0,  -- 1=東西戦の決着後などのエキシビション（残り数の計算に入れない）
  UNIQUE (video_id, start_sec)
);
CREATE INDEX IF NOT EXISTS idx_m_p1 ON matches(p1_player);
CREATE INDEX IF NOT EXISTS idx_m_p2 ON matches(p2_player);

INSERT OR IGNORE INTO characters (id, name_ja, name_en, sort) VALUES
 ('ryu','リュウ','Ryu',1), ('ehonda','エドモンド本田','E.Honda',2), ('blanka','ブランカ','Blanka',3),
 ('guile','ガイル','Guile',4), ('ken','ケン','Ken',5), ('chunli','春麗','Chun-Li',6),
 ('zangief','ザンギエフ','Zangief',7), ('dhalsim','ダルシム','Dhalsim',8),
 ('boxer','M.バイソン','M.Bison (Boxer)',9), ('claw','バルログ','Vega (Claw)',10),
 ('sagat','サガット','Sagat',11), ('dictator','ベガ','Bison (Dictator)',12),
 ('cammy','キャミィ','Cammy',13), ('thawk','T.ホーク','T.Hawk',14),
 ('feilong','フェイロン','Fei Long',15), ('deejay','ディージェイ','Dee Jay',16),
 ('akuma','豪鬼','Akuma',17);
UPDATE characters SET has_s = 0 WHERE id = 'akuma';
