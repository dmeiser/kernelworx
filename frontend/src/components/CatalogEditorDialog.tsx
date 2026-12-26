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
import type { GqlProductInput, GqlCatalog, GqlProduct } from '../types';
import { useFormState } from '../hooks/useFormState';
import { MAX_MONEY_CENTS, MAX_PRODUCT_NAME_LENGTH, unitPriceCents } from '../lib/saleDesk';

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

function validateProductName(product: GqlProductInput, index: number): string | null {
  const trimmedName = product.productName.trim();
  if (!trimmedName) return `Product ${index + 1} name is required`;
  if (trimmedName.length > MAX_PRODUCT_NAME_LENGTH) {
    return `Product ${index + 1} name must not exceed ${MAX_PRODUCT_NAME_LENGTH} characters`;
  }
  return null;
}

function validateProduct(product: GqlProductInput, index: number): string | null {
  const nameError = validateProductName(product, index);
  if (nameError) return nameError;
  if (product.price <= 0) return `Product ${index + 1} price must be greater than 0`;
  if (unitPriceCents(product.price) === null) {
    return `Product ${index + 1} price must not exceed $${(MAX_MONEY_CENTS / 100).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  }
  return null;
}

export const CatalogEditorDialog: React.FC<CatalogEditorDialogProps> = ({ open, onClose, onSave, initialCatalog }) => {
  const form = useFormState<CatalogFormValues>({
    initialValues: { catalogName: '', isPublic: true },
  });
  const [products, setProducts] = useState<GqlProductInput[]>([]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const initializedRef = useRef(false);

  const { resetTo } = form;

  const resetForm = useCallback(() => {
    resetTo({ catalogName: '', isPublic: true });
    setProducts([{ productName: '', description: '', price: 0, sortOrder: 0 }]);
    setError(null);
  }, [resetTo]);

  const initFromCatalog = useCallback(
    (catalog: GqlCatalog) => {
      resetTo({ catalogName: catalog.catalogName, isPublic: catalog.isPublic ?? false });
      setProducts([...(catalog.products ?? [])]);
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
    setProducts([...products, { productName: '', description: '', price: 0, sortOrder: products.length }]);
  };

  const handleRemoveProduct = (index: number) => {
    /* v8 ignore next -- Delete button is hidden when only one product remains, so this branch is unreachable in the UI */
    if (products.length > 1) {
      setProducts(products.filter((_, i) => i !== index));
    }
  };

  const handleProductChange = (index: number, field: keyof GqlProduct, value: string | number) => {
    const updated = [...products];
    updated[index] = { ...updated[index], [field]: value };
    setProducts(updated);
  };

  const validateProducts = (): string | null => {
    if (products.length === 0) return 'At least one product is required';
    for (let i = 0; i < products.length; i++) {
      const productError = validateProduct(products[i], i);
      if (productError) return productError;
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
    products: products.map((p, index) => ({
      ...(p.productId ? { productId: p.productId } : {}),
      productName: p.productName.trim(),
      description: p.description?.trim() || undefined,
      price: p.price,
      sortOrder: index,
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
          <TextField
            label="Catalog Name"
            value={form.values.catalogName}
            onChange={(e) => form.setValue('catalogName', e.target.value)}
            fullWidth
            required
            placeholder="e.g., 2025 Popcorn Catalog"
          />

          <Divider />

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
                      inputProps={{ maxLength: MAX_PRODUCT_NAME_LENGTH }}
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
                      type="number"
                      value={product.price}
                      onChange={(e) => handleProductChange(index, 'price', parseFloat(e.target.value) || 0)}
                      fullWidth
                      required
                      size="small"
                      inputProps={{ min: 0, max: MAX_MONEY_CENTS / 100, step: 0.01 }}
                    />
                  </Stack>
                </Box>
              ))}
            </Stack>
          </Box>

          <Alert severity="info">
            <AlertTitle>Privacy Notice</AlertTitle>
            Catalogs are not searchable, but anyone with the catalog ID can view products and prices. When you use this
            catalog in a shared campaign, campaign participants will see it.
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
