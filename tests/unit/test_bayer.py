"""Host-side development of raw sensor data (cameras/bayer.py)."""

from __future__ import annotations

import numpy as np
import pytest

from caelum.cameras.bayer import BAYER_PATTERNS, develop_bayer, develop_mono


def _scene(pattern: str, red: int, green: int, blue: int, size: int = 8) -> np.ndarray:
    values = {"R": red, "G": green, "B": blue}
    mosaic = np.zeros((size, size), dtype=np.uint16)
    for index, colour in enumerate(pattern):
        row, column = divmod(index, 2)
        mosaic[row::2, column::2] = values[colour]
    return mosaic


@pytest.mark.parametrize("pattern", BAYER_PATTERNS)
def test_each_cfa_pattern_puts_the_colours_in_the_right_channels(pattern):
    image = develop_bayer(_scene(pattern, 4095, 0, 0), pattern, 12)
    assert image.shape == (8, 8, 3) and image.dtype == np.uint8
    assert tuple(image[4, 4]) == (255, 0, 0)
    assert tuple(develop_bayer(_scene(pattern, 0, 0, 4095), pattern, 12)[4, 4]) == (0, 0, 255)
    assert tuple(develop_bayer(_scene(pattern, 0, 4095, 0), pattern, 12)[4, 4]) == (0, 255, 0)


def test_black_level_white_balance_and_the_srgb_curve():
    # Mid-grey scene sitting on a black level of 100.
    half = 100 + (4095 - 100) // 2
    image = develop_bayer(_scene("RGGB", half, half, half), "RGGB", 12, black_level=100)
    # Half of full scale, linear, is 188 in sRGB (187: the half is rounded down).
    assert tuple(int(v) for v in image[4, 4]) == (187, 187, 187)
    # The black level itself is black; below it stays black.
    assert not develop_bayer(_scene("RGGB", 100, 100, 60), "RGGB", 12, black_level=100).any()
    # Gains scale red and blue, clipping at white; green is the reference.
    image = develop_bayer(
        _scene("RGGB", half, half, half), "RGGB", 12, black_level=100, colour_gains=(2.0, 0.5)
    )
    red, green, blue = (int(v) for v in image[4, 4])
    assert (red, green) == (255, 187) and blue < green


def test_bit_depth_sets_the_white_level():
    assert tuple(develop_bayer(_scene("RGGB", 1023, 1023, 1023), "RGGB", 10)[4, 4]) == (255, 255, 255)
    assert tuple(develop_bayer(_scene("RGGB", 255, 255, 255).astype(np.uint8), "RGGB", 8)[4, 4]) == (255, 255, 255)
    # Values past the white level (never from a sensor) clip instead of failing.
    assert tuple(develop_bayer(_scene("RGGB", 9999, 9999, 9999), "RGGB", 12)[4, 4]) == (255, 255, 255)


def test_output_goes_into_the_given_buffer_when_it_fits():
    mosaic = _scene("GRBG", 3000, 2000, 1000)
    out = np.zeros((8, 8, 3), dtype=np.uint8)
    assert develop_bayer(mosaic, "GRBG", 12, out=out) is out
    np.testing.assert_array_equal(out, develop_bayer(mosaic, "GRBG", 12))
    wrong = np.zeros((4, 4, 3), dtype=np.uint8)
    assert develop_bayer(mosaic, "GRBG", 12, out=wrong) is not wrong
    assert not wrong.any()


def test_unknown_pattern_is_refused():
    with pytest.raises(ValueError, match="XYZW"):
        develop_bayer(np.zeros((4, 4), dtype=np.uint16), "XYZW", 12)


def test_mono_is_grey_in_all_channels():
    image = np.full((6, 4), 4095, dtype=np.uint16)
    image[0, 0] = 0
    out = np.zeros((6, 4, 3), dtype=np.uint8)
    rgb = develop_mono(image, 12, out=out)
    assert rgb is out
    assert tuple(rgb[3, 2]) == (255, 255, 255) and tuple(rgb[0, 0]) == (0, 0, 0)
