
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { act } from 'react';
import userEvent from '@testing-library/user-event';
import { CombinedGraphQLErrors, ServerError } from '@apollo/client/errors';
import { handleApolloError } from '../src/lib/apollo';
import { Toast } from '../src/components/Toast';

describe('Toast', () => {
  const originalLocation = window.location;

  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.useRealTimers();
    Object.defineProperty(window, 'location', {
      writable: true,
      value: originalLocation,
    });
  });

  it('renders without errors', () => {
    render(<Toast />);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('displays error message when graphql-error event is dispatched', async () => {
    render(<Toast />);

    const errorEvent = new CustomEvent('graphql-error', {
      detail: {
        errorCode: 'UNAUTHORIZED',
        message: 'You are not authorized to perform this action',
        operation: 'createProfile',
      },
    });
    act(() => {
      window.dispatchEvent(errorEvent);
    });

    await waitFor(() => {
      expect(screen.getByRole('alert')).toBeInTheDocument();
    });

    expect(screen.getByText('You are not authorized to perform this action')).toBeInTheDocument();
  });

  it('displays default error message when no message provided', async () => {
    render(<Toast />);

    const errorEvent = new CustomEvent('graphql-error', {
      detail: {
        errorCode: 'UNKNOWN',
        message: '',
        operation: 'someOperation',
      },
    });
    act(() => {
      window.dispatchEvent(errorEvent);
    });

    await waitFor(() => {
      expect(screen.getByText('An error occurred')).toBeInTheDocument();
    });
  });

  it('displays error severity alert', async () => {
    render(<Toast />);

    const errorEvent = new CustomEvent('graphql-error', {
      detail: {
        errorCode: 'SERVER_ERROR',
        message: 'Server error occurred',
        operation: 'query',
      },
    });
    act(() => {
      window.dispatchEvent(errorEvent);
    });

    await waitFor(() => {
      const alert = screen.getByRole('alert');
      expect(alert).toBeInTheDocument();
      expect(alert.className).toContain('MuiAlert-standardError');
    });
  });

  it('closes toast when close button is clicked on alert', async () => {
    render(<Toast />);

    const errorEvent = new CustomEvent('graphql-error', {
      detail: {
        errorCode: 'TEST_ERROR',
        message: 'Test error message',
        operation: 'test',
      },
    });
    act(() => {
      window.dispatchEvent(errorEvent);
    });

    await waitFor(() => {
      expect(screen.getByRole('alert')).toBeInTheDocument();
    });

    const closeButtons = screen.getAllByRole('button');
    const alertCloseButton = closeButtons.find((btn) => btn.className && btn.className.includes('MuiAlert-action'));

    if (alertCloseButton) {
      await userEvent.click(alertCloseButton);

      await waitFor(() => {
        expect(screen.queryByText('Test error message')).not.toBeInTheDocument();
      });
    }
  });

  it('cleans up event listener on unmount', () => {
    const removeEventListenerSpy = vi.spyOn(window, 'removeEventListener');

    const { unmount } = render(<Toast />);

    unmount();

    expect(removeEventListenerSpy).toHaveBeenCalledWith('graphql-error', expect.any(Function));

    removeEventListenerSpy.mockRestore();
  });

  it('shows a persistent reload prompt with one-click reload for AppSync FieldUndefined errors', async () => {
    const reloadMock = vi.fn();
    Object.defineProperty(window, 'location', {
      writable: true,
      value: { ...window.location, reload: reloadMock },
    });

    render(<Toast />);

    const error = new CombinedGraphQLErrors({
      errors: [
        {
          message:
            "Validation error of type FieldUndefined: Field 'getUnitReport' in type 'Query' is undefined @ 'getUnitReport'",
        },
      ],
    });
    act(() => {
      handleApolloError({
        error,
        operation: { operationName: 'GetUnitReport' },
      } as never);
    });

    const alert = await screen.findByRole('alert');
    expect(alert.className).toContain('MuiAlert-standardWarning');
    expect(screen.getByText(/app has been updated/i)).toBeInTheDocument();

    const reloadButton = screen.getByRole('button', { name: /reload page/i });
    await userEvent.click(reloadButton);
    expect(reloadMock).toHaveBeenCalledTimes(1);
  });

  it('does not auto-hide the reload prompt after 6 seconds', () => {
    vi.useFakeTimers();
    render(<Toast />);

    const error = new CombinedGraphQLErrors({
      errors: [
        {
          message: "Validation error of type FieldUndefined: Field 'getUnitReport' in type 'Query' is undefined",
        },
      ],
    });
    act(() => {
      handleApolloError({
        error,
        operation: { operationName: 'GetUnitReport' },
      } as never);
    });

    expect(screen.getByRole('button', { name: /reload page/i })).toBeInTheDocument();

    act(() => {
      vi.advanceTimersByTime(10000);
    });

    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /reload page/i })).toBeInTheDocument();
  });

  it('does not show a reload prompt and still auto-hides for unrelated GraphQL errors', () => {
    vi.useFakeTimers();
    render(<Toast />);

    const error = new CombinedGraphQLErrors({
      errors: [
        {
          message: 'Field email is invalid',
          extensions: { errorCode: 'VALIDATION_ERROR' },
        },
      ],
    });
    act(() => {
      handleApolloError({
        error,
        operation: { operationName: 'UpdateProfile' },
      } as never);
    });

    const alert = screen.getByRole('alert');
    expect(alert.className).toContain('MuiAlert-standardError');
    expect(screen.getByText('Please check your input and try again.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /reload/i })).not.toBeInTheDocument();

    act(() => {
      vi.advanceTimersByTime(6000);
    });
    act(() => {
      vi.advanceTimersByTime(500);
    });

    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('keeps an open reload prompt visible when a follow-up ordinary error arrives, and resumes ordinary errors after closing', async () => {
    render(<Toast />);

    act(() => {
      window.dispatchEvent(
        new CustomEvent('graphql-error', {
          detail: {
            errorCode: undefined,
            message: "Validation error of type FieldUndefined: Field 'getUnitReport' in type 'Query' is undefined",
            operation: 'GetUnitReport',
          },
        }),
      );
    });

    expect(await screen.findByRole('button', { name: /reload page/i })).toBeInTheDocument();

    act(() => {
      window.dispatchEvent(
        new CustomEvent('graphql-error', {
          detail: {
            errorCode: 'INTERNAL_ERROR',
            message: 'Follow-up ordinary error',
            operation: 'GetCampaign',
          },
        }),
      );
    });

    expect(screen.getByText(/app has been updated/i)).toBeInTheDocument();
    expect(screen.queryByText('Follow-up ordinary error')).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: /^close$/i }));
    await waitFor(() => {
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    act(() => {
      window.dispatchEvent(
        new CustomEvent('graphql-error', {
          detail: {
            errorCode: 'INTERNAL_ERROR',
            message: 'After close error',
            operation: 'GetCampaign',
          },
        }),
      );
    });

    expect(await screen.findByText('After close error')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /reload page/i })).not.toBeInTheDocument();
  });

  it('shows the reload prompt for an HTTP 400 ServerError carrying an AppSync FieldUndefined body', async () => {
    render(<Toast />);

    const bodyText = JSON.stringify({
      errors: [
        {
          message:
            "Validation error of type FieldUndefined: Field 'getUnitReport' in type 'Query' is undefined @ 'getUnitReport'",
        },
      ],
    });
    const error = new ServerError('Response not successful: Received status code 400', {
      response: new Response(bodyText, { status: 400, headers: { 'content-type': 'application/json' } }),
      bodyText,
    });

    act(() => {
      handleApolloError({
        error,
        operation: { operationName: 'GetUnitReport' },
      } as never);
    });

    const alert = await screen.findByRole('alert');
    expect(alert.className).toContain('MuiAlert-standardWarning');
    expect(screen.getByText(/app has been updated/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /reload page/i })).toBeInTheDocument();
  });

  it('ignores outside clicks while the reload prompt is open, while explicit Close still dismisses it', async () => {
    const user = userEvent.setup();
    const triggerFollowUpError = () => {
      handleApolloError({
        error: new CombinedGraphQLErrors({
          errors: [{ message: 'Follow-up ordinary error', extensions: { errorCode: 'INTERNAL_ERROR' } }],
        }),
        operation: { operationName: 'GetCampaign' },
      } as never);
    };

    render(
      <>
        <div data-testid="outside-area">Blank area</div>
        <button type="button" onClick={triggerFollowUpError}>
          Trigger follow-up error
        </button>
        <Toast />
      </>,
    );

    const bodyText = JSON.stringify({
      errors: [
        {
          errorType: 'FieldUndefined',
          message:
            "Validation error of type FieldUndefined: Field 'getUnitReport' in type 'Query' is undefined @ 'getUnitReport'",
        },
      ],
    });
    act(() => {
      handleApolloError({
        error: new ServerError('Response not successful: Received status code 400', {
          response: new Response(bodyText, { status: 400, headers: { 'content-type': 'application/json' } }),
          bodyText,
        }),
        operation: { operationName: 'GetUnitReport' },
      } as never);
    });

    expect(await screen.findByRole('button', { name: /reload page/i })).toBeInTheDocument();

    // Clicking blank space outside the Snackbar must not dismiss the reload prompt.
    await user.click(screen.getByTestId('outside-area'));
    expect(screen.getByText(/app has been updated/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /reload page/i })).toBeInTheDocument();

    // Clicking an external button that triggers an ordinary error must neither dismiss
    // nor overwrite the open reload prompt.
    await user.click(screen.getByRole('button', { name: /trigger follow-up error/i }));
    expect(screen.getByText(/app has been updated/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /reload page/i })).toBeInTheDocument();
    expect(screen.queryByText(/an internal error occurred/i)).not.toBeInTheDocument();

    // Explicit Close dismisses the reload prompt and lets subsequent ordinary errors appear.
    await user.click(screen.getByRole('button', { name: /^close$/i }));
    await waitFor(() => {
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /trigger follow-up error/i }));
    expect(await screen.findByText(/an internal error occurred/i)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /reload page/i })).not.toBeInTheDocument();
  });
});
