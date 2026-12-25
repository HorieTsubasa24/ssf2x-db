"""OpenCV は Windows で日本語を含むパスを読めないため、バイト列経由で読み書きする"""
import cv2
import numpy as np


def imread(path, flags=cv2.IMREAD_COLOR):
    return cv2.imdecode(np.fromfile(str(path), np.uint8), flags)


def imwrite(path, img):
    ok, buf = cv2.imencode(str(path)[str(path).rfind("."):], img)
    buf.tofile(str(path))
    return ok
