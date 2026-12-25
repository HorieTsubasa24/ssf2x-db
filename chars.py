"""キャラの見本（顔アイコン）を登録する

ingest.py がキャラを判定できない顔アイコンを見つけると cache/<動画ID>/new_chars/ に画像を書き出す。
このスクリプトはその画像を1枚ずつ表示し、キャラを選んでもらって見本に加える。

    python chars.py jqFiMYFoa-s
"""
import sys

import cv2

from analyzer import game
from analyzer.util import imread
from db import ROOT, connect


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    files = sorted((ROOT / "cache" / sys.argv[1] / "new_chars").glob("*.png"))
    if not files:
        print("登録待ちの顔アイコンはありません")
        return
    chars = connect().execute("SELECT id, name_ja FROM characters ORDER BY sort").fetchall()
    menu = "  ".join(f"{i}:{name}" for i, (_, name) in enumerate(chars, 1))
    for f in files:
        img = imread(f)
        cand, sc = game.identify_char(img)
        cv2.imshow("portrait", cv2.resize(img, None, fx=6, fy=6, interpolation=cv2.INTER_NEAREST))
        cv2.waitKey(1)
        print(menu)
        hint = f"（いちばん近い見本: {cand or '-'}、一致度 {sc:.2f}）"
        ans = input(f"{f.name} のキャラ番号{hint}（空欄でスキップ）: ").strip()
        if ans.isdigit() and 1 <= int(ans) <= len(chars):
            path = game.add_char_sample(chars[int(ans) - 1][0], img)
            f.unlink()
            print(f"  → {path.name} として登録しました")
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
