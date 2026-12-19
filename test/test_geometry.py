import pytest

from nextrpg import (
    ORIGIN,
    ZERO_SIZE,
    Anchor,
    Direction,
    Padding,
    Rect,
    Size,
    Vec2,
    clamp,
    ease_out,
    lerp,
    place,
    point_in_polygon,
    polygon_intersects_rect,
)


def test_vec2_arithmetic():
    a = Vec2(2, 3)
    assert a + Vec2(1, 1) == Vec2(3, 4)
    assert a - Vec2(1, 1) == Vec2(1, 2)
    assert a * 2 == Vec2(4, 6)
    assert 2 * a == Vec2(4, 6)
    assert a / 2 == Vec2(1, 1.5)
    assert -a == Vec2(-2, -3)
    assert a.moved(1, -1) == Vec2(3, 2)
    assert a.length == pytest.approx(13**0.5)
    assert ORIGIN == (0, 0)
    assert Vec2(3, 4).normalized() == Vec2(0.6, 0.8)


def test_vec2_size_add():
    assert Vec2(1, 2) + Size(3, 4) == Vec2(4, 6)
    assert Vec2(1, 2) - Size(3, 4) == Vec2(-2, -2)


def test_size_arithmetic():
    s = Size(10, 20)
    assert s + Size(1, 1) == Size(11, 21)
    assert s - Size(1, 1) == Size(9, 19)
    assert s * 2 == Size(20, 40)
    assert s / 2 == Size(5, 10)
    assert s.area == 200
    assert s.center == Vec2(5, 10)
    assert s.to_vec == Vec2(10, 20)
    assert ZERO_SIZE == (0, 0)


def test_rect_queries():
    r = Rect(10, 20, 100, 50)
    assert (r.left, r.top, r.right, r.bottom) == (10, 20, 110, 70)
    assert r.center == Vec2(60, 45)
    assert r.size == Size(100, 50)
    assert r.topleft == Vec2(10, 20)
    assert r.contains(Vec2(10, 20))
    assert r.contains(Vec2(110, 70))
    assert not r.contains(Vec2(111, 70))
    assert r.contains_rect(Rect(20, 30, 10, 10))
    assert not r.contains_rect(Rect(0, 30, 10, 10))
    assert r.intersects(Rect(100, 60, 20, 20))
    assert not r.intersects(Rect(110, 20, 10, 10))
    assert r.moved(Vec2(5, -5)) == Rect(15, 15, 100, 50)
    assert r.expanded(5) == Rect(5, 15, 110, 60)
    assert r.expanded(5, 10) == Rect(5, 10, 110, 70)
    assert r.intersection(Rect(100, 60, 20, 20)) == Rect(100, 60, 10, 10)
    assert r.intersection(Rect(0, 0, 5, 5)) is None
    assert Rect(0, 0, 50, 50).clamped_within(Rect(10, 10, 100, 100)) == Rect(
        10, 10, 50, 50
    )


def test_rect_construction_from_points():
    assert Rect.from_points(Vec2(10, 20), Vec2(0, 0)) == Rect(0, 0, 10, 20)


def test_anchor_points_and_offets():
    r = Rect(10, 20, 100, 50)
    assert Anchor.TOP_LEFT.point_in(r) == Vec2(10, 20)
    assert Anchor.CENTER.point_in(r) == Vec2(60, 45)
    assert Anchor.BOTTOM_RIGHT.point_in(r) == Vec2(110, 70)
    size = Size(20, 10)
    assert Anchor.CENTER.offset(size) == Vec2(-10, -5)
    assert Anchor.BOTTOM.offset(size) == Vec2(-10, -10)


def test_rect_from_anchor_and_place():
    size = Size(20, 10)
    rect = Rect.from_anchor(Anchor.BOTTOM, Vec2(50, 60), size)
    assert rect == Rect(40, 50, 20, 10)
    assert place(Vec2(50, 60), Anchor.BOTTOM, size) == rect


