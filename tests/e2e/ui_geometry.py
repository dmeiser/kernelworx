# cspell:ignore kw tablist testid
from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from playwright.sync_api import Locator, Page

INTERACTIVE_CONTROLS_SELECTOR = (
    'button, a[href], input:not([type="hidden"]), select, textarea, [role="tab"], [role="switch"]'
)


def _format_rect(rect: dict[str, float]) -> str:
    return (
        f"x={rect.get('x', 0):.1f}, y={rect.get('y', 0):.1f}, "
        f"w={rect.get('width', 0):.1f}, h={rect.get('height', 0):.1f}, "
        f"right={rect.get('right', 0):.1f}, bottom={rect.get('bottom', 0):.1f}"
    )


def assert_no_horizontal_overflow(page: Page, label: str, *, tolerance_px: float = 2.0) -> None:
    info: dict[str, Any] = page.evaluate(
        """(tol) => {
            const doc = document.documentElement;
            const vw = window.innerWidth;
            const overflowPx = doc.scrollWidth - vw;
            const offenders = [];
            const clipBox = (el) => {
                let box = { left: -1e9, right: 1e9 };
                let cur = el.parentElement;
                while (cur && cur !== document.body) {
                    const cs = getComputedStyle(cur);
                    if (/(auto|scroll|hidden|clip|overlay)/.test(cs.overflowX + ' ' + cs.overflowY)) {
                        const r = cur.getBoundingClientRect();
                        const left = r.left + cur.clientLeft;
                        box.left = Math.max(box.left, left);
                        box.right = Math.min(box.right, left + cur.clientWidth);
                    }
                    cur = cur.parentElement;
                }
                return box;
            };
            for (const el of Array.from(document.body.querySelectorAll('*'))) {
                const cs = getComputedStyle(el);
                if (cs.display === 'none' || cs.visibility === 'hidden') continue;
                const r = el.getBoundingClientRect();
                if (r.width <= 0 || r.height <= 0) continue;
                const clip = clipBox(el);
                const visibleLeft = Math.max(r.left, clip.left);
                const visibleRight = Math.min(r.right, clip.right);
                if (visibleRight - visibleLeft <= 0) continue;
                const exceedsRight = visibleRight > vw + tol;
                const exceedsLeft = visibleLeft < -tol;
                if (!exceedsRight && !exceedsLeft) continue;
                offenders.push({
                    tag: el.tagName.toLowerCase(),
                    id: el.id || '',
                    testId: el.getAttribute('data-testid') || '',
                    cls: typeof el.className === 'string' ? el.className.slice(0, 80) : '',
                    text: (el.innerText || '').trim().slice(0, 60),
                    rect: { x: r.x, y: r.y, width: r.width, height: r.height, right: r.right, bottom: r.bottom },
                });
                if (offenders.length >= 15) break;
            }
            return { viewportWidth: vw, scrollWidth: doc.scrollWidth, overflowPx, offenders };
        }""",
        tolerance_px,
    )
    viewport_w = float(info["viewportWidth"])
    scroll_w = float(info["scrollWidth"])
    if scroll_w <= viewport_w + tolerance_px:
        return
    lines = [
        f"Horizontal overflow on {label}: scrollWidth={scroll_w:.1f} > viewport={viewport_w:.1f} "
        f"+ tolerance={tolerance_px:.1f} (excess {scroll_w - viewport_w:.1f}px)",
    ]
    for item in info.get("offenders", []):
        lines.append(
            f"  <{item['tag']}> id={item['id']!r} testid={item['testId']!r} class={item['cls']!r} "
            f"text={item['text']!r} rect=[{_format_rect(item['rect'])}]"
        )
    raise AssertionError("\n".join(lines))


