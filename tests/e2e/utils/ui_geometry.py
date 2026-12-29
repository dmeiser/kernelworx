"""Page-agnostic geometry and actionability assertions for the frontend proof suite.
# cspell:ignore unclickable enabledness

These helpers exist so the proof tests in ``tests/e2e/test_proof_*.py`` can
assert the *visual* half of "the control works" — the half that functional
smoke tests cannot see:

* two rendered elements must not overlap (the reported inventory-action and
  Show & Sell datetime-label collisions were invisible to tests that only
  checked ``is_visible()``/``inner_text()``);
* a control must be visible, enabled, inside the viewport, and **not covered**
  by another element at its own centre point (the "broken Write/Generate
  Invite controls" class: the button renders, but something else sits on top
  of it or it is disabled by dead state);
* the page must not overflow horizontally on a phone viewport (responsive
  navigation proof).

Nothing here knows about KernelWorx pages: every function takes Playwright
locators and viewport facts only, so the helpers stay reusable by any future
proof lane and cannot drift with production markup.

Failure messages embed the measured geometry (bounding boxes, the covering
element's tag/class) so a red test is self-explanatory evidence without a
second run.
"""

from __future__ import annotations

from dataclasses import dataclass

from playwright.sync_api import Locator, Page, expect

#: Sub-pixel slop allowed when comparing bounding boxes (MUI borders/shadows).
OVERLAP_TOLERANCE_PX: float = 1.0

#: Default per-element settle timeout for geometry waits.
DEFAULT_TIMEOUT_MS: int = 10_000


@dataclass(frozen=True)
class Box:
    """One rendered element's bounding box in viewport coordinates."""

    x: float
    y: float
    width: float
    height: float

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height

    def intersects(self, other: Box, tolerance: float = OVERLAP_TOLERANCE_PX) -> bool:
        """True when the two boxes share more than *tolerance* pixels on both axes."""
        overlap_x = min(self.right, other.right) - max(self.x, other.x)
        overlap_y = min(self.bottom, other.bottom) - max(self.y, other.y)
        return overlap_x > tolerance and overlap_y > tolerance

    def describe(self) -> str:
        return (
            f"x={self.x:.1f} y={self.y:.1f} w={self.width:.1f} h={self.height:.1f} "
            f"(right={self.right:.1f} bottom={self.bottom:.1f})"
        )


def bounding_box(locator: Locator, *, name: str, timeout: int = DEFAULT_TIMEOUT_MS) -> Box:
    """Return *locator*'s bounding box, failing loudly when it is not rendered.

    Args:
        locator: The element to measure.
        name: Human-readable name used in failure messages.
        timeout: Milliseconds to wait for the element to become visible.

    Returns:
        The element's :class:`Box` in viewport coordinates.
    """
    expect(locator).to_be_visible(timeout=timeout)
    box = locator.bounding_box()
    assert box is not None, f"'{name}' has no bounding box — it is not rendered"
    return Box(box["x"], box["y"], box["width"], box["height"])


def expect_no_overlap(
    first: Locator,
    second: Locator,
    *,
    name_first: str,
    name_second: str,
    tolerance: float = OVERLAP_TOLERANCE_PX,
    timeout: int = DEFAULT_TIMEOUT_MS,
) -> None:
    """Assert two rendered elements' bounding boxes do not intersect.

    Adjacent-but-touching edges (overlap of exactly ``tolerance`` px on an
    axis) are allowed; any real interpenetration fails with both boxes in the
    message.

    Args:
        first: Locator for the first element.
        second: Locator for the second element.
        name_first: Label for the first element in failure messages.
        name_second: Label for the second element in failure messages.
        tolerance: Pixels of allowed interpenetration on BOTH axes.
        timeout: Milliseconds to wait for each element to render.
    """
    box_a = bounding_box(first, name=name_first, timeout=timeout)
    box_b = bounding_box(second, name=name_second, timeout=timeout)
    assert not box_a.intersects(box_b, tolerance), (
        f"OVERLAP: '{name_first}' {box_a.describe()} intersects '{name_second}' "
        f"{box_b.describe()} (tolerance {tolerance}px)"
    )


def expect_no_pairwise_overlap(
    named: list[tuple[str, Locator]],
    *,
    tolerance: float = OVERLAP_TOLERANCE_PX,
    timeout: int = DEFAULT_TIMEOUT_MS,
) -> None:
    """Assert every pair in *named* has non-intersecting bounding boxes.

    Args:
        named: ``(label, locator)`` pairs; at least two entries.
        tolerance: Pixels of allowed interpenetration on BOTH axes.
        timeout: Milliseconds to wait for each element to render.
    """
    assert len(named) >= 2, "expect_no_pairwise_overlap needs at least two elements"
    boxes = [(label, bounding_box(locator, name=label, timeout=timeout)) for label, locator in named]
    for index_a in range(len(boxes)):
        for index_b in range(index_a + 1, len(boxes)):
            label_a, box_a = boxes[index_a]
            label_b, box_b = boxes[index_b]
            assert not box_a.intersects(box_b, tolerance), (
                f"OVERLAP: '{label_a}' {box_a.describe()} intersects '{label_b}' "
                f"{box_b.describe()} (tolerance {tolerance}px)"
            )


