# スパ2X 対戦データベース

**サイトを見るだけなら → https://horietsubasa24.github.io/ssf2x-db/** （以下は管理者向けの手順）

スーパーストリートファイターIIX の大会配信（YouTube）から対戦を自動で抽出してDBに登録し、
検索できる静的サイト（GitHub Pages）として公開する。

- 抽出・登録ツール：Python（このフォルダ）
- データの正本：`matches.db`（SQLite）
- 公開サイト：`docs/`（`docs/data/db.json` を読む静的サイト）

## 準備

```
pip install -r requirements.txt
```

ffmpeg にパスを通しておく。

配信やゲーム画面から切り出した画像は公開しない方針のため、リポジトリに含めていない。
次のフォルダは手元だけに置き、別途バックアップする（無いと解析できない）。

- `analyzer/templates/`：ゲーム画面の目印（KO・キャラ選択・CONTINUE）
- `assets/chars/`：キャラの顔アイコンの見本
- `layouts/<レイアウト名>/`：本編の目印の画像と選手名の画像辞書

## 新しい配信を登録する（いちばん簡単な方法）

`登録.bat` をダブルクリックして、動画のURLを貼り付けて Enter を2回押す（複数なら1行に1つ）。
解析 → DB登録 → GitHubへの反映まで自動で行い、数分後に公開サイトが更新される。

## 新しい配信を登録する（コマンドで行う場合）

```
python ingest.py https://www.youtube.com/watch?v=XXXXXXXXXXX --dry-run   # 結果を見るだけ
python ingest.py https://www.youtube.com/watch?v=XXXXXXXXXXX             # DBに登録してサイト用データを書き出す
```

処理の流れ：動画情報の取得 → ダウンロード（`videos/`）→ 1秒1枚の画像化と画面解析（`cache/`）
→ 本編（東西戦）の範囲の判定 → 試合の抽出 → DB登録 → `docs/data/db.json` の書き出し。
2回目以降はダウンロードと解析の結果を再利用する（`--rescan` で解析をやり直す）。

### 途中で止まったとき・案内が出たとき

| 案内 | すること |
|---|---|
| 辞書にない名前がある | 通常はAIが自動で読んで登録する（下記）。AIが使えないときや読めなかったときは `python names.py 動画ID` で入力して登録し、再実行 |
| キャラを判定できない顔アイコンがある | `python chars.py 動画ID` で、表示される顔アイコンのキャラを選んで登録し、再実行 |
| 合うレイアウトがない | 書き出された代表画面を見て `layouts/` に設定を追加する（下記） |

### 新しい選手名をAIで読む

辞書にない選手名は、手元のPCで動く日本語OCRモデル [Stockmark-OCR](https://huggingface.co/stockmark/Stockmark-OCR)（0.8B、Apache 2.0、無料・オフライン）で読み、辞書に登録する。
- 準備（最初の1回）：`pip install -r requirements.txt` のあと `python -m analyzer.llm`（モデル約3.4GBをダウンロード）。準備していなければ従来どおり手入力
- GPU版の PyTorch が入っていればGPU、なければCPUで動く
- 序盤に「???」（未発表）だった枠は、後の試合の画面で読み直す
- AIが読んだ名前の試合は「要確認」になる。合っていれば `python fix.py ok 試合ID`（その選手名のAIの印も消える）、
  違っていれば `python fix.py set 試合ID p1=正しい名前` と `python fix.py alias 間違った名前 正しい名前`

## 抽出の決まりごと（東西戦）

- 1試合 = キャラ選択画面 → 対戦 → 負けた側に CONTINUE が出るまで。CONTINUE の後のCPU戦は数えない
- 本編の開始：開始時に両側のメンバー表が強調されている最初の試合
- 選手名：メンバー表の強調行と選手名欄を追う。表示は手動更新で遅れることがあるため、
  試合の終盤で安定した表示（試合中の修正を含む）をその試合の選手とする。
  前の試合で負けた側が最後まで前と同じ表示なら `Unknown`
- 数に入らない対戦：次の試合で「勝った側だけ」が交代していれば、その対戦は除く（やり直しなど）
- 残り数：画面の数字は使わない（手動更新で遅れる）。開始人数（メンバー表の枠の数）− 負け数で計算する。
  どちらかが0になった試合で決着とし、それ以降の試合は除く
- キャラ：顔アイコンを見本（`assets/chars/`）と照合
- X版/S版：スーパーコンボゲージの枠が見えればX版、見えなければS版（豪鬼は常にX版）

## 誤りを直す（訂正ページ）

`訂正.bat` をダブルクリックすると、ブラウザで訂正ページ（http://127.0.0.1:8770/ 、このPCだけで動く）が開く。
動画を選ぶと試合が並び、選手名・キャラ・版・勝敗をその場で直して「保存」、合っていれば「確定」、
数えない試合は「数えない」。時刻をクリックするとその場面の動画が右に出る。
試合の追加、表記ゆれのまとめ、開始人数の変更もできる。直し終わったら「公開サイトに反映」でGitHubに送る。

## 誤りを直す（コマンドで行う場合）

```
python fix.py list 動画ID              # 一覧（--unsure で要確認だけ）
python fix.py ok 12 13                  # 内容はそのままで確認済みにする
python fix.py set 12 p2=タイガ c2=ken v2=S w=1
python fix.py hide 12                   # 試合として数えない
python fix.py add 動画ID 1:50:46 p1=CKN c1=zangief p2=タイガ c2=ken w=1
python fix.py alias PECO -L- PECO       # 表記ゆれをまとめる
python fix.py lives 動画ID 15 15        # 開始人数を直す
```

確認済み・手入力・除外にした試合は、`ingest.py` で処理し直しても上書きされない。
変更のたびに残り数を計算し直し、`docs/data/db.json` を書き出す。

DBを直接見るとき：`datasette matches.db`

## 他の大会に対応する（レイアウトの追加）

`layouts/<名前>.json` を追加する（`layouts/tink_touzai.json` が見本）。座標はすべて配信画面に対する割合。

| 項目 | 内容 |
|---|---|
| `match_title` | 動画タイトルに含まれる語（レイアウト選びの手がかり） |
| `event` | シリーズ名・形式・チーム名の既定値 |
| `markers` / `marker_min` | 本編中だけ映る目印の位置と画像。本編の範囲判定とレイアウト選びに使う |
| `game_rect` | ゲーム画面の位置。`"auto"` で配信ごとに自動検出 |
| `names` | 1P/2P の選手名欄の位置 |
| `rosters` | メンバー表の位置（x範囲、1行目の上端、行の間隔、行数） |
| `highlight` | 現在の選手を示す強調行の色の条件 |
| `thresholds` | 本編区間をつなぐ間隔・最短の長さ（秒） |

選手名の辞書は `layouts/<名前>/names/<選手名>/*.png`（`names.py` で登録）。

## 公開

`docs/` を GitHub Pages の公開フォルダにする（Settings → Pages → Branch: main, Folder: /docs）。
公開するのは対戦の記録とYouTubeへのリンクだけで、動画や画像は公開しない。
