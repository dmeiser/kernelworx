import { describe, expect, it } from 'vitest';
import { getMuiIcon, MUI_ICONS, type MuiIconName } from './muiIcons';

const SUPPLEMENTAL_ICONS: readonly MuiIconName[] = [
  'ArrowDropDown',
  'CheckBox',
  'CheckBoxOutlineBlank',
  'ErrorOutline',
  'IndeterminateCheckBox',
  'InfoOutlined',
  'KeyboardArrowLeft',
  'KeyboardArrowRight',
  'MoreHoriz',
  'RadioButtonChecked',
  'ReportProblemOutlined',
  'SuccessOutlined',
];

describe('muiIcons', () => {
  it('exports 66 sorted icon entries with safe SVG geometry', () => {
    const names = Object.keys(MUI_ICONS) as MuiIconName[];
    expect(names.length).toBe(66);

    const sorted = [...names].sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
    expect(names).toEqual(sorted);

    for (const name of SUPPLEMENTAL_ICONS) {
      expect(MUI_ICONS[name]).toBeDefined();
    }

    for (const name of names) {
      const entry = MUI_ICONS[name];
      expect(entry.viewBox).toMatch(/^-?\d+(?:\.\d+)?(?:\s+-?\d+(?:\.\d+)?){3}$/);
      expect(entry.body.trim().length).toBeGreaterThan(0);
      expect(entry.body).not.toMatch(/<script\b|\bon[a-z]+\s*=|\bhref\s*=|\bstyle\s*=|url\(|javascript:/i);
    }
  });

  it('returns the matching icon entry from getMuiIcon', () => {
    for (const name of Object.keys(MUI_ICONS) as MuiIconName[]) {
      expect(getMuiIcon(name)).toBe(MUI_ICONS[name]);
    }
    expect(getMuiIcon('Add').body).toContain('<path');
    expect(getMuiIcon('SuccessOutlined').viewBox).toBe('0 0 24 24');
  });

  it.each(['toString', 'constructor', '__proto__', 'hasOwnProperty', 'valueOf', 'NotAnIcon'])(
    'rejects prototype or unknown key %s in getMuiIcon',
    (badName) => {
      expect(() => getMuiIcon(badName as MuiIconName)).toThrow(RangeError);
      expect(() => getMuiIcon(badName as MuiIconName)).toThrow(`Unknown icon: ${badName}`);
    },
  );
});
