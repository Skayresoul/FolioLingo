"""Rebuild the small script prior on Windows from synthetic random lines."""
import os
from pathlib import Path
from random import Random
import sys

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from manga_translator.script_scan import SCRIPTS, WEIGHTS, features

WEST = "calibri.ttf comic.ttf comicbd.ttf segoeui.ttf segoeuib.ttf verdana.ttf times.ttf timesbd.ttf tahoma.ttf trebuc.ttf cour.ttf impact.ttf"
EAST = "Deng.ttf simhei.ttf simsun.ttc msyhbd.ttc msjhl.ttc YuGothR.ttc msgothic.ttc"
SAMPLES = {
    "latin": (WEST, "aeeiouhlrpstnmwcydgfvxjbzkq"),
    "cyrillic": (WEST, "ааееоиубвгджзйклмнпрстфхцчшщыьэюяії"),
    "han": (EAST, "".join(map(chr, range(0x4e00, 0x92ff)))),
    "kana": (EAST, "".join(map(chr, range(0x3042, 0x3094))) + "会社私本時間今何思気外人日分生来話"),
    "hangul": ("malgunbd.ttf malgunsl.ttf", "".join(map(chr, range(0xac00, 0xd7a4)))),
    "arabic": ("tahoma.ttf tahomabd.ttf segoeui.ttf", "ابتثجحخدذرزسشصضطظعغفقكلمنهوي"),
    "hebrew": ("tahoma.ttf tahomabd.ttf segoeui.ttf", "אבגדהוזחטיכלמנסעפצקרשת"),
    "thai": ("tahoma.ttf tahomabd.ttf LeelawUI.ttf", "กขคงจฉชดตถนบปผพฝมยรลวสหอเไาทำ"),
    "devanagari": ("Nirmala.ttc", "अआइईउएकखगघचछजझटठडढणतथदधनपफबभमयरलवशसह"),
}


def examples(rng, script, count=420):
    faces, chars = SAMPLES[script]
    folder = Path(os.environ["WINDIR"]) / "Fonts"
    fonts = [ImageFont.truetype(str(folder / f), n)
             for f in faces.split() if (folder / f).is_file() for n in (25, 40, 52)]
    if not fonts:
        raise ValueError(script)
    for _ in range(count):
        font = rng.choice(fonts)
        line = "".join(rng.choice(chars) if rng.random() > .11 else " "
                       for _ in range(rng.randint(5, 23))).strip()
        if script in ("latin", "cyrillic") and rng.random() < .45:
            line = line.upper()
        if rng.random() < .4:
            line += rng.choice("!?.")
        im = Image.new("L", (1500, 110), 255)
        ImageDraw.Draw(im).text((4, 5), line, font=font, fill=0)
        pixels = np.array(im)
        if rng.random() < .22:
            pixels = cv2.GaussianBlur(pixels, (3, 3), .9)
        row = features(pixels)
        if row is not None:
            yield row


def train():
    rng = Random(835)
    data = [(row, i) for i, script in enumerate(SCRIPTS) for row in examples(rng, script)]
    x = np.stack([row for row, _ in data])
    y = np.eye(len(SCRIPTS))[[i for _, i in data]]
    mean, std = x.mean(axis=0), x.std(axis=0).clip(min=.002)
    x = np.column_stack(((x - mean) / std, np.ones(len(x))))
    w = np.zeros((x.shape[1], y.shape[1]))
    for _ in range(800):
        logits = x @ w
        p = np.exp(logits - logits.max(axis=1, keepdims=True))
        p /= p.sum(axis=1, keepdims=True)
        w -= .35 * (x.T @ (p - y) / len(x) + .0004 * w)
    coef = w[:-1] / std[:, None]
    np.savez_compressed(WEIGHTS, coef=coef, bias=w[-1] - mean @ coef)
    print("Training lines", len(x), "accuracy", np.mean((x @ w).argmax(1) == y.argmax(1)))


if __name__ == "__main__":
    train()
