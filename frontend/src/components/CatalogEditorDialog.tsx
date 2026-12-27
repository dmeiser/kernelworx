/**
 * CatalogEditorDialog - Create or edit a product catalog
 */

import React, { useState, useEffect, useCallback, useRef } from 'react';
import {
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  Button,
  TextField,
  Box,
  Stack,
  IconButton,
  Typography,
  Divider,
  Alert,
  AlertTitle,
} from '@mui/material';
import { Add as AddIcon, Delete as DeleteIcon } from '@mui/icons-material';
import type { GqlProductInput, GqlCatalog } from '../types';
import { useFormState } from '../hooks/useFormState';
import { centsToDollarInput, parseDollarsToCents } from '../lib/money';

// Local product-row type for editing: prices are dollar strings while the user
// types, and existing rows carry their productId so an update preserves them.
interface CatalogProductRow {
  productId?: string;
  productName: string;
  description?: string;
  priceInput: string;
  sortOrder: number;
}

// Local Catalog type for editing (products may not have IDs yet)
interface CatalogInput {
  catalogId?: string;
  catalogName: string;
  isPublic: boolean;
  products: GqlProductInput[];
  isDeleted?: boolean;
}

interface CatalogEditorDialogProps {
  open: boolean;
  onClose: () => void;
  onSave: (catalog: Omit<CatalogInput, 'catalogId'>) => Promise<void>;
  initialCatalog?: GqlCatalog | null;
}

interface CatalogFormValues {
  catalogName: string;
  isPublic: boolean;
}

