import unittest
from importlib.util import find_spec
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

from manga_translator import detect

def line(index, box, text="", score=0.8):
    return {"id": index, "box": box, "text": text, "confidence": score}

def row(x, y, w, h, hint, score):
    return [[(x, y), (x+w-1, y), (x+w-1, y+h-1), (x, y+h-1)], hint, score]

class DetectionTests(unittest.TestCase):
    def test_half_open_coordinates_filtering_and_stable_ids(self):

        rows = [
            row(500, 400, 100, 120, "", 0.0),
            row(202, 104, 198, 48, "miss", 0.3),
            row(200, 100, 200, 50, "hello", "0.97"),
            row(1, 1, 2, 2, "", 0.25),
            row(0, 10, 20, 20, "invalid", "nan"),
        ]
        image = Image.new("RGBA", (400, 300))
        with patch.object(detect, "_engine") as engine:
            engine.return_value.return_value = rows, None
            self.assertEqual(detect.detect_lines(image), [
                line(1, [100, 50, 200, 75], "hello", 0.97),
                line(2, [250, 200, 300, 260], "", 0.0),
            ])
            self.assertEqual(engine.return_value.call_args.args[0][0, 0].tolist(), [255] * 3)

    def test_strip_seam_prefers_uncropped_detection(self):
        image = Image.new("L", (768, 3000), 255)
        with patch.object(detect, "_engine") as engine:

            engine.return_value.side_effect = [
                ([row(50, 1760, 240, 32, "cut", 0.99)], None),
                ([row(50, 552, 240, 60, "complete", 0.75)], None),
            ]
            self.assertEqual(detect.detect_lines(image), [
                line(1, [50, 1760, 290, 1820], "complete", 0.75)
            ])

    def test_blank_and_small_inputs(self):
        with patch.object(detect, "_engine") as engine:
            engine.return_value.return_value = None, None
            self.assertEqual(detect.detect_lines(Image.new("RGB", (900, 600))), [])
            self.assertEqual(detect.detect_lines(Image.new("L", (1, 1))), [])
            self.assertEqual(engine.call_count, 1)

    @unittest.skipUnless(find_spec("rapidocr_onnxruntime"), "RapidOCR not installed")
    def test_failed_init_restores_local_factory(self):
        from rapidocr_onnxruntime import utils

        factory = getattr(utils, "SessionOptions", None)
        with patch("rapidocr_onnxruntime.RapidOCR", side_effect=RuntimeError("setup")) as init:
            with self.assertRaisesRegex(RuntimeError, "setup"):
                detect._engine.__wrapped__()
            self.assertFalse(init.call_args.kwargs["use_angle_cls"])
        self.assertIs(getattr(utils, "SessionOptions", None), factory)

    @unittest.skipUnless(find_spec("rapidocr_onnxruntime"), "RapidOCR not installed")
    def test_local_rapidocr_on_typeset_text(self):
        from rapidocr_onnxruntime import utils

        factory = getattr(utils, "SessionOptions", None)
        image = Image.new("RGB", (700, 440), "white")
        draw = ImageDraw.Draw(image)
        draw.ellipse((90, 40, 610, 400), outline="black", width=4)
        draw.text((205, 190), "LAST TRAIN", font=ImageFont.load_default(size=48), fill="black")
        result = detect.detect_lines(image)
        self.assertIs(getattr(utils, "SessionOptions", None), factory)
        self.assertTrue(any(x < 250 and y < 215 < b and r > 390
                            for x, y, r, b in (a["box"] for a in result)), result)

