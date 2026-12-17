import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { PageHeader } from '../src/components/PageHeader';
import { Settings as SettingsIcon } from '@mui/icons-material';

describe('PageHeader', () => {
  it('renders title and subtitle', () => {
    render(<PageHeader title="Settings" subtitle="Manage your account" />);

    expect(screen.getByText('Settings')).toBeInTheDocument();
    expect(screen.getByText('Manage your account')).toBeInTheDocument();
  });

  it('renders back button with label', () => {
    const onClick = vi.fn();
    render(<PageHeader title="Page" backButton={{ onClick, label: 'Back' }} />);

    const button = screen.getByRole('button', { name: /back/i });
    expect(button).toBeInTheDocument();

    fireEvent.click(button);
    expect(onClick).toHaveBeenCalled();
  });

  it('renders a back destination as a real link', () => {
    // A report screen's way out is a place, not an action: the address is what makes a
    // report link copyable and openable in another tab, which is how a report gets handed
    // to the person it is about.
    render(
      <MemoryRouter>
        <PageHeader title="Report" backButton={{ to: '/show-sell/units/U-1/campaigns/UC-1', label: 'Campaign', 'aria-label': 'Campaign' }} />
      </MemoryRouter>,
    );

    const link = screen.getByRole('link', { name: 'Campaign' });
    expect(link).toHaveAttribute('href', '/show-sell/units/U-1/campaigns/UC-1');
  });

  it('leaves no destination behind when the back link is disabled', () => {
    // MUI dims a link-styled disabled button but the `<a href>` underneath still answers
    // a middle-click or "open link in new tab". A disabled affordance that still goes
    // somewhere is not disabled, so the link is dropped entirely.
    render(<PageHeader title="Page" backButton={{ to: '/show-sell/campaigns/UC-1', label: 'Campaign', disabled: true }} />);

    const button = screen.getByRole('button', { name: 'Campaign' });
    expect(button).toBeDisabled();
    expect(button.tagName).not.toBe('A');
    expect(screen.queryByRole('link', { name: 'Campaign' })).toBeNull();
  });

  it('names an unlabelled back link Back', () => {
    render(
      <MemoryRouter>
        <PageHeader title="Report" backButton={{ to: '/show-sell' }} />
      </MemoryRouter>,
    );

    expect(screen.getByRole('link', { name: 'Back' })).toHaveAttribute('href', '/show-sell');
  });

  it('renders icon back button when no label is provided', () => {
    const onClick = vi.fn();
    render(<PageHeader title="Page" backButton={{ onClick, 'aria-label': 'Go back' }} />);

    const button = screen.getByRole('button', { name: /go back/i });
    expect(button).toBeInTheDocument();

    // Without an explicit aria-label the icon button falls back to 'Back'
    const { unmount } = render(<PageHeader title="Page" backButton={{ onClick }} />);
    expect(screen.getByRole('button', { name: 'Back' })).toBeInTheDocument();
    unmount();

    fireEvent.click(button);
    expect(onClick).toHaveBeenCalled();
  });

  it('renders action slot', () => {
    render(<PageHeader title="Page" action={<button>Action</button>} />);

    expect(screen.getByRole('button', { name: /action/i })).toBeInTheDocument();
  });

  it('renders icon next to title', () => {
    render(<PageHeader title="Page" icon={SettingsIcon} />);

    expect(screen.getByText('Page')).toBeInTheDocument();
  });

  it('renders children', () => {
    render(<PageHeader title="Page">Child content</PageHeader>);

    expect(screen.getByText('Child content')).toBeInTheDocument();
  });
});
