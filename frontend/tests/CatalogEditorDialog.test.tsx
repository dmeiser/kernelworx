
import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { CatalogEditorDialog } from '../src/components/CatalogEditorDialog';
import type { GqlCatalog as Catalog } from '../src/types';

const mockOnClose = vi.fn();
const mockOnSave = vi.fn();

const existingCatalog = {
  catalogId: 'CAT~1',
  catalogName: '2025 Popcorn',
  isPublic: true,
  products: [
    { productId: 'PROD~1', productName: 'Caramel Corn', price: 20, description: 'Delicious caramel' },
    { productId: 'PROD~2', productName: 'Butter Popcorn', price: 15 },
  ],
} as unknown as Catalog;

describe('CatalogEditorDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockOnSave.mockResolvedValue(undefined);
  });

  describe('create mode', () => {
    test('renders create dialog with empty form', () => {
      render(<CatalogEditorDialog open={true} onClose={mockOnClose} onSave={mockOnSave} />);

      expect(screen.getByText('Create Catalog')).toBeInTheDocument();
      expect(screen.getByLabelText(/Catalog Name/i)).toHaveValue('');
      expect(screen.getByText('Product 1')).toBeInTheDocument();
    });

    test('does not render when closed', () => {
      render(<CatalogEditorDialog open={false} onClose={mockOnClose} onSave={mockOnSave} />);
      expect(screen.queryByText('Create Catalog')).not.toBeInTheDocument();
    });

    test('closes open dialog and resets initialization state', async () => {
      const { rerender } = render(
        <CatalogEditorDialog open={true} onClose={mockOnClose} onSave={mockOnSave} />,
      );
      expect(screen.getByText('Create Catalog')).toBeInTheDocument();

      rerender(<CatalogEditorDialog open={false} onClose={mockOnClose} onSave={mockOnSave} />);
      await waitFor(() => {
        expect(screen.queryByText('Create Catalog')).not.toBeInTheDocument();
      });
    });

    test('validates empty catalog name', async () => {
      const user = userEvent.setup();
      render(<CatalogEditorDialog open={true} onClose={mockOnClose} onSave={mockOnSave} />);

      await user.click(screen.getByRole('button', { name: /save catalog/i }));
      expect(screen.getByText('Catalog name is required')).toBeInTheDocument();
      expect(mockOnSave).not.toHaveBeenCalled();
    });

    test('validates empty product name', async () => {
      const user = userEvent.setup();
      render(<CatalogEditorDialog open={true} onClose={mockOnClose} onSave={mockOnSave} />);

      await user.type(screen.getByLabelText(/Catalog Name/i), 'Test Catalog');
      await user.click(screen.getByRole('button', { name: /save catalog/i }));

      expect(screen.getByText('Product 1 name is required')).toBeInTheDocument();
      expect(mockOnSave).not.toHaveBeenCalled();
    });

    test('validates product price must be > 0', async () => {
      const user = userEvent.setup();
      render(<CatalogEditorDialog open={true} onClose={mockOnClose} onSave={mockOnSave} />);

      fireEvent.change(screen.getByLabelText(/Catalog Name/i), { target: { value: 'Test Catalog' } });
      fireEvent.change(screen.getByLabelText(/Product Name/i), { target: { value: 'Good Product' } });
      await user.click(screen.getByRole('button', { name: /save catalog/i }));

      expect(screen.getByText('Product 1 price must be greater than 0')).toBeInTheDocument();
    });

    test('saves catalog with valid data', async () => {
      const user = userEvent.setup();
      render(<CatalogEditorDialog open={true} onClose={mockOnClose} onSave={mockOnSave} />);

      fireEvent.change(screen.getByLabelText(/Catalog Name/i), { target: { value: 'New Catalog' } });
      fireEvent.change(screen.getByLabelText(/Product Name/i), { target: { value: 'Caramel Corn' } });

      const priceInput = screen.getByLabelText(/Price/i);
      fireEvent.change(priceInput, { target: { value: '20' } });

      await user.click(screen.getByRole('button', { name: /save catalog/i }));

      await waitFor(() => {
        expect(mockOnSave).toHaveBeenCalledWith({
          catalogName: 'New Catalog',
          isPublic: true,
          products: [
            {
              productName: 'Caramel Corn',
              description: undefined,
              price: 20,
              sortOrder: 0,
            },
          ],
        });
      });
      expect(mockOnClose).toHaveBeenCalled();
    });

    test('adds new product row', async () => {
      const user = userEvent.setup();
      render(<CatalogEditorDialog open={true} onClose={mockOnClose} onSave={mockOnSave} />);

      await user.click(screen.getByRole('button', { name: /add product/i }));

      expect(screen.getByText('Product 1')).toBeInTheDocument();
      expect(screen.getByText('Product 2')).toBeInTheDocument();
    });

    test('removes product row when more than one exists', async () => {
      const user = userEvent.setup();
      render(<CatalogEditorDialog open={true} onClose={mockOnClose} onSave={mockOnSave} />);

      await user.click(screen.getByRole('button', { name: /add product/i }));
      expect(screen.getByText('Product 2')).toBeInTheDocument();

      const deleteButtons = document.querySelectorAll('button[aria-label="delete"], svg[data-testid="DeleteIcon"]');
      const deleteBtn = deleteButtons.length > 0
        ? (deleteButtons[0].closest('button') ?? deleteButtons[0] as HTMLElement)
        : null;
      expect(deleteBtn).not.toBeNull();
      await user.click(deleteBtn!);

      expect(screen.queryByText('Product 2')).not.toBeInTheDocument();
    });

    test('does not show delete button with only one product', () => {
      render(<CatalogEditorDialog open={true} onClose={mockOnClose} onSave={mockOnSave} />);
      const deleteIcons = document.querySelectorAll('svg[data-testid="DeleteIcon"]');
      expect(deleteIcons.length).toBe(0);
    });

    test('handles product field changes', async () => {
      render(<CatalogEditorDialog open={true} onClose={mockOnClose} onSave={mockOnSave} />);

      fireEvent.change(screen.getByLabelText(/Product Name/i), { target: { value: 'Butter Popcorn' } });
      expect(screen.getByLabelText(/Product Name/i)).toHaveValue('Butter Popcorn');

      fireEvent.change(screen.getByPlaceholderText(/Brief description/i), { target: { value: 'Tasty butter' } });
      expect(screen.getByPlaceholderText(/Brief description/i)).toHaveValue('Tasty butter');
    });

    test('cancel calls onClose', async () => {
      const user = userEvent.setup();
      render(<CatalogEditorDialog open={true} onClose={mockOnClose} onSave={mockOnSave} />);

      await user.click(screen.getByRole('button', { name: /cancel/i }));
      expect(mockOnClose).toHaveBeenCalled();
    });

    test('shows error when onSave rejects', async () => {
      mockOnSave.mockRejectedValue(new Error('Network error'));
      const user = userEvent.setup();
      render(<CatalogEditorDialog open={true} onClose={mockOnClose} onSave={mockOnSave} />);

      fireEvent.change(screen.getByLabelText(/Catalog Name/i), { target: { value: 'Test' } });
      fireEvent.change(screen.getByLabelText(/Product Name/i), { target: { value: 'Prod' } });
      const priceInput = screen.getByLabelText(/Price/i);
      fireEvent.change(priceInput, { target: { value: '10' } });

      await user.click(screen.getByRole('button', { name: /save catalog/i }));

      await waitFor(() => {
        expect(screen.getByText('Network error')).toBeInTheDocument();
      });
      expect(mockOnClose).not.toHaveBeenCalled();
    });

    test('shows generic error when onSave rejects with non-Error', async () => {
      mockOnSave.mockRejectedValue('plain string error');
      const user = userEvent.setup();
      render(<CatalogEditorDialog open={true} onClose={mockOnClose} onSave={mockOnSave} />);

      fireEvent.change(screen.getByLabelText(/Catalog Name/i), { target: { value: 'Test' } });
      fireEvent.change(screen.getByLabelText(/Product Name/i), { target: { value: 'Prod' } });
      const priceInput = screen.getByLabelText(/Price/i);
      fireEvent.change(priceInput, { target: { value: '10' } });

      await user.click(screen.getByRole('button', { name: /save catalog/i }));

      await waitFor(() => {
        expect(screen.getByText('Failed to save catalog')).toBeInTheDocument();
      });
    });

    test('shows Privacy Notice info box', () => {
      render(<CatalogEditorDialog open={true} onClose={mockOnClose} onSave={mockOnSave} />);
      expect(screen.getByText('Privacy Notice')).toBeInTheDocument();
    });

    test('falls back to zero when price input is cleared', () => {
      render(<CatalogEditorDialog open={true} onClose={mockOnClose} onSave={mockOnSave} />);

      const priceInput = screen.getByLabelText(/Price/i);
      fireEvent.change(priceInput, { target: { value: '' } });
      expect(priceInput).toHaveValue(0);
    });
  });

  describe('edit mode', () => {
    test('validates empty products list when catalog has no products', async () => {
      const user = userEvent.setup();
      const emptyCatalog = {
        catalogId: 'CAT~EMPTY',
        catalogName: 'Empty Catalog',
        isPublic: true,
        products: [],
      } as unknown as Catalog;
      render(
        <CatalogEditorDialog
          open={true}
          onClose={mockOnClose}
          onSave={mockOnSave}
          initialCatalog={emptyCatalog}
        />,
      );

      await user.click(screen.getByRole('button', { name: /save catalog/i }));

      expect(screen.getByText('At least one product is required')).toBeInTheDocument();
      expect(mockOnSave).not.toHaveBeenCalled();
    });

    test('renders edit dialog with existing catalog data', () => {
      render(
        <CatalogEditorDialog
          open={true}
          onClose={mockOnClose}
          onSave={mockOnSave}
          initialCatalog={existingCatalog}
        />,
      );

      expect(screen.getByText('Edit Catalog')).toBeInTheDocument();
      expect(screen.getByLabelText(/Catalog Name/i)).toHaveValue('2025 Popcorn');
      expect(screen.getByText('Product 1')).toBeInTheDocument();
      expect(screen.getByText('Product 2')).toBeInTheDocument();
    });

    test('handles catalog without explicit isPublic field', () => {
      const catalogWithoutIsPublic = {
        ...existingCatalog,
        isPublic: undefined,
      } as unknown as Catalog;
      render(
        <CatalogEditorDialog
          open={true}
          onClose={mockOnClose}
          onSave={mockOnSave}
          initialCatalog={catalogWithoutIsPublic}
        />,
      );

      expect(screen.getByText('Edit Catalog')).toBeInTheDocument();
      expect(screen.getByLabelText(/Catalog Name/i)).toHaveValue('2025 Popcorn');
    });

    test('handles catalog without products field', () => {
      const catalogWithoutProducts = {
        catalogId: 'CAT~NOPRODS',
        catalogName: 'No Products Catalog',
        isPublic: true,
      } as unknown as Catalog;
      render(
        <CatalogEditorDialog
          open={true}
          onClose={mockOnClose}
          onSave={mockOnSave}
          initialCatalog={catalogWithoutProducts}
        />,
      );

      expect(screen.getByText('Edit Catalog')).toBeInTheDocument();
      expect(screen.queryByText('Product 1')).not.toBeInTheDocument();
    });

    test('saves updated catalog', async () => {
      const user = userEvent.setup();
      render(
        <CatalogEditorDialog
          open={true}
          onClose={mockOnClose}
          onSave={mockOnSave}
          initialCatalog={existingCatalog}
        />,
      );

      const nameInput = screen.getByLabelText(/Catalog Name/i);
      fireEvent.change(nameInput, { target: { value: 'Updated Catalog' } });

      await user.click(screen.getByRole('button', { name: /save catalog/i }));

      await waitFor(() => {
        expect(mockOnSave).toHaveBeenCalled();
        const savedData = mockOnSave.mock.calls[0][0];
        expect(savedData.catalogName).toBe('Updated Catalog');
        expect(savedData.products).toHaveLength(2);
      });
    });

    test('preserves productId when editing product name and price', async () => {
      const user = userEvent.setup();
      render(
        <CatalogEditorDialog
          open={true}
          onClose={mockOnClose}
          onSave={mockOnSave}
          initialCatalog={existingCatalog}
        />,
      );

      const nameInputs = screen.getAllByLabelText(/Product Name/i);
      fireEvent.change(nameInputs[0], { target: { value: 'Dark Chocolate' } });
      const priceInputs = screen.getAllByLabelText(/Price/i);
      fireEvent.change(priceInputs[0], { target: { value: '25' } });

      await user.click(screen.getByRole('button', { name: /save catalog/i }));

      await waitFor(() => {
        expect(mockOnSave).toHaveBeenCalledWith({
          catalogName: '2025 Popcorn',
          isPublic: true,
          products: [
            {
              productId: 'PROD~1',
              productName: 'Dark Chocolate',
              description: 'Delicious caramel',
              price: 25,
              sortOrder: 0,
            },
            {
              productId: 'PROD~2',
              productName: 'Butter Popcorn',
              description: undefined,
              price: 15,
              sortOrder: 1,
            },
          ],
        });
      });
    });

    test('keeps productId on the surviving product after removal and reordering, and omits it for new products', async () => {
      const user = userEvent.setup();
      render(
        <CatalogEditorDialog
          open={true}
          onClose={mockOnClose}
          onSave={mockOnSave}
          initialCatalog={existingCatalog}
        />,
      );

      await user.click(screen.getByRole('button', { name: 'Remove product 1' }));
      await user.click(screen.getByRole('button', { name: /add product/i }));
      const nameInputs = screen.getAllByLabelText(/Product Name/i);
      fireEvent.change(nameInputs[1], { target: { value: 'Trail Mix' } });
      fireEvent.change(screen.getAllByLabelText(/Price/i)[1], { target: { value: '12' } });

      await user.click(screen.getByRole('button', { name: /save catalog/i }));

      await waitFor(() => {
        expect(mockOnSave).toHaveBeenCalledWith({
          catalogName: '2025 Popcorn',
          isPublic: true,
          products: [
            {
              productId: 'PROD~2',
              productName: 'Butter Popcorn',
              description: undefined,
              price: 15,
              sortOrder: 0,
            },
            {
              productName: 'Trail Mix',
              description: undefined,
              price: 12,
              sortOrder: 1,
            },
          ],
        });
      });
    });
  });

  test('adds and removes a second product in create mode', async () => {
    const user = userEvent.setup();
    render(<CatalogEditorDialog open={true} onClose={mockOnClose} onSave={mockOnSave} />);

    await user.click(screen.getByRole('button', { name: /add product/i }));
    expect(screen.getByText('Product 2')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Remove product 2' }));
    expect(screen.queryByText('Product 2')).not.toBeInTheDocument();
    expect(screen.getByText('Product 1')).toBeInTheDocument();
  });

  test('enforces backend product name length and ROUND_HALF_UP price ceiling', async () => {
    const user = userEvent.setup();
    const { rerender } = render(<CatalogEditorDialog open={true} onClose={mockOnClose} onSave={mockOnSave} />);

    expect(screen.getByLabelText(/Product Name/i)).toHaveAttribute('maxlength', '100');
    expect(screen.getByLabelText(/Price/i)).toHaveAttribute('max', '1000000');

    fireEvent.change(screen.getByLabelText(/Catalog Name/i), { target: { value: 'Bounded Catalog' } });
    fireEvent.change(screen.getByLabelText(/Product Name/i), { target: { value: 'a'.repeat(101) } });
    fireEvent.change(screen.getByLabelText(/Price/i), { target: { value: '10' } });
    await user.click(screen.getByRole('button', { name: /save catalog/i }));
    expect(screen.getByText('Product 1 name must not exceed 100 characters')).toBeInTheDocument();
    expect(mockOnSave).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText(/Product Name/i), { target: { value: 'a'.repeat(100) } });
    fireEvent.change(screen.getByLabelText(/Price/i), { target: { value: '1000000.005' } });
    await user.click(screen.getByRole('button', { name: /save catalog/i }));
    expect(screen.getByText('Product 1 price must not exceed $1,000,000.00')).toBeInTheDocument();
    expect(mockOnSave).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText(/Price/i), { target: { value: '1000000.004' } });
    await user.click(screen.getByRole('button', { name: /save catalog/i }));
    await waitFor(() => expect(mockOnSave).toHaveBeenCalledTimes(1));

    rerender(<CatalogEditorDialog open={false} onClose={mockOnClose} onSave={mockOnSave} />);
  });
});
