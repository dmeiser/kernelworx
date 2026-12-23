import { describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { UnitCampaignToggleDialog } from '../src/components/UnitCampaignToggleDialog';

describe('UnitCampaignToggleDialog', () => {
  it('renders no dialog when nextIsActive is null', () => {
    render(
      <UnitCampaignToggleDialog nextIsActive={null} onCancel={vi.fn()} onConfirm={vi.fn().mockResolvedValue(undefined)} />,
    );

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('shows open wording with primary action when nextIsActive is true', async () => {
    const onCancel = vi.fn();
    const onConfirm = vi.fn().mockResolvedValue(undefined);
    render(<UnitCampaignToggleDialog nextIsActive={true} onCancel={onCancel} onConfirm={onConfirm} />);

    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByText('Open this campaign?')).toBeInTheDocument();
    expect(
      within(dialog).getByText('Opening lets Scouts with the join code participate again. Nothing else changes.'),
    ).toBeInTheDocument();

    const confirmButton = within(dialog).getByRole('button', { name: 'Open campaign' });
    expect(confirmButton).toHaveClass('MuiButton-colorPrimary');

    await userEvent.setup().click(confirmButton);
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it('shows unified close wording with warning action when nextIsActive is false', async () => {
    const onCancel = vi.fn();
    const onConfirm = vi.fn().mockResolvedValue(undefined);
    render(<UnitCampaignToggleDialog nextIsActive={false} onCancel={onCancel} onConfirm={onConfirm} />);

    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByText('Close this campaign?')).toBeInTheDocument();
    expect(
      within(dialog).getByText(
        'Closing stops new joins and new participation. Roster history, orders, and obligations stay as they are.',
      ),
    ).toBeInTheDocument();

    const confirmButton = within(dialog).getByRole('button', { name: 'Close campaign' });
    expect(confirmButton).toHaveClass('MuiButton-colorWarning');

    await userEvent.setup().click(confirmButton);
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it('calls onCancel without confirming when Cancel is clicked', async () => {
    const onCancel = vi.fn();
    const onConfirm = vi.fn().mockResolvedValue(undefined);
    render(<UnitCampaignToggleDialog nextIsActive={false} onCancel={onCancel} onConfirm={onConfirm} />);

    const dialog = screen.getByRole('dialog');
    await userEvent.setup().click(within(dialog).getByRole('button', { name: 'Cancel' }));

    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(onConfirm).not.toHaveBeenCalled();
  });
});