def assert_elements_do_not_overlap(
    page: Page,
    root_selector: str,
    label: str,
    *,
    tolerance_px: float = 1.0,
) -> None:
    result: dict[str, Any] = page.evaluate(
        """({ selector, rootSelector, tol }) => {
            const root = document.querySelector(rootSelector);
            if (!root) return { missingRoot: true, checkedCount: 0, totalPairs: 0, pairs: [] };
            const isShown = (el) => {
                let cur = el;
                while (cur && cur.nodeType === 1) {
                    const cs = getComputedStyle(cur);
                    if (cs.display === 'none' || cs.visibility === 'hidden' || cs.visibility === 'collapse') return false;
                    if (cur.hasAttribute('hidden')) return false;
                    if (cur === root) break;
                    cur = cur.parentElement;
                }
                return !el.closest('dialog:not([open])');
            };
            const clipRectOf = (el) => {
                let r = el.getBoundingClientRect();
                const clipped = { left: r.left, top: r.top, right: r.right, bottom: r.bottom, width: r.width, height: r.height };
                let cur = el.parentElement;
                while (cur && cur !== document.body) {
                    const cs = getComputedStyle(cur);
                    if (/(auto|scroll|hidden|clip|overlay)/.test(cs.overflowX + ' ' + cs.overflowY)) {
                        const cr = cur.getBoundingClientRect();
                        const left = cr.left + cur.clientLeft;
                        const top = cr.top + cur.clientTop;
                        const right = left + cur.clientWidth;
                        const bottom = top + cur.clientHeight;
                        clipped.left = Math.max(clipped.left, left);
                        clipped.top = Math.max(clipped.top, top);
                        clipped.right = Math.min(clipped.right, right);
                        clipped.bottom = Math.min(clipped.bottom, bottom);
                    }
                    if (cur === root) break;
                    cur = cur.parentElement;
                }
                clipped.width = clipped.right - clipped.left;
                clipped.height = clipped.bottom - clipped.top;
                return clipped;
            };
            const describe = (el, r) => ({
                tag: el.tagName.toLowerCase(),
                id: el.id || '',
                testId: el.getAttribute('data-testid') || '',
                role: el.getAttribute('role') || '',
                text: (el.innerText || el.value || '').trim().slice(0, 60),
                rect: { x: r.left, y: r.top, width: r.width, height: r.height, right: r.right, bottom: r.bottom },
            });
            const items = [];
            const nodes = Array.from(new Set(root.querySelectorAll(selector)));
            for (const el of nodes) {
                if (el.disabled || el.getAttribute('aria-disabled') === 'true') continue;
                if (!isShown(el)) continue;
                const raw = el.getBoundingClientRect();
                if (raw.width <= 0 || raw.height <= 0) continue;
                const visible = clipRectOf(el);
                if (visible.width <= 0 || visible.height <= 0) continue;
                if (visible.right <= 0 || visible.bottom <= 0 || visible.left >= window.innerWidth || visible.top >= window.innerHeight) {
                    continue;
                }
                items.push({ el, rect: visible });
            }
            const pairs = [];
            let totalPairs = 0;
            for (let i = 0; i < items.length; i += 1) {
                const a = items[i];
                for (let j = i + 1; j < items.length; j += 1) {
                    const b = items[j];
                    if (a.el.contains(b.el) || b.el.contains(a.el)) continue;
                    const la = a.el.closest('label');
                    const lb = b.el.closest('label');
                    if ((la && (la.contains(b.el) || la.control === b.el)) || (lb && (lb.contains(a.el) || lb.control === a.el))) {
                        continue;
                    }
                    const w = Math.min(a.rect.right, b.rect.right) - Math.max(a.rect.left, b.rect.left);
                    const h = Math.min(a.rect.bottom, b.rect.bottom) - Math.max(a.rect.top, b.rect.top);
                    if (w > tol && h > tol) {
                        totalPairs += 1;
                        if (pairs.length < 15) {
                            pairs.push({ a: describe(a.el, a.rect), b: describe(b.el, b.rect), overlapWidth: w, overlapHeight: h });
                        }
                    }
                }
            }
            return { missingRoot: false, checkedCount: items.length, totalPairs, pairs };
        }""",
        {"selector": INTERACTIVE_CONTROLS_SELECTOR, "rootSelector": root_selector, "tol": tolerance_px},
    )
    if result.get("missingRoot"):
        raise AssertionError(f"Root selector {root_selector!r} not found on page while checking {label!r}")
    if not result.get("totalPairs"):
        return
    lines = [
        f"Interactive controls overlap on {label} inside {root_selector!r} "
        f"(checked {result['checkedCount']} controls, {result['totalPairs']} overlapping pairs, tolerance {tolerance_px}px):",
    ]
    for pair in result.get("pairs", []):
        for side in ("a", "b"):
            item = pair[side]
            lines.append(
                f"  [{side}] <{item['tag']}> id={item['id']!r} testid={item['testId']!r} role={item['role']!r} "
                f"text={item['text']!r} rect=[{_format_rect(item['rect'])}]"
            )
        lines.append(f"      overlap = {pair['overlapWidth']:.1f}x{pair['overlapHeight']:.1f}px")
    raise AssertionError("\n".join(lines))


