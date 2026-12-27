/**
 * Tests for CatalogEditorDialog component
 */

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
    { productId: 'PROD~1', productName: 'Caramel Corn', priceCents: 2000, description: 'Delicious caramel', sortOrder: 0 },
    { productId: 'PROD~2', productName: 'Butter Popcorn', priceCents: 1500, sortOrder: 1 },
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
      // Should have one default empty product row
      expect(screen.getByText('Product 1')).toBeInTheDocument();
      expect(screen.getByLabelText(/Price/i)).toHaveAttribute('inputmode', 'decimal');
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

      // Fill catalog name but leave product name empty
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
      // A parsed-but-zero price is its own error, distinct from an unparseable one
      fireEvent.change(screen.getByLabelText(/Price/i), { target: { value: '0' } });
      await user.click(screen.getByRole('button', { name: /save catalog/i }));

      expect(screen.getByText('Product 1 price must be greater than 0')).toBeInTheDocument();
    });

    test('validates product price is a dollar amount', async () => {
      const user = userEvent.setup();
      render(<CatalogEditorDialog open={true} onClose={mockOnClose} onSave={mockOnSave} />);

      fireEvent.change(screen.getByLabelText(/Catalog Name/i), { target: { value: 'Test Catalog' } });
      fireEvent.change(screen.getByLabelText(/Product Name/i), { target: { value: 'Good Product' } });
      // The price field starts empty; an empty or non-decimal input is not a valid amount
      await user.click(screen.getByRole('button', { name: /save catalog/i }));

      expect(screen.getByText('Product 1 price must be a valid dollar amount')).toBeInTheDocument();

      fireEvent.change(screen.getByLabelText(/Price/i), { target: { value: '12.999' } });
      await user.click(screen.getByRole('button', { name: /save catalog/i }));

      expect(screen.getByText('Product 1 price must be a valid dollar amount')).toBeInTheDocument();
    });

    test('saves catalog with valid data', async () => {
      const user = userEvent.setup();
      render(<CatalogEditorDialog open={true} onClose={mockOnClose} onSave={mockOnSave} />);

      fireEvent.change(screen.getByLabelText(/Catalog Name/i), { target: { value: 'New Catalog' } });
      fireEvent.change(screen.getByLabelText(/Product Name/i), { target: { value: 'Caramel Corn' } });

      // Set the price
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
              priceCents: 2000,
              sortOrder: 0,
            },
          ],
        });
      });
      // Create mode never carries a productId: the backend generates one.
      const savedPayload = mockOnSave.mock.calls[0][0];
      expect(savedPayload.products[0]).not.toHaveProperty('productId');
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

      // Add a second product
      await user.click(screen.getByRole('button', { name: /add product/i }));
      expect(screen.getByText('Product 2')).toBeInTheDocument();

      // Delete buttons should now be visible (since 2 products exist)
      // MUI IconButton with DeleteIcon doesn't have aria-label, find by test approach
      const deleteButtons = document.querySelectorAll('button[aria-label="delete"], svg[data-testid="DeleteIcon"]');
      // Use closest button for the SVG icon approach
      const deleteBtn = deleteButtons.length > 0
        ? (deleteButtons[0].closest('button') ?? deleteButtons[0] as HTMLElement)
        : null;
      expect(deleteBtn).not.toBeNull();
      await user.click(deleteBtn!);

      // Should be back to one product
      expect(screen.queryByText('Product 2')).not.toBeInTheDocument();
    });

    test('does not show delete button with only one product', () => {
      render(<CatalogEditorDialog open={true} onClose={mockOnClose} onSave={mockOnSave} />);
      // With only one product, delete icons should not appear
      const deleteIcons = document.querySelectorAll('svg[data-testid="DeleteIcon"]');
      expect(deleteIcons.length).toBe(0);
    });

    test('handles product field changes', async () => {
      render(<CatalogEditorDialog open={true} onClose={mockOnClose} onSave={mockOnSave} />);

      // Use fireEvent for speed - userEvent.type is too slow for MUI TextFields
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

    test('keeps the price input empty when cleared and refuses to save', async () => {
      const user = userEvent.setup();
      render(<CatalogEditorDialog open={true} onClose={mockOnClose} onSave={mockOnSave} />);

      const priceInput = screen.getByLabelText(/Price/i);
      fireEvent.change(priceInput, { target: { value: '12.50' } });
      expect(priceInput).toHaveValue('12.50');

      fireEvent.change(priceInput, { target: { value: '' } });
      expect(priceInput).toHaveValue('');

      fireEvent.change(screen.getByLabelText(/Catalog Name/i), { target: { value: 'Test' } });
      fireEvent.change(screen.getByLabelText(/Product Name/i), { target: { value: 'Prod' } });
      await user.click(screen.getByRole('button', { name: /save catalog/i }));

      expect(screen.getByText('Product 1 price must be a valid dollar amount')).toBeInTheDocument();
      expect(mockOnSave).not.toHaveBeenCalled();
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

    test('saves updated catalog preserving existing productIds and cent prices', async () => {
      const user = userEvent.setup();
      render(
        <CatalogEditorDialog
          open={true}
          onClose={mockOnClose}
          onSave={mockOnSave}
          initialCatalog={existingCatalog}
        />,
      );

      // Change catalog name
      const nameInput = screen.getByLabelText(/Catalog Name/i);
      fireEvent.change(nameInput, { target: { value: 'Updated Catalog' } });

      await user.click(screen.getByRole('button', { name: /save catalog/i }));

      await waitFor(() => {
        expect(mockOnSave).toHaveBeenCalled();
      });
      const savedData = mockOnSave.mock.calls[0][0];
      expect(savedData.catalogName).toBe('Updated Catalog');
      expect(savedData.products).toHaveLength(2);
      // Existing rows carry their productId so updateCatalog preserves them,
      // and dollar inputs load from / save back to integer cents.
      expect(savedData.products[0]).toStrictEqual({
        productId: 'PROD~1',
        productName: 'Caramel Corn',
        description: 'Delicious caramel',
        priceCents: 2000,
        sortOrder: 0,
      });
      expect(savedData.products[1]).toStrictEqual({
        productId: 'PROD~2',
        productName: 'Butter Popcorn',
        description: undefined,
        priceCents: 1500,
        sortOrder: 1,
      });
    });

    test('omits productId for a newly added row in edit mode', async () => {
      const user = userEvent.setup();
      render(
        <CatalogEditorDialog
          open={true}
          onClose={mockOnClose}
          onSave={mockOnSave}
          initialCatalog={existingCatalog}
        />,
      );

      await user.click(screen.getByRole('button', { name: /add product/i }));

      const nameInputs = screen.getAllByLabelText(/Product Name/i);
      fireEvent.change(nameInputs[2], { target: { value: 'Milk Chocolate' } });
      const priceInputs = screen.getAllByLabelText(/Price/i);
      fireEvent.change(priceInputs[2], { target: { value: '7.25' } });

      await user.click(screen.getByRole('button', { name: /save catalog/i }));

      await waitFor(() => {
        expect(mockOnSave).toHaveBeenCalled();
      });
      const savedData = mockOnSave.mock.calls[0][0];
      expect(savedData.products).toHaveLength(3);
      // The new row has no productId; the backend generates one.
      expect(savedData.products[2]).toStrictEqual({
        productName: 'Milk Chocolate',
        description: undefined,
        priceCents: 725,
        sortOrder: 2,
      });
      expect(savedData.products[2]).not.toHaveProperty('productId');
      // Existing rows keep theirs.
      expect(savedData.products[0]).toHaveProperty('productId', 'PROD~1');
      expect(savedData.products[1]).toHaveProperty('productId', 'PROD~2');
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
});