def test_direction_vectors_and_rows():
    assert Direction.DOWN.delta == Vec2(0, 1)
    assert Direction.UP.delta == Vec2(0, -1)
    assert Direction.LEFT.delta == Vec2(-1, 0)
    assert Direction.RIGHT.delta == Vec2(1, 0)
    # RPG Maker sprite sheet rows: down, left, right, up.
    assert [d.row for d in (Direction.DOWN, Direction.LEFT, Direction.RIGHT, Direction.UP)] == [0, 1, 2, 3]
    assert Direction.LEFT.opposite is Direction.RIGHT
    assert Direction.UP.opposite is Direction.DOWN
    assert Direction.towards(Vec2(0, 0), Vec2(10, 1)) is Direction.RIGHT
    assert Direction.towards(Vec2(0, 0), Vec2(1, 10)) is Direction.DOWN
    assert Direction.towards(Vec2(0, 0), Vec2(-1, -10)) is Direction.UP

    # 8-way facing: diagonal unit vectors keep the walking speed constant.
    diagonal = Direction.DOWN_RIGHT.delta
    assert diagonal.x > 0.707 and diagonal.y > 0.707
    assert abs(diagonal.length - 1.0) < 1e-9
    assert Direction.UP_LEFT.delta == Vec2(-diagonal.x, -diagonal.y)
    assert Direction.DOWN.is_diagonal is False
    assert Direction.UP_RIGHT.is_diagonal is True
    # Diagonals reuse the horizontal row of a 4-row RPG Maker sheet.
    assert Direction.DOWN_LEFT.row == Direction.LEFT.row
    assert Direction.UP_RIGHT.row == Direction.RIGHT.row
    assert Direction.UP_LEFT.opposite is Direction.DOWN_RIGHT
    assert Direction.DOWN_LEFT.opposite is Direction.UP_RIGHT

    assert Direction.from_delta(0, 0) is None
    assert Direction.from_delta(1, -1) is Direction.UP_RIGHT
    assert Direction.from_delta(-1, 1) is Direction.DOWN_LEFT
    assert Direction.from_delta(0, -5) is Direction.UP

    assert Direction.towards(Vec2(0, 0), Vec2(10, 9)) is Direction.DOWN_RIGHT
    assert Direction.towards(Vec2(0, 0), Vec2(-10, -9)) is Direction.UP_LEFT
    assert Direction.towards(Vec2(0, 0), Vec2(9, -10)) is Direction.UP_RIGHT
    assert Direction.towards(Vec2(0, 0), Vec2(0, 0)) is Direction.DOWN


def test_padding():
    p = Padding(top=1, right=2, bottom=3, left=4)
    assert p.horizontal == 6
    assert p.vertical == 4
    assert p.size == Size(6, 4)
    assert Padding() == Padding(0, 0, 0, 0)


def test_point_in_polygon_and_intersection():
    square = [Vec2(0, 0), Vec2(10, 0), Vec2(10, 10), Vec2(0, 10)]
    assert point_in_polygon(Vec2(5, 5), square)
    assert not point_in_polygon(Vec2(15, 5), square)
    assert polygon_intersects_rect(square, Rect(5, 5, 10, 10))
    assert not polygon_intersects_rect(square, Rect(20, 20, 5, 5))
    assert polygon_intersects_rect(square, Rect(-5, 3, 10, 4))
    # Rect fully inside polygon.
    assert polygon_intersects_rect(square, Rect(2, 2, 2, 2))


def test_math_helpers():
    assert clamp(5, 0, 3) == 3
    assert clamp(-1, 0, 3) == 0
    assert clamp(2, 0, 3) == 2
    assert lerp(10, 20, 0.25) == 12.5
    assert ease_out(0) == 0
    assert ease_out(1) == 1
    assert ease_out(0.5) > 0.5