export const CatalogEditorDialog: React.FC<CatalogEditorDialogProps> = ({ open, onClose, onSave, initialCatalog }) => {
  const form = useFormState<CatalogFormValues>({
    initialValues: { catalogName: '', isPublic: true }, // Default to public for admin catalogs
  });
  const [products, setProducts] = useState<CatalogProductRow[]>([]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const initializedRef = useRef(false);

  const { resetTo } = form;

  const resetForm = useCallback(() => {
    resetTo({ catalogName: '', isPublic: true }); // Default to public for admin catalogs
    setProducts([{ productName: '', description: '', priceInput: '', sortOrder: 0 }]);
    setError(null);
  }, [resetTo]);

  const initFromCatalog = useCallback(
    (catalog: GqlCatalog) => {
      resetTo({ catalogName: catalog.catalogName, isPublic: catalog.isPublic ?? false });
      setProducts(
        (catalog.products ?? []).map((product) => ({
          productId: product.productId,
          productName: product.productName,
          description: product.description ?? undefined,
          priceInput: centsToDollarInput(product.priceCents),
          sortOrder: product.sortOrder,
        })),
      );
      setError(null);
    },
    [resetTo],
  );

  useEffect(() => {
    if (open && !initializedRef.current) {
      initializedRef.current = true;
      if (initialCatalog) {
        initFromCatalog(initialCatalog);
      } else {
        resetForm();
      }
    } else if (!open) {
      initializedRef.current = false;
    }
  }, [open, initialCatalog, initFromCatalog, resetForm]);

  const handleAddProduct = () => {
    setProducts([...products, { productName: '', description: '', priceInput: '', sortOrder: products.length }]);
  };

  const handleRemoveProduct = (index: number) => {
    /* v8 ignore next -- Delete button is hidden when only one product remains, so this branch is unreachable in the UI */
    if (products.length > 1) {
      setProducts(products.filter((_, i) => i !== index));
    }
  };

  const handleProductChange = (index: number, field: 'productName' | 'description' | 'priceInput', value: string) => {
    const updated = [...products];
    updated[index] = { ...updated[index], [field]: value };
    setProducts(updated);
  };

  // Returns the reason the price cannot be saved, or null when it is valid.
  const priceValidationError = (priceInput: string): string | null => {
    const cents = parseDollarsToCents(priceInput);
    if (cents === null) {
      return 'must be a valid dollar amount';
    }
    if (cents <= 0) {
      return 'must be greater than 0';
    }
    return null;
  };

  const validateProducts = (): string | null => {
    if (products.length === 0) {
      return 'At least one product is required';
    }
    for (let i = 0; i < products.length; i++) {
      if (!products[i].productName.trim()) {
        return `Product ${i + 1} name is required`;
      }
      const priceError = priceValidationError(products[i].priceInput);
      if (priceError) {
        return `Product ${i + 1} price ${priceError}`;
      }
    }
    return null;
  };

  const validate = (): string | null => {
    if (!form.values.catalogName.trim()) return 'Catalog name is required';
    return validateProducts();
  };

  const buildCatalogPayload = () => ({
    catalogName: form.values.catalogName.trim(),
    isPublic: form.values.isPublic,
    // Validation has already run, so every price parses to a positive number
    // of cents here; the `?? 0` fallback is unreachable.
    products: products.map((p, index) => ({
      productName: p.productName.trim(),
      description: p.description?.trim() || undefined,
      priceCents: parseDollarsToCents(p.priceInput) ?? 0,
      sortOrder: index,
      // Existing rows carry their productId so updateCatalog preserves it;
      // newly added rows omit it so the backend generates one.
      ...(p.productId !== undefined ? { productId: p.productId } : {}),
    })),
  });

  const handleSave = async () => {
    setError(null);

    const validationError = validate();
    if (validationError) {
      setError(validationError);
      return;
    }

    setSaving(true);
    try {
      await onSave(buildCatalogPayload());
      onClose();
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Failed to save catalog';
      setError(message);
    } finally {
      setSaving(false);
    }
  };

  const handleCancel = () => {
    onClose();
  };

  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth>
      <DialogTitle>{initialCatalog ? 'Edit Catalog' : 'Create Catalog'}</DialogTitle>
      <DialogContent>
        <Stack spacing={3} sx={{ mt: 1 }}>
          {/* Catalog Name */}
          <TextField
            label="Catalog Name"
            value={form.values.catalogName}
            onChange={(e) => form.setValue('catalogName', e.target.value)}
            fullWidth
            required
            placeholder="e.g., 2025 Popcorn Catalog"
          />

          <Divider />

          {/* Products */}
          <Box>
            <Stack direction="row" justifyContent="space-between" alignItems="center" mb={2} flexWrap="wrap" gap={1}>
              <Typography variant="h6">Products</Typography>
              <Button startIcon={<AddIcon />} onClick={handleAddProduct} size="small" variant="outlined">
                Add Product
              </Button>
            </Stack>

            <Stack spacing={2}>
              {products.map((product, index) => (
                <Box
                  key={index}
                  sx={{
                    p: 2,
                    border: '1px solid',
                    borderColor: 'divider',
                    borderRadius: 1,
                  }}
                >
                  <Stack spacing={2}>
                    <Stack direction="row" justifyContent="space-between" alignItems="center" flexWrap="wrap" gap={1}>
                      <Typography variant="subtitle2" color="text.secondary">
                        Product {index + 1}
                      </Typography>
                      {products.length > 1 && (
                        <IconButton
                          size="small"
                          onClick={() => handleRemoveProduct(index)}
                          color="error"
                          aria-label={`Remove product ${index + 1}`}
                        >
                          <DeleteIcon fontSize="small" />
                        </IconButton>
                      )}
                    </Stack>

                    <TextField
                      label="Product Name"
                      value={product.productName}
                      onChange={(e) => handleProductChange(index, 'productName', e.target.value)}
                      fullWidth
                      required
                      size="small"
                      placeholder="e.g., Caramel Popcorn"
                    />

                    <TextField
                      label="Description (optional)"
                      value={product.description || ''}
                      onChange={(e) => handleProductChange(index, 'description', e.target.value)}
                      fullWidth
                      size="small"
                      multiline
                      rows={2}
                      placeholder="Brief description of the product"
                    />

                    <TextField
                      label="Price"
                      type="text"
                      value={product.priceInput}
                      onChange={(e) => handleProductChange(index, 'priceInput', e.target.value)}
                      fullWidth
                      required
                      size="small"
                      inputProps={{ inputMode: 'decimal' }}
                      placeholder="e.g., 12.50"
                    />
                  </Stack>
                </Box>
              ))}
            </Stack>
          </Box>

          {/* Privacy Notice */}
          <Alert severity="info">
            <AlertTitle>Privacy Notice</AlertTitle>
            Catalogs are not searchable, but anyone with the catalog ID can view products and prices.
          </Alert>

          {error && <Alert severity="error">{error}</Alert>}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={handleCancel} disabled={saving}>
          Cancel
        </Button>
        <Button
          onClick={() => {
            void handleSave();
          }}
          variant="contained"
          disabled={saving}
        >
          {saving ? 'Saving...' : 'Save Catalog'}
        </Button>
      </DialogActions>
    </Dialog>
  );
};
