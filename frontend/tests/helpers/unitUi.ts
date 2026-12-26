
import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

type User = ReturnType<typeof userEvent.setup>;

function editableInside(field: HTMLElement): HTMLElement {
  if (field.tagName === 'INPUT' || field.tagName === 'TEXTAREA') return field;
  return field.querySelector('input, textarea') as HTMLElement;
}

export async function typeInto(testId: string, value: string, user: User) {
  const field = await screen.findByTestId(testId);
  await user.type(editableInside(field), value);
}

export async function clearAndType(testId: string, value: string, user: User) {
  const field = await screen.findByTestId(testId);
  const input = editableInside(field);
  await user.clear(input);
  await user.type(input, value);
}

export async function clearField(testId: string, user: User) {
  const field = await screen.findByTestId(testId);
  await user.clear(editableInside(field));
}

export async function findOption(testId: string, optionName: string | RegExp, user: User): Promise<HTMLElement> {
  const field = await screen.findByTestId(testId);
  await user.click(field.querySelector('.MuiSelect-select') as HTMLElement);
  return screen.findByRole('option', { name: optionName });
}

export async function chooseOption(testId: string, optionName: string | RegExp, user: User) {
  await user.click(await findOption(testId, optionName, user));
}

export async function chooseOptionByName(label: string | RegExp, optionName: string | RegExp, user: User) {
  await user.click(await screen.findByRole('combobox', { name: label }));
  await user.click(await screen.findByRole('option', { name: optionName }));
}

export async function withViewport<T>(width: number, run: () => Promise<T>): Promise<T> {
  const kept = ['innerWidth', 'outerWidth', 'matchMedia'].map(
    (key) => [key, Object.getOwnPropertyDescriptor(window, key)] as const,
  );
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: width });
  Object.defineProperty(window, 'outerWidth', { configurable: true, value: width });
  Object.defineProperty(window, 'matchMedia', { configurable: true, writable: true, value: responsiveMedia(width) });
  try {
    return await run();
  } finally {
    for (const [key, descriptor] of kept) {
      if (descriptor) Object.defineProperty(window, key, descriptor);
    }
  }
}

export function responsiveMedia(width: number) {
  return (query: string) => {
    const max = /max-width:\s*(\d+)px/.exec(query);
    const min = /min-width:\s*(\d+)px/.exec(query);
    const matches = (max === null || width <= Number(max[1])) && (min === null || width >= Number(min[1]));
    return {
      matches,
      media: query,
      onchange: null,
      addListener: () => undefined,
      removeListener: () => undefined,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      dispatchEvent: () => true,
    };
  };
}

export async function focusByTab(element: HTMLElement, user: User): Promise<void> {
  for (let step = 0; step < 15; step += 1) {
    if (document.activeElement === element) return;
    await user.tab();
  }
  throw new Error(`Tab never reached ${element.getAttribute('data-testid') ?? element.getAttribute('aria-label')}`);
}

export function scrollContainerOf(element: HTMLElement): HTMLElement | null {
  let node: HTMLElement | null = element.parentElement;
  while (node) {
    const overflowX = getComputedStyle(node).overflowX;
    if (overflowX === 'auto' || overflowX === 'scroll') return node;
    node = node.parentElement;
  }
  return null;
}
