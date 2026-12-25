"""手元のPCで動く日本語OCRモデル（Stockmark-OCR 0.8B、Apache 2.0）で、辞書にない選手名を読む

準備（最初の1回だけ。約3.4GBをダウンロードする）:
    pip install -r requirements.txt
    python -m analyzer.llm

準備ができていないときは available() が False になり、従来どおり人が names.py で登録する。
GPU版の PyTorch が入っていればGPUで、なければCPUで動く。
"""
import cv2
import numpy as np

MODEL = "Stockmark-OCR"
REPO = "stockmark/Stockmark-OCR"
REVISION = "194a4e22a6b495cdf47ebcaa21fe88f6039a5c58"   # 動作を確かめた版に固定
PROMPT = "STMK OCR"   # このモデルの決まった指示文。変えると精度が落ちる
# 画像の大きさは32の倍数にする。文字の高さとあわせて、実際の配信の165行で全行正しく読めた値
W, H, TEXT_H = 1024, 320, 120
_model = None


def _path():
    """ダウンロード済みのモデルの場所。無ければ例外"""
    from huggingface_hub import snapshot_download
    return snapshot_download(REPO, revision=REVISION, local_files_only=True)


def available():
    try:
        import torch, torchvision, transformers  # noqa: F401
        _path()
        return True
    except Exception:
        return False


def _load():
    global _model
    if _model is None:
        import torch
        from transformers import AutoModelForImageTextToText, AutoProcessor
        path = _path()
        gpu = torch.cuda.is_available()
        proc = AutoProcessor.from_pretrained(path)
        model = AutoModelForImageTextToText.from_pretrained(
            path, dtype=torch.bfloat16 if gpu else torch.float32).to("cuda" if gpu else "cpu").eval()
        _model = proc, model
    return _model


def _page(img):
    """白い文字の部分を切り出し、白地に黒文字の画像の中央に置く。(画像, 文字の範囲) を返す"""
    g = img.min(axis=2)
    ys, xs = np.nonzero(g > 150)
    if not len(xs):
        return None, None
    g = 255 - g[max(0, ys.min() - 3):ys.max() + 4, max(0, xs.min() - 5):xs.max() + 6]
    w = min(int(g.shape[1] * TEXT_H / g.shape[0]), W - 32)
    h = max(1, int(g.shape[0] * w / g.shape[1]))
    page = np.full((H, W), 255, np.uint8)
    y, x = (H - h) // 2, (W - w) // 2
    page[y:y + h, x:x + w] = cv2.resize(g, (w, h), interpolation=cv2.INTER_CUBIC)
    ys, xs = np.nonzero(page < 128)
    if not len(xs):
        return None, None
    box = [int(v) for v in (xs.min() * 1000 // W, ys.min() * 1000 // H, xs.max() * 1000 // W, ys.max() * 1000 // H)]
    return cv2.cvtColor(page, cv2.COLOR_GRAY2RGB), box


def read_name(img):
    """選手名の画像（BGR）から名前を読む。読めなければ None"""
    page, box = _page(img)
    if page is None:
        return None
    try:
        import torch
        from PIL import Image
        proc, model = _load()
        text = proc.apply_chat_template(
            [{"role": "user", "content": [{"type": "image"}, {"type": "text", "text": PROMPT}]}],
            add_generation_prompt=True, tokenize=False, enable_thinking=False)
        # 短い名前は「図」と判定されて文字が出ないことがあるので、出力の書き出しを「本文」に固定する
        text += '{"page": [{"class": "text", "bbox": %s, "contents": "' % box
        x = proc(text=[text], images=[Image.fromarray(page)], return_tensors="pt", do_resize=False).to(model.device)
        with torch.inference_mode():
            y = model.generate(**x, max_new_tokens=24, do_sample=False)
        out = proc.batch_decode(y[:, x["input_ids"].shape[1]:], skip_special_tokens=True)[0]
    except Exception as e:
        print(f"      （{MODEL} で読めませんでした: {e}）")
        return None
    # contents の終わりの " か、改行（\n）の手前までが名前
    text = out.split('"')[0].split("\\n")[0].strip().strip("「」'` 　")
    # フォルダ名に使えない文字は除く
    text = "".join(ch for ch in text if ch not in '\\/:*?"<>|\r\n\t')
    # 「???」（選手が未発表の枠）など、文字や数字を含まないものは名前ではない
    return text if any(ch.isalnum() for ch in text) else None


if __name__ == "__main__":
    from huggingface_hub import snapshot_download
    snapshot_download(REPO, revision=REVISION)
    print(f"{MODEL} の準備ができました" if available() else
          "ライブラリが足りません。pip install -r requirements.txt を実行してください")
