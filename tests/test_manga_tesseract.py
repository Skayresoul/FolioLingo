from io import BytesIO
from math import cos, radians, sin
import os
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont, ImageOps

from manga_translator import detect, tesseract as tess

def tsv(*pages):
    rows = []
    for idx, words in enumerate(pages, 1):
        rows.append(f"1\t{idx}\t0\t0\t0\t0\t0\t0\t200\t80\t-1\t")
        for num, word in enumerate(words, 1):
            rows.append(f"5\t{idx}\t1\t1\t1\t{num}\t0\t0\t80\t40\t91.25\t{word}")
    return "\r\r\n".join(rows)

class TesseractTests(unittest.TestCase):
    def setUp(self):
        self.image = Image.new("RGB", (640, 480), "white")
        self.lines = [
            dict(id=9, box=[20, 30, 420, 75], style="title", text="old"),
            dict(id=4, box=[480, 10, 538, 300], text=""),
            dict(id=8, box=[20, 120, 420, 165], text="bad hint"),
        ]

    def test_language_discovery_and_rejection(self):
        packs = "List of available languages (4):\neng\nrus\nosd\nequ\n"
        with patch.object(tess, "_command", return_value=["tess"]), \
                patch.object(tess, "_run", return_value=packs) as run:
            self.assertEqual(tess.available_languages(), ["eng", "rus"])
            for lang in ("eng+", "eng+jpn", "osd", "--help"):
                with self.assertRaises(ValueError):
                    tess.recognize_lines(self.image, self.lines, lang)
            self.assertTrue(all(c.args[0][-1] == "--list-langs" for c in run.call_args_list))
        with patch.object(tess, "_command", return_value=[]):
            self.assertEqual(tess.available_languages(), [])
            with self.assertRaises(RuntimeError):
                tess.recognize_lines(self.image, self.lines, "eng")

    def test_slanted_quad_keeps_source_coordinates_and_detector_box(self):

        points = [[220, 100], [260, 110], [200, 350], [160, 340]]
        image = Image.new("RGB", (400, 300), "white")
        with patch.object(detect, "_engine") as engine:
            engine.return_value.return_value = [(points, "THUMP", .76)], None
            line, = detect.detect_lines(image)
        self.assertEqual(line["id"], 1)
        self.assertEqual(line["box"], [80, 50, 131, 176])
        self.assertEqual(line["quad"], [[80, 170], [110, 50], [130, 55], [100, 175]])
        self.assertEqual(detect.group_lines([line])[0]["box"], line["box"])
        for bad in (points[:3], points[::-1], points[:3] + [points[2]],
                    [[5, 5], [25, 5], [25, 120], [5, 120]],
                    [[5, 5], [25, 5], [30, 120], [10, 120]],
                    [[5, 5], [85, 25], [105, 45], [25, 25]]):
            self.assertIsNone(detect._tilted_quad(bad))

    def test_angled_english_uses_single_line_psm_only_for_english(self):
        line = dict(id=1, text="THUMP", box=[80, 50, 131, 176], confidence=.72,
                    quad=[[80, 170], [110, 50], [130, 55], [100, 175]])
        modes = []

        def responses(args, data=b""):
            if args[-1] == "--list-langs":
                return "eng\njpn\n"
            modes.append(args[args.index("--psm") + 1])
            return tsv(["%"])

        with patch.object(tess, "_command", return_value=["tess"]), \
                patch.object(tess, "_run", side_effect=responses):
            for word in ("THUMP", "WHA-…"):
                source = dict(line, text=word)

                self.assertEqual(tess.recognize_lines(self.image, [source], "eng"), [source])
            self.assertEqual(tess.recognize_lines(self.image, [line], "jpn+eng")[0]["text"], "%")
            self.assertEqual(tess.recognize_lines(self.image, self.lines[1:2], "eng")[0]["text"], "%")
            other = [dict(line, text="こんにちは")]
            self.assertEqual(tess.refine_capitals(self.image, other), other)
        self.assertEqual(modes, ["7", "7", "5", "5"])

    def test_local_english_deskews_both_slopes_before_recognition(self):
        if "eng" not in tess.available_languages():
            self.skipTest("No local Tesseract English pack")
        try:
            font = ImageFont.truetype("arialbi.ttf", 44)
        except OSError:
            self.skipTest("Arial Bold Italic unavailable")
        page = Image.new("RGB", (480, 480), "#4285a3")
        draw = ImageDraw.Draw(page)
        draw.text((240, 240), "THUMP", anchor="mm", font=font, stroke_width=4,
                  fill="black", stroke_fill="white")
        x, y, r, b = draw.textbbox((240, 240), "THUMP", anchor="mm", font=font, stroke_width=6)
        for angle in (28, -75, 75):
            image = page.rotate(angle, Image.Resampling.BICUBIC)
            c, s = cos(radians(angle)), sin(radians(angle))
            points = [[480 + 2 * (c * (i-240) + s * (j-240)),
                       480 + 2 * (c * (j-240) - s * (i-240))]
                      for i, j in [(x, y), (r, y), (r, b), (x, b)]]
            with patch.object(detect, "_engine") as engine:
                engine.return_value.return_value = [(points, "dwa", .17)], None
                lines = detect.detect_lines(image)
            out, = tess.refine_capitals(image, lines)
            self.assertEqual(out["text"], "THUMP", angle)
            self.assertEqual(out["box"], lines[0]["box"])

    def test_data_path_is_process_local(self):
        with TemporaryDirectory() as d, patch.object(tess, "_PROJECT_DATA", Path(d)), \
                patch.object(tess.shutil, "which", return_value="tess"), \
                patch.dict(os.environ, {"TESSDATA_PREFIX": ""}):
            self.assertEqual(tess._command(), ["tess"])
            Path(d, "eng.traineddata").touch()
            self.assertEqual(tess._command(), ["tess", "--tessdata-dir", d])
            os.environ["TESSDATA_PREFIX"] = "custom"
            self.assertEqual(tess._command(), ["tess"])

    def test_mixed_orientation_metadata_and_blank_page(self):
        def fake(args, data=b""):
            if args[-1] == "--list-langs":
                return "jpn\njpn_vert\neng\n"
            self.assertEqual(args[1:3], ["stdin", "stdout"])
            with Image.open(BytesIO(data)) as frames:
                if args[args.index("--psm") + 1] == "5":
                    self.assertEqual(args[args.index("-l") + 1], "jpn_vert+eng")
                    self.assertEqual(frames.n_frames, 1)
                    return tsv(["お", "はよう"])
                self.assertEqual(args[args.index("-l") + 1], "jpn+eng")
                self.assertEqual(frames.n_frames, 2)
                return tsv(["LAST", "TRAIN"], [])

        with patch.object(tess, "_command", return_value=["tess"]), \
                patch.object(tess, "_run", side_effect=fake):
            out = tess.recognize_lines(self.image, self.lines, "jpn+eng")
        self.assertEqual([a["id"] for a in out], [9, 4, 8])
        self.assertEqual([a["text"] for a in out], ["LAST TRAIN", "おはよう", ""])
        self.assertEqual([a["confidence"] for a in out], [0.9125, 0.9125, 0])
        self.assertEqual(out[0]["style"], "title")
        self.assertEqual(self.lines[0]["text"], "old")

    def test_fail_closed_on_partial_recognition_or_missing_packs(self):
        with self.assertRaises(RuntimeError):
            list(tess._parse(tsv(["partial"]), 2))
        result = CompletedProcess(["tess"], 0, b"", b"Failed loading language 'rus'")
        with patch.object(tess.subprocess, "run", return_value=result):
            with self.assertRaises(RuntimeError):
                tess._run(["tess"])

    def test_installed_engine_reads_piped_tiff(self):
        if "eng" not in tess.available_languages():
            self.skipTest("No local Tesseract English pack")
        draw = ImageDraw.Draw(self.image)
        font = ImageFont.load_default(size=38)
        draw.text((32, 30), "LAST TRAIN", font=font, fill="black")
        draw.text((32, 120), "WEST ROAD", font=font, fill="black")
        first, second = tess.recognize_lines(self.image, self.lines[::2], "eng")
        self.assertEqual(first["text"], "LAST TRAIN")
        self.assertEqual(second["text"], "WEST ROAD")

    def test_auto_refinement_does_not_require_a_pack_or_replace_other_scripts(self):
        page = [dict(id=2, text="帰ります", confidence=.8, box=[10, 10, 60, 34])]
        with patch.object(tess, "_command", return_value=[]) as probe:
            self.assertEqual(tess.refine_capitals(self.image, page), page)
            probe.assert_not_called()
            page.append(dict(id=3, text="LASTTRAIN", confidence=.75, box=[10, 90, 120, 114]))
            self.assertEqual(tess.refine_capitals(self.image, page), page)
            probe.assert_called_once()

    def test_small_antialiased_dialogue_in_both_polarities(self):
        if "eng" not in tess.available_languages():
            self.skipTest("No local Tesseract English pack")
        font = ImageFont.load_default(size=10)
        page = Image.new("L", (140, 60), "white")
        draw = ImageDraw.Draw(page)
        lines = []
        captions = ["THIS MORNING", "SEE YOU!"]
        for i, caption in enumerate(captions):
            pos = (10, 10 + i * 30)
            draw.text(pos, caption, font=font, fill="black")
            x, y, r, b = draw.textbbox(pos, caption, font=font)
            lines.append(dict(id=i, text=caption.replace(" ", ""), confidence=.8,
                              box=[x-2, y-2, r+2, b+2]))
        for image in (page, ImageOps.invert(page)):
            result = tess.recognize_lines(image, lines, "eng")
            self.assertEqual([line["text"] for line in result], captions)

    def test_outline_background_between_words_is_not_a_vertical_letter(self):
        tile = Image.new("L", (144, 40), "white")
        draw = ImageDraw.Draw(tile)
        for x in (4, 28, 88, 112):
            draw.rectangle((x, 4, x+19, 35), fill=0)
        draw.line((51, 0, 85, 0), fill=0)
        draw.line((68, 0, 68, 39), fill=0)
        draw.line((51, 39, 85, 39), fill=0)
        draw.rectangle((136, 0, 140, 39), fill=0)
        for image in (tile, ImageOps.invert(tile)):
            cleaned = tess._lettering(image)
            self.assertEqual(cleaned.getpixel((68, 20)), 255)
            self.assertEqual(cleaned.getpixel((138, 20)), 0)
            self.assertEqual(cleaned.getpixel((95, 20)), 0)

    def test_english_recheck_keeps_names_sounds_and_reliable_readings(self):
        tile = self.image.convert("L")
        for hint, confidence, reading, score in (
            ("AH", .36, "", 0), ("LI", .58, "L}", .28), ("KUN!", .59, "KUN~", .88),
            ("UNDER-", .76, "UNVER-", .77), ("BEEN IN", .77, "SEEN IN", .80),
            ("STAND.", .81, "STAND.", .58), ("I NEED HELP", .77, "I", .94),
            ("HEY!", .86, "H E Y!", .74), ("", 0, "v]", .58), ("", 0, "\\", .78),
        ):
            for refine in (False, True):
                with self.subTest(hint=hint, reading=reading, refine=refine):
                    line = dict(text=hint, confidence=confidence)
                    self.assertEqual(tess._english_reading(line, tile, reading, score, True, refine),
                                     (hint, confidence))

    def test_english_spacing_and_stronger_corrections_survive_recheck(self):
        tile = self.image.convert("L")
        for hint, confidence, reading, score, expected in (
            ("YOU WERESO", .84, "YOU WERE SO", .79, "YOU WERE SO"),
            ("ITWASME", .89, "IT WAS ME", .92, "IT WAS ME"),
            ("OHMY!", .89, "OH, MY!", .78, "OH, MY!"),
            ("I WAS.", .70, "1 WAS.", .79, "I WAS."),
            ("T R A I N", .72, "TRAIN", .89, "TRAIN"),
            ("SEEN IN", .65, "BEEN IN", .96, "BEEN IN"),
            ("", 0, "OH!", .87, "OH!"),
        ):
            for refine in (False, True):
                with self.subTest(hint=hint, reading=reading, refine=refine):
                    result, _ = tess._english_reading(dict(text=hint, confidence=confidence), tile,
                                                      reading, score, True, refine)
                    self.assertEqual(result, expected)

    def test_disagreeing_weak_repetitions_are_rejected_but_sound_effects_remain(self):
        lines = [
            dict(id=1, box=[20, 20, 420, 60], text="NNNNMNNN", confidence=.14),
            dict(id=2, box=[20, 90, 340, 130], text="BRRRRR!", confidence=.22),
            dict(id=3, box=[20, 160, 320, 200], text="ZZZZZZ", confidence=.92),
        ]

        def responses(args, data=b""):
            if args[-1] == "--list-langs":
                return "eng\n"
            return tsv(["F/666666Z"], ["BRRRRR!"], ["888888"]).replace("91.25", "8.5")

        with patch.object(tess, "_command", return_value=["tess"]), \
                patch.object(tess, "_run", side_effect=responses):
            for result in (tess.recognize_lines(self.image, lines, "eng"),
                           tess.refine_capitals(self.image, lines)):
                self.assertEqual([item["text"] for item in result], ["", "BRRRRR!", "ZZZZZZ"])

    def test_outlined_italic_capitals_short_reply_and_ellipsis(self):
        if "eng" not in tess.available_languages():
            self.skipTest("No local Tesseract English pack")
        try:
            font = ImageFont.truetype("arialbi.ttf", 30)
        except OSError:
            self.skipTest("Arial Bold Italic unavailable")
        captions = ["I THOUGHT", "THE LAST", "NO!", "..."]
        hints = ["ITHOUGHT", "THELAST", "No!", ""]
        for bg, ink, outline in [((157, 142, 140), "black", "white"),
                                 ((102, 96, 86), "white", "black")]:
            image = Image.new("RGB", (480, 280), bg)
            draw = ImageDraw.Draw(image)
            lines = []
            for i, (caption, hint) in enumerate(zip(captions, hints)):
                pos = (240, 40 + i * 60)
                draw.text(pos, caption, font=font, fill=ink, stroke_fill=outline,
                          stroke_width=3, anchor="mm")
                box = draw.textbbox(pos, caption, font=font, stroke_width=6, anchor="mm")
                lines.append(dict(id=i+1, text=hint, box=list(box), confidence=.74 if hint else 0))
            readings = tess.recognize_lines(image, lines, "eng")
            self.assertEqual([r["text"] for r in readings], captions)
            self.assertEqual(tess.refine_capitals(image, lines), readings)

if __name__ == "__main__":
    unittest.main()