def assert_actionable_hit_test(page: Page, locator: Locator, label: str) -> None:
    target = locator.first
    target.scroll_into_view_if_needed(timeout=10_000)
    box = target.bounding_box()
    assert box is not None, f"Actionable hit-test failed for {label}: locator bounding box is None"
    width, height = float(box["width"]), float(box["height"])
    assert width > 0 and height > 0, (
        f"Actionable hit-test failed for {label}: bounding box has non-positive size w={width}, h={height}, box={box}"
    )
    cx = float(box["x"]) + width / 2
    cy = float(box["y"]) + height / 2
    info: dict[str, Any] = target.evaluate(
        """(el, point) => {
            const vw = window.innerWidth;
            const vh = window.innerHeight;
            const px = Math.min(Math.max(point.cx, 1), vw - 1);
            const py = Math.min(Math.max(point.cy, 1), vh - 1);
            const hit = document.elementFromPoint(px, py);
            const desc = (node) => node ? {
                tag: node.tagName.toLowerCase(),
                id: node.id || '',
                testId: node.getAttribute('data-testid') || '',
                cls: typeof node.className === 'string' ? node.className.slice(0, 80) : '',
                text: (node.innerText || node.value || '').trim().slice(0, 60),
            } : null;
            let ok = false;
            if (hit) {
                ok = hit === el || el.contains(hit);
                const labelOfEl = el.closest('label');
                const labelOfHit = hit.closest ? hit.closest('label') : null;
                if (!ok && labelOfEl && labelOfEl.contains(hit)) ok = true;
                if (!ok && labelOfHit && labelOfHit.contains(el)) ok = true;
                if (!ok && el.control && el.control === hit) ok = true;
                if (!ok && hit.control && hit.control === el) ok = true;
            }
            const r = el.getBoundingClientRect();
            return {
                ok,
                sampleX: px,
                sampleY: py,
                disabled: Boolean(el.disabled),
                targetRect: { x: r.x, y: r.y, width: r.width, height: r.height, right: r.right, bottom: r.bottom },
                target: desc(el),
                hit: desc(hit),
            };
        }""",
        {"cx": cx, "cy": cy},
    )
    assert info.get("ok"), (
        f"Actionable hit-test failed for {label}: elementFromPoint({info['sampleX']:.1f}, {info['sampleY']:.1f}) "
        f"returned {info.get('hit')!r} instead of target {info.get('target')!r} "
        f"(box={box}, rect={info.get('targetRect')}, disabled={info.get('disabled')})"
    )


def assert_clean_url(page: Page, label: str) -> None:
    info: dict[str, str] = page.evaluate(
        "() => ({ pathname: window.location.pathname, search: window.location.search, hash: window.location.hash, href: window.location.href })"
    )
    pathname = info["pathname"]
    search = info["search"]
    fragment = info["hash"]
    assert "#" not in pathname and "%23" not in pathname.lower(), (
        f"Unclean pathname on {label}: {pathname!r} contains '#' or '%23' (full URL: {info['href']!r})"
    )
    assert search == "", f"Unclean query string on {label}: search={search!r} (expected '', full URL: {info['href']!r})"
    assert fragment == "", f"Unexpected URL fragment on {label}: hash={fragment!r} (full URL: {info['href']!r})"


