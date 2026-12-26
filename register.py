"""動画URL（または手元の動画ファイル）を渡すだけで、解析 → DB登録 → GitHubへ反映（公開サイトの更新）まで行う

    python register.py URL [URL ...]     # 複数まとめて渡せる
    python register.py                    # URLを1行ずつ入力（空行で開始）

登録.bat から呼ばれる。
"""
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from db import ROOT


def run(cmd):
    return subprocess.run(cmd, cwd=ROOT).returncode


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")


def main():
    urls = [a for a in sys.argv[1:] if a.strip()]
    if not urls:
        print("登録する動画のURLか、動画ファイルの場所を貼り付けてください（複数なら1行に1つ、空行で開始）")
        while True:
            line = input("> ").strip()
            if not line:
                break
            # 動画ファイルの場所は空白を含むことがある（「パスのコピー」の " " 付きにも対応）
            urls.extend([line] if Path(line).is_file() else [q or w for q, w in re.findall(r'"([^"]+)"|(\S+)', line)])
    if not urls:
        print("URLがありません")
        return 1

    ok, ng = [], []
    for i, url in enumerate(urls, 1):
        print(f"\n===== {i}/{len(urls)}: {url} =====")
        (ok if run([sys.executable, "ingest.py", url]) == 0 else ng).append(url)

    if ok:
        git("add", "matches.db", "docs/data/db.json")
        if git("diff", "--cached", "--quiet").returncode != 0:
            msg = f"データ更新 {datetime.now():%Y-%m-%d %H:%M}（{len(ok)} 本）\n\n" + "\n".join(Path(u).name if Path(u).is_file() else u for u in ok)
            git("commit", "-m", msg)
            print("\nGitHubへ反映しています…")
            r = git("push")
            if r.returncode == 0:
                print("公開サイトに反映しました（数分で https://horietsubasa24.github.io/ssf2x-db/ に出ます）")
            else:
                print("GitHubへの反映に失敗しました。ネット接続を確かめて、もう一度実行してください\n" + r.stderr)
                ng.append("(push)")
        else:
            print("\nデータに変更はありませんでした")

    print(f"\n完了: 成功 {len(ok)} 本 / 失敗 {len(ng)} 本")
    for u in ng:
        print("  失敗:", u)
    return 1 if ng else 0


if __name__ == "__main__":
    sys.exit(main())
