import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { TextField } from '@mui/material';
import { FormDialog } from '../src/components/FormDialog';

function deferred(): { promise: Promise<void>; resolve: () => void } {
  let resolve!: () => void;
  const promise = new Promise<void>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

describe('FormDialog', () => {
  it('blocks duplicate click, Enter, and programmatic submit calls while onConfirm is pending', async () => {
    const user = userEvent.setup();
    const pendingWrite = deferred();
    const onConfirm = vi.fn(() => pendingWrite.promise);

    render(
      <FormDialog title="Rename" confirmLabel="Save" onCancel={vi.fn()} onConfirm={onConfirm}>
        <TextField autoFocus label="Name" defaultValue="Wise" />
      </FormDialog>,
    );

    const form = screen.getByRole('dialog').querySelector('form');
    if (!form) throw new Error('Expected FormDialog to render a <form>');

    await user.keyboard('{Enter}');
    expect(onConfirm).toHaveBeenCalledTimes(1);

    const working = await screen.findByRole('button', { name: /Working/i });
    expect(working).toBeDisabled();

    fireEvent.click(working);
    fireEvent.submit(form);
    await user.keyboard('{Enter}');
    expect(onConfirm).toHaveBeenCalledTimes(1);

    pendingWrite.resolve();
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled());
  });

  it('guards against synchronous same-tick double submit events', async () => {
    const pendingWrite = deferred();
    const onConfirm = vi.fn(() => pendingWrite.promise);

    render(
      <FormDialog title="Rename" confirmLabel="Save" onCancel={vi.fn()} onConfirm={onConfirm}>
        <TextField autoFocus label="Name" defaultValue="Wise" />
      </FormDialog>,
    );

    const form = screen.getByRole('dialog').querySelector('form');
    if (!form) throw new Error('Expected FormDialog to render a <form>');

    fireEvent.submit(form);
    fireEvent.submit(form);

    expect(onConfirm).toHaveBeenCalledTimes(1);

    pendingWrite.resolve();
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled());
  });

  it('preserves the flex layout chain on its form wrapper', () => {
    render(
      <FormDialog title="Scrollable" confirmLabel="Save" onCancel={vi.fn()} onConfirm={vi.fn()}>
        <TextField label="Name" />
      </FormDialog>,
    );

    const form = screen.getByRole('dialog').querySelector('form');
    if (!form) throw new Error('Expected FormDialog to render a <form>');

    const styles = window.getComputedStyle(form);
    expect(styles.display).toBe('flex');
    expect(styles.flexDirection).toBe('column');
    expect(styles.flexGrow).toBe('1');
    expect(styles.minHeight).toBe('0');
    expect(styles.overflow).toBe('hidden');
  });
});
