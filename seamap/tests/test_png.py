"""Reading a tile's transparency (seamap/png.py): each filter a PNG may use, checked against rows filtered here."""
import random

from django.test import SimpleTestCase

from seamap import png

from .service import picture

SIDE = 8


def filtered(pixels, kinds):
    """The rows of `pixels` (SIDE x SIDE x 4 numbers) as a PNG stores them, each through the filter `kinds` names."""
    raw, above = b'', [0] * (SIDE * 4)
    for row, kind in zip(pixels, kinds):
        line = [part for pixel in row for part in pixel]
        out = []
        for at, value in enumerate(line):
            left, up, corner = (line[at - 4] if at > 3 else 0), above[at], (above[at - 4] if at > 3 else 0)
            guess = left + up - corner
            paeth = next(each for each in (left, up, corner)
                         if abs(guess - each) == min(abs(guess - left), abs(guess - up), abs(guess - corner)))
            out.append((value - (0, left, up, (left + up) // 2, paeth)[kind]) % 256)
        raw, above = raw + bytes([kind, *out]), line
    return raw


class AlphaTests(SimpleTestCase):
    def test_every_filter_gives_the_picture_back(self):
        near = random.Random(3)
        for kinds in ([0] * 8, [1] * 8, [2] * 8, [3] * 8, [4] * 8, [4, 3, 2, 1, 0, 4, 3, 2]):
            pixels = [[[near.randrange(256) for _part in range(4)] for _x in range(SIDE)] for _y in range(SIDE)]
            with self.subTest(kinds=kinds):
                self.assertEqual(png.alpha(picture(filtered(pixels, kinds), SIDE), SIDE),
                                 bytes(pixel[3] for row in pixels for pixel in row))

    def test_anything_else_is_refused(self):
        whole = picture(filtered([[[0] * 4] * SIDE] * SIDE, [0] * 8), SIDE)
        for body in (b'', b'<html>', whole[:40], whole[:-30], picture(b'\x07' + bytes(SIDE * 4) * SIDE + bytes(SIDE - 1), SIDE),
                     picture(b'', SIDE), whole.replace(b'\x08\x06', b'\x08\x02', 1)):
            with self.subTest(body=body[:20]), self.assertRaises(ValueError):
                png.alpha(body, SIDE)
        with self.assertRaises(ValueError):
            png.alpha(whole, 256)