def _covering_element(page: Page, box: Box) -> str:
    """Describe the element rendered on top of the viewport point at *box*'s centre."""
    return page.evaluate(
        """([cx, cy]) => {
            const node = document.elementFromPoint(cx, cy);
            if (node === null) return 'null (point outside rendered content)';
            const tag = node.tagName.toLowerCase();
            const cls = typeof node.className === 'string' ? node.className.split(' ')[0] : '';
            return `${tag}${cls ? '.' + cls : ''}`;
        }""",
        [box.x + box.width / 2, box.y + box.height / 2],
    )


def expect_actionable(page: Page, locator: Locator, *, name: str, timeout: int = DEFAULT_TIMEOUT_MS) -> None:
    """Assert *locator* is a control a real user could actually operate.

    Checks, in order:

    1. visible and enabled (``to_be_visible`` / ``to_be_enabled``);
    2. a non-zero bounding box;
    3. after scrolling into view, the box lies inside the viewport;
    4. the element (or one of its descendants — e.g. an ``<svg>`` icon inside
       a MUI ``<button>``) is the topmost node at the element's centre point,
       i.e. nothing else covers it.

    Step 4 is the assertion functional smoke tests lack: a button that is
    visible and enabled but painted under an overlay, a sticky header, or a
    sibling that overflows onto it still "exists" for ``is_visible()`` while
    being unclickable for a human.

    Args:
        page: The page hosting *locator* (used for the hit-test and viewport).
        locator: The control to prove actionable.
        name: Human-readable name used in failure messages.
        timeout: Milliseconds to wait for visibility/enabledness.
    """
    expect(locator).to_be_visible(timeout=timeout)
    expect(locator).to_be_enabled(timeout=timeout)
    locator.scroll_into_view_if_needed(timeout=timeout)
    box = bounding_box(locator, name=name, timeout=timeout)
    assert box.width > 0 and box.height > 0, f"'{name}' renders with a zero-size box: {box.describe()}"

    viewport = page.viewport_size or {"width": 1280, "height": 720}
    assert box.x >= -OVERLAP_TOLERANCE_PX and box.y >= -OVERLAP_TOLERANCE_PX, (
        f"'{name}' renders outside the viewport at its top-left: {box.describe()} "
        f"(viewport {viewport['width']}x{viewport['height']})"
    )
    assert (
        box.right <= viewport["width"] + OVERLAP_TOLERANCE_PX
        and box.bottom <= viewport["height"] + OVERLAP_TOLERANCE_PX
    ), (
        f"'{name}' renders outside the viewport at its bottom-right: {box.describe()} "
        f"(viewport {viewport['width']}x{viewport['height']})"
    )

    # page.evaluate, NOT locator.evaluate: locator.evaluate hands the matched
    # element to the callback as its FIRST argument (the list below would be
    # the second), so the single destructured parameter would receive the
    # element instead of [el, cx, cy] and throw "object is not iterable".
    covers_itself = page.evaluate(
        """([el, cx, cy]) => {
            const node = document.elementFromPoint(cx, cy);
            return node !== null && (node === el || el.contains(node));
        }""",
        [locator.element_handle(), box.x + box.width / 2, box.y + box.height / 2],
    )
    if not covers_itself:
        covering = _covering_element(page, box)
        raise AssertionError(
            f"OBSCURED: '{name}' centre point is covered by '{covering}' — the control "
            f"renders but a user cannot click it. Box: {box.describe()}"
        )


def expect_no_horizontal_overflow(page: Page, *, name: str) -> None:
    """Assert the document does not scroll horizontally (phone-viewport proof).

    Args:
        page: The page to measure.
        name: Human-readable name used in failure messages.
    """
    metrics = page.evaluate(
        """() => {
            const el = document.documentElement;
            return {scrollWidth: el.scrollWidth, clientWidth: el.clientWidth};
        }"""
    )
    assert metrics["scrollWidth"] <= metrics["clientWidth"] + 1, (
        f"'{name}' overflows horizontally: scrollWidth={metrics['scrollWidth']} > "
        f"clientWidth={metrics['clientWidth']} — content is clipped or forces a sideways scroll"
    )
