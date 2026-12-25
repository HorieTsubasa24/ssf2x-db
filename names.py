"""辞書にない選手名を登録する

ingest.py が辞書にない名前を見つけると cache/<動画ID>/new_names/ に画像を書き出す。
このスクリプトはその画像を1枚ずつ表示し、名前の入力を受けて辞書に登録する。

    python names.py jqFiMYFoa-s
"""
import sys

import cv2

from analyzer import overlay
from analyzer.util import imread
from db import ROOT


def main():
    vid = sys.argv[1]
    lay_name = sys.argv[2] if len(sys.argv) > 2 else None
    lays = overlay.load_layouts()
    lay = next((l for l in lays if l["name"] == lay_name), lays[0])
    files = sorted((ROOT / "cache" / vid / "new_names").glob("*.png"))
    if not files:
        print("登録待ちの名前はありません")
        return
    known = sorted({n for n, _ in overlay.name_dict(lay)})
    print("登録済み:", "、".join(known))
    for f in files:
        img = imread(f, cv2.IMREAD_GRAYSCALE)
        cv2.imshow("name", cv2.resize(img, None, fx=3, fy=3, interpolation=cv2.INTER_NEAREST))
        cv2.waitKey(1)
        name = input(f"{f.stem} の名前（空欄でスキップ）: ").strip()
        if name:
            overlay.add_name(lay, name, img)
            f.unlink()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
