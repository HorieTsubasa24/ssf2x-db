"""手元のPCで動く画像対応LLM（Ollama + Qwen2.5-VL）で、辞書にない選手名を読む

Ollama が動いていない・モデルが無いときは None を返し、従来どおり人が names.py で登録する。
"""
import base64
import json
import urllib.request

import cv2

OLLAMA = "http://localhost:11434"
MODEL = "qwen2.5vl:7b"
PROMPT = ("この画像は格闘ゲーム大会の配信画面の一部で、選手名が1つ書かれています。"
          "画像に見えている文字を、1文字ずつそのまま書き写してください。"
          "英字は英字のまま（カタカナに直さない）、カタカナはカタカナのまま（英字に直さない）、"
          "大文字・小文字もそのままにしてください。翻訳や読みがなは不要です。"
          "選手名だけを出力し、説明や記号は付けないでください。")


def available():
    try:
        with urllib.request.urlopen(f"{OLLAMA}/api/tags", timeout=3) as r:
            names = [m["name"] for m in json.load(r).get("models", [])]
        return any(n.startswith(MODEL.split(":")[0]) for n in names)
    except Exception:
        return False


def read_name(img):
    """選手名の画像（BGR）から名前を読む。読めなければ None"""
    big = cv2.resize(img, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    ok, buf = cv2.imencode(".png", big)
    body = json.dumps({"model": MODEL, "prompt": PROMPT, "stream": False,
                       "images": [base64.b64encode(buf.tobytes()).decode()],
                       "options": {"temperature": 0}}).encode()
    try:
        req = urllib.request.Request(f"{OLLAMA}/api/generate", body, {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=180) as r:
            text = json.load(r)["response"].strip()
    except Exception:
        return None
    text = text.splitlines()[0].strip().strip("「」\"'` 　") if text else ""
    # フォルダ名に使えない文字は除く
    text = "".join(ch for ch in text if ch not in '\\/:*?"<>|')
    return text or None
