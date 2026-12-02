"""fastpath: paths made from numpy arrays are the same paths Qt makes one point at a time."""

import math

import numpy as np
import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication

from qmdesk import fastpath


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def elements(p):
    return [(p.elementAt(i).type, round(p.elementAt(i).x, 6), round(p.elementAt(i).y, 6))
            for i in range(p.elementCount())]


def slow(parts, closed=False):
    p = QPainterPath()
    for part in parts:
        if len(part) < 2:
            continue
        p.moveTo(*part[0])
        for x, y in part[1:]:
            p.lineTo(x, y)
        if closed:
            p.lineTo(*part[0])
    return p


def flat(parts):
    xs, ys, starts = [], [], []
    for part in parts:
        starts.append(len(xs))
        xs += [x for x, _ in part]
        ys += [y for _, y in part]
    return xs, ys, starts


def test_same_path_as_one_point_at_a_time(app):
    parts = [[(0, 0), (10, 0), (10, 10)], [(20, 5), (25, 7.5)], [(1.5, -3), (2.25, 4), (9, 9), (0, 1)]]
    xs, ys, starts = flat(parts)
    assert elements(fastpath.path(xs, ys, starts)) == elements(slow(parts))
    assert elements(fastpath.path(xs, ys, starts, closed=True)) == elements(slow(parts, closed=True))
    mask = np.zeros(len(xs), dtype=bool)
    mask[starts] = True
    assert elements(fastpath.path(np.array(xs), np.array(ys), mask)) == elements(slow(parts))


def test_bad_points_and_tiny_parts_are_dropped_not_the_whole_path(app):
    parts = [[(0, 0), (5, 5)], [(math.nan, 1), (3, 3), (4, 4)], [(7, 7)], [(1, 1), (math.inf, 2)], [(8, 8), (9, 9)]]
    xs, ys, starts = flat(parts)
    got = elements(fastpath.path(xs, ys, starts))
    assert got == elements(slow([[(0, 0), (5, 5)], [(3, 3), (4, 4)], [(8, 8), (9, 9)]]))
    assert fastpath.path([], [], []).isEmpty()
    assert fastpath.path([math.nan], [1.0], [0]).isEmpty()
    assert fastpath.path([1.0], [1.0], [0]).isEmpty()


def test_fill_rule_and_drawing(app):
    p = fastpath.path([10, 50, 50, 10], [10, 10, 50, 50], [0], fill_rule=Qt.FillRule.WindingFill)
    assert p.fillRule() == Qt.FillRule.WindingFill
    image = QImage(64, 64, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor("black"))
    painter = QPainter(image)
    painter.fillPath(p, QColor("white"))
    painter.setPen(QPen(QColor("red"), 1))
    painter.drawRects(fastpath.rects([2], [2], [6], [6]))
    painter.end()
    assert QColor(image.pixel(30, 30)).name() == "#ffffff"
    assert QColor(image.pixel(5, 5)).name() == "#000000"
    assert QColor(image.pixel(2, 4)).red() > 200


def test_rects(app):
    got = fastpath.rects(np.array([1.0, 5.0]), [2.0, 6.0], [4.0, 9.5], [3.0, 7.0])
    assert got == [QRectF(1, 2, 3, 1), QRectF(5, 6, 4.5, 1)]
    assert fastpath.rects([], [], [], []) == []