class GroupingTests(unittest.TestCase):
    def test_narrow_negative_suffix_stays_in_its_sentence(self):
        lines = [
            line(1, [50, 20, 190, 42], "WAIT"),
            line(2, [194, 22, 204, 41], "!"),
            line(3, [80, 45, 160, 67], "I CAN"),
            line(4, [165, 47, 177, 66], "’T"),
        ]
        for direction in ("ltr", "rtl"):
            group, = detect.group_lines(lines, direction)
            self.assertEqual(group["source"], "WAIT! I CAN’T")
            self.assertEqual(group["ids"], [1, 2, 3, 4])
        self.assertEqual(detect._join_text(["I", "'M", "SURE", "!", "?"]), "I'M SURE!?")
        self.assertEqual(detect._join_text(["We", "wo", "n’t."]), "We won’t.")
        self.assertEqual(detect._join_text(["本当", "?!", "はい"]), "本当？！はい")

    def test_wrap_preserves_visible_hyphens_and_drops_only_soft_hyphens(self):
        for start, end, expected in [
            ("WELL-", "KNOWN", "WELL-KNOWN"), ("KO-", "SAN!", "KO-SAN!"),
            ("W-", "WAIT!", "W-WAIT!"), ("UNDER\u00ad", "STAND?", "UNDERSTAND?"),
            ("TAKE —", "THIS!", "TAKE — THIS!"), ("OR -", "MAYBE", "OR - MAYBE"),
        ]:
            lines = [line(1, [30, 10, 110, 30], start), line(2, [30, 34, 110, 54], end)]
            group, = detect.group_lines(lines)
            self.assertEqual(group["source"], expected)
        same_row = [line(1, [30, 10, 110, 30], "LEFT-"), line(2, [115, 10, 166, 30], "AND")]
        self.assertEqual(detect.group_lines(same_row)[0]["source"], "LEFT- AND")

    def test_neighboring_captions_keep_their_own_lines(self):
        def stack(start, center, top, widths):
            return [
                line(start + i, [center - w // 2, top + i * 21,
                                 center + w // 2, top + i * 21 + 24], f"Row{i}")
                for i, w in enumerate(widths)
            ]

        # The last line of the upper caption nearly touches the start of the next.
        upper = stack(1, 164, 10, [68, 88, 78, 72, 96])
        lower = stack(6, 80, 101, [56, 72, 60, 78])
        # Here the longest lines meet in the middle. OCR padding overlaps slightly.
        left = stack(1, 80, 28, [52, 80, 96, 82, 54])
        right = stack(6, 160, 10, [58, 70, 56])
        for direction in ("rtl", "ltr"):
            groups = detect.group_lines(lower + upper, direction)
            self.assertEqual([g["ids"] for g in groups], [[1, 2, 3, 4, 5], [6, 7, 8, 9]])
            groups = detect.group_lines(left + right, direction)
            expected = [[1, 2, 3, 4, 5], [6, 7, 8]]
            self.assertEqual([g["ids"] for g in groups], expected if direction == "ltr" else expected[::-1])

    def test_repeated_word_gaps_do_not_make_two_captions(self):
        lines = []
        for i, (first, second) in enumerate([("Two", "birds"), ("fly", "over"), ("the", "park")]):
            y = 20 + 24 * i
            lines.extend([line(2 * i, [10, y, 70, y + 22], first),
                          line(2 * i + 1, [78, y, 138, y + 22], second)])
        group, = detect.group_lines(lines)
        self.assertEqual(group["source"], "Two birds fly over the park")
        lines.append(line(6, [10, 92, 70, 114], "today."))
        group, = detect.group_lines(lines)
        self.assertEqual(group["source"], "Two birds fly over the park today.")

    def test_centered_caption_and_narrow_pronoun_keep_reading_order(self):
        page = [
            line(1, [60, 10, 180, 30], "WAIT,"),
            line(2, [70, 49, 76, 69], "I"),
            line(3, [89, 49, 170, 69], "THOUGHT"),
            line(4, [62, 88, 178, 108], "WE WON!"),
            line(5, [62, 160, 178, 180], "REALLY?"),
        ]
        groups = detect.group_lines(page)
        self.assertEqual([g["source"] for g in groups], ["WAIT, I THOUGHT WE WON!", "REALLY?"])
        self.assertEqual(groups[0]["ids"], [1, 2, 3, 4])

    def test_manga_page_order_does_not_reverse_english_words(self):
        page = [
            line(4, [302, 52, 395, 74], "ME!", 0.7),
            line(2, [352, 24, 402, 46], "FOR"),
            line(1, [298, 24, 344, 46], "WAIT"),
            line(3, [50, 18, 175, 41], "HI"),
            line(5, [48, 103, 180, 126], "LATER"),
        ]
        groups = detect.group_lines(page)
        self.assertEqual([a["ids"] for a in groups], [[1, 2, 4], [3], [5]])
        self.assertEqual(groups[0]["box"], [298, 24, 402, 74])
        self.assertEqual(groups[0]["source"], "WAIT FOR ME!")
        self.assertAlmostEqual(groups[0]["confidence"], 0.7667)
        self.assertEqual([a["ids"] for a in detect.group_lines(page, "ltr")],
                         [[3], [1, 2, 4], [5]])

    def test_japanese_columns_and_nearby_horizontal_caption(self):
        page = [
            line(1, [32, 20, 63, 175], "", 0),
            line(2, [76, 22, 108, 181], "今日は"),
            line(3, [28, 185, 111, 214], "Caption"),
        ]
        self.assertEqual([a["ids"] for a in detect.group_lines(page)], [[2, 1], [3]])
        self.assertEqual([a["ids"] for a in detect.group_lines(page, "ltr")], [[1, 2], [3]])
        page[0]["text"] = "晴れ"
        self.assertEqual(detect.group_lines(page)[0]["source"], "今日は晴れ")

    def test_arabic_fragments_keep_logical_order(self):
        page = [line(1, [5, 4, 74, 34], "العالم"), line(2, [86, 5, 153, 35], "مرحبا")]
        self.assertEqual(detect.group_lines(page, "ltr")[0]["source"], "مرحبا العالم")

    def test_empty_and_invalid(self):
        self.assertEqual(detect.group_lines([]), [])
        with self.assertRaises(ValueError):
            detect.group_lines([], "wrong")

if __name__ == "__main__":
    unittest.main()