def assert_dialog_padding_clean(
    page: Page,
    dialog_locator: Locator,
    label: str,
    *,
    min_horizontal_px: float = 16.0,
    min_vertical_px: float = 8.0,
    min_action_gap_px: float = 6.0,
) -> None:
    target = dialog_locator.first
    info: dict[str, Any] = target.evaluate(
        """(dialog, opts) => {
            const isOpen = dialog.hasAttribute('open') && getComputedStyle(dialog).display !== 'none';
            if (!isOpen) return { open: false, issues: ['dialog is not open/visible'] };
            const issues = [];
            const dr = dialog.getBoundingClientRect();
            const dcs = getComputedStyle(dialog);
            const selfPadL = parseFloat(dcs.paddingLeft) || 0;
            const selfPadR = parseFloat(dcs.paddingRight) || 0;
            const selfPadT = parseFloat(dcs.paddingTop) || 0;
            const selfPadB = parseFloat(dcs.paddingBottom) || 0;
            const sections = Array.from(
                dialog.querySelectorAll('.kw-dialog__header, .kw-dialog-title, .kw-dialog__body, .kw-dialog-content, .kw-dialog__actions, .kw-dialog-actions')
            ).filter((node) => {
                const cs = getComputedStyle(node);
                return cs.display !== 'none' && cs.visibility !== 'hidden' && node.getBoundingClientRect().height > 0;
            });
            for (const sec of sections) {
                const cs = getComputedStyle(sec);
                const nestedInHeader = Boolean(sec.parentElement && sec.parentElement.closest('.kw-dialog__header'));
                const nestedInBody = Boolean(sec.parentElement && sec.parentElement.closest('.kw-dialog__body, .kw-dialog-content'));
                const pL = parseFloat(cs.paddingLeft) || 0;
                const pR = parseFloat(cs.paddingRight) || 0;
                const pT = parseFloat(cs.paddingTop) || 0;
                const pB = parseFloat(cs.paddingBottom) || 0;
                const desc = sec.className.toString().slice(0, 60);
                if (!nestedInHeader && !nestedInBody) {
                    if (pL + selfPadL < opts.minH || pR + selfPadR < opts.minH) {
                        issues.push(`${desc} horizontal padding too small: L=${(pL + selfPadL).toFixed(1)}px R=${(pR + selfPadR).toFixed(1)}px`);
                    }
                    const allowTopZero = sec.matches('.kw-dialog-content') && Boolean(dialog.querySelector('.kw-dialog-title'));
                    if ((!allowTopZero && pT + selfPadT < opts.minV) || pB + selfPadB < opts.minV) {
                        issues.push(`${desc} vertical padding too small: T=${(pT + selfPadT).toFixed(1)}px B=${(pB + selfPadB).toFixed(1)}px`);
                    }
                }
                if (sec.matches('.kw-dialog__actions, .kw-dialog-actions')) {
                    const btns = Array.from(sec.querySelectorAll('button, a.kw-btn')).filter((b) => {
                        const r = b.getBoundingClientRect();
                        return r.width > 0 && r.height > 0 && getComputedStyle(b).display !== 'none';
                    });
                    for (let i = 0; i < btns.length; i += 1) {
                        for (let j = i + 1; j < btns.length; j += 1) {
                            const a = btns[i].getBoundingClientRect();
                            const b = btns[j].getBoundingClientRect();
                            const overlapY = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
                            if (overlapY > 4) {
                                const gapX = Math.max(b.left - a.right, a.left - b.right);
                                if (gapX < opts.minGap - 0.5) {
                                    issues.push(`dialog action buttons too close (${gapX.toFixed(1)}px < ${opts.minGap}px): '${btns[i].innerText.trim()}' vs '${btns[j].innerText.trim()}'`);
                                }
                            }
                        }
                    }
                }
            }
            if (sections.length === 0) {
                for (const child of Array.from(dialog.children)) {
                    const r = child.getBoundingClientRect();
                    if (r.width <= 0 || r.height <= 0) continue;
                    const insetL = r.left - dr.left;
                    const insetR = dr.right - r.right;
                    const insetT = r.top - dr.top;
                    const insetB = dr.bottom - r.bottom;
                    if (insetL < opts.minH || insetR < opts.minH || insetT < opts.minV || insetB < opts.minV) {
                        issues.push(`dialog child <${child.tagName.toLowerCase()}> flush with edge: L=${insetL.toFixed(1)} R=${insetR.toFixed(1)} T=${insetT.toFixed(1)} B=${insetB.toFixed(1)}`);
                    }
                }
            }
            return { open: true, issues };
        }""",
        {"minH": min_horizontal_px, "minV": min_vertical_px, "minGap": min_action_gap_px},
    )
    issues = info.get("issues", [])
    assert not issues, f"Dialog padding/spacing violations on {label}:\n  - " + "\n  - ".join(issues)


