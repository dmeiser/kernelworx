import { afterEach, describe, expect, it } from 'vitest';
import { clearEl, createCallout, createIcon, createSpinner, createWordmark, el, setRobotsNoIndex } from './dom';

describe('shell/dom', () => {
  afterEach(() => {
    document.body.innerHTML = '';
    setRobotsNoIndex(false);
  });

  it('creates elements with classes, text, attrs, and children', () => {
    const node = el('div', {
      className: 'box',
      attrs: { 'data-x': '1', disabled: true, hidden: false, empty: undefined },
      children: ['hello', null, undefined, el('span', { text: 'world' })],
    });
    expect(node.className).toBe('box');
    expect(node.getAttribute('data-x')).toBe('1');
    expect(node.getAttribute('disabled')).toBe('');
    expect(node.hasAttribute('hidden')).toBe(false);
    expect(node.hasAttribute('empty')).toBe(false);
    expect(node.textContent).toBe('helloworld');
  });

  it('creates elements with text only and clears children', () => {
    const node = el('p', { text: 'hi' });
    expect(node.textContent).toBe('hi');
    clearEl(node);
    expect(node.childNodes.length).toBe(0);
  });

  it('creates SVG icons with and without size modifier', () => {
    const defaultIcon = createIcon('Add');
    expect(defaultIcon.getAttribute('class')).toBe('kw-icon');
    expect(defaultIcon.getAttribute('aria-hidden')).toBe('true');

    const smallIcon = createIcon('Close', 'kw-icon--sm');
    expect(smallIcon.getAttribute('class')).toBe('kw-icon kw-icon--sm');
  });

  it('creates the brand wordmark as button, anchor, or heading', () => {
    const btn = createWordmark('/home');
    expect(btn.tagName).toBe('BUTTON');
    expect(btn.getAttribute('type')).toBe('button');
    expect(btn.getAttribute('data-nav')).toBe('/home');
    expect(btn.textContent).toBe('KernelWorx');

    const link = createWordmark('/home', 'anchor');
    expect(link.tagName).toBe('A');
    expect(link.getAttribute('href')).toBe('/home');
    expect(link.getAttribute('data-nav')).toBe('/home');
    expect(link.textContent).toBe('KernelWorx');

    const heading = createWordmark('/', 'heading');
    expect(heading.tagName).toBe('H5');
    expect(heading.textContent).toBe('KernelWorx');
  });

  it('creates default and small spinners without aria-label', () => {
    const large = createSpinner('Loading data');
    expect(large.className).toBe('kw-loading-center');
    const largeBar = large.querySelector('[role="progressbar"]');
    expect(largeBar).not.toBeNull();
    expect(largeBar?.hasAttribute('aria-label')).toBe(false);

    const small = createSpinner('Saving', true);
    expect(small.className).toBe('');
    expect(small.querySelector('.kw-spinner--sm')).not.toBeNull();
  });

  it('creates callouts with string or node children and optional testId', () => {
    const err = createCallout('error', 'Oops', 'err-box');
    expect(err.getAttribute('role')).toBe('alert');
    expect(err.getAttribute('data-testid')).toBe('err-box');
    expect(err.textContent).toBe('Oops');

    const info = createCallout('info', [el('strong', { text: 'Note:' }), document.createTextNode(' details')]);
    expect(info.textContent).toBe('Note: details');
  });

  it('sets, updates, and removes robots noindex meta tag', () => {
    setRobotsNoIndex(true);
    let meta = document.head.querySelector('meta[name="robots"]');
    expect(meta?.getAttribute('content')).toBe('noindex, nofollow');

    meta?.setAttribute('content', 'index, follow');
    setRobotsNoIndex(true);
    meta = document.head.querySelector('meta[name="robots"]');
    expect(meta?.getAttribute('content')).toBe('noindex, nofollow');

    setRobotsNoIndex(false);
    expect(document.head.querySelector('meta[name="robots"]')).toBeNull();
    setRobotsNoIndex(false);
  });
});