def assert_buttons_have_spacing(
    page: Page,
    label: str,
    *,
    root_selector: str = "#kw-main-content",
    min_gap_px: float = 4.0,
) -> None:
    result: dict[str, Any] = page.evaluate(
        """({ rootSelector, minGap }) => {
            const root = document.querySelector(rootSelector);
            if (!root) return { missingRoot: true, pairs: [] };
            const isShown = (el) => {
                let cur = el;
                while (cur && cur.nodeType === 1) {
                    const cs = getComputedStyle(cur);
                    if (cs.display === 'none' || cs.visibility === 'hidden' || cs.visibility === 'collapse') return false;
                    if (cur.hasAttribute('hidden')) return false;
                    if (cur === root) break;
                    cur = cur.parentElement;
                }
                return !el.closest('dialog:not([open])');
            };
            const nodes = Array.from(root.querySelectorAll('a.kw-btn, button.kw-btn'));
            const items = [];
            for (const el of nodes) {
                if (el.disabled || el.getAttribute('aria-disabled') === 'true') continue;
                if (el.getAttribute('role') === 'tab' || el.closest('[role="tablist"], .kw-segmented')) continue;
                if (!isShown(el)) continue;
                const r = el.getBoundingClientRect();
                if (r.width <= 0 || r.height <= 0) continue;
                if (r.right <= 0 || r.bottom <= 0 || r.left >= window.innerWidth || r.top >= window.innerHeight) continue;
                items.push({ el, r });
            }
            const pairs = [];
            for (let i = 0; i < items.length; i += 1) {
                for (let j = i + 1; j < items.length; j += 1) {
                    const a = items[i];
                    const b = items[j];
                    if (a.el.contains(b.el) || b.el.contains(a.el)) continue;
                    const overlapY = Math.min(a.r.bottom, b.r.bottom) - Math.max(a.r.top, b.r.top);
                    const overlapX = Math.min(a.r.right, b.r.right) - Math.max(a.r.left, b.r.left);
                    if (overlapY > 4) {
                        const gapX = Math.max(b.r.left - a.r.right, a.r.left - b.r.right);
                        if (gapX >= -1 && gapX < minGap - 0.5) {
                            pairs.push({
                                axis: 'x',
                                gap: gapX,
                                a: (a.el.innerText || '').trim().slice(0, 40),
                                b: (b.el.innerText || '').trim().slice(0, 40),
                                ar: { x: a.r.left, y: a.r.top, width: a.r.width, height: a.r.height, right: a.r.right, bottom: a.r.bottom },
                                br: { x: b.r.left, y: b.r.top, width: b.r.width, height: b.r.height, right: b.r.right, bottom: b.r.bottom },
                            });
                        }
                    } else if (overlapX > 4) {
                        const gapY = Math.max(b.r.top - a.r.bottom, a.r.top - b.r.bottom);
                        if (gapY >= -1 && gapY < minGap - 0.5) {
                            pairs.push({
                                axis: 'y',
                                gap: gapY,
                                a: (a.el.innerText || '').trim().slice(0, 40),
                                b: (b.el.innerText || '').trim().slice(0, 40),
                                ar: { x: a.r.left, y: a.r.top, width: a.r.width, height: a.r.height, right: a.r.right, bottom: a.r.bottom },
                                br: { x: b.r.left, y: b.r.top, width: b.r.width, height: b.r.height, right: b.r.right, bottom: b.r.bottom },
                            });
                        }
                    }
                    if (pairs.length >= 15) return { missingRoot: false, pairs };
                }
            }
            return { missingRoot: false, pairs };
        }""",
        {"rootSelector": root_selector, "minGap": min_gap_px},
    )
    if result.get("missingRoot"):
        raise AssertionError(f"Root selector {root_selector!r} not found while checking button spacing on {label!r}")
    pairs = result.get("pairs", [])
    assert not pairs, f"Adjacent buttons too close on {label} (min gap {min_gap_px}px):\n" + "\n".join(
        f"  [{p['axis']}-gap={p['gap']:.1f}px] {p['a']!r} [{_format_rect(p['ar'])}] vs {p['b']!r} [{_format_rect(p['br'])}]"
        for p in pairs
    )


def assert_page_geometry_clean(
    page: Page,
    label: str,
    *,
    root_selector: str = "#kw-main-content",
    key_locators: Sequence[Locator] = (),
) -> None:
    assert_clean_url(page, label)
    assert_no_horizontal_overflow(page, label)
    assert_elements_do_not_overlap(page, root_selector, label)
    assert_buttons_have_spacing(page, label, root_selector=root_selector)
    for locator in key_locators:
        assert_actionable_hit_test(page, locator, label)
