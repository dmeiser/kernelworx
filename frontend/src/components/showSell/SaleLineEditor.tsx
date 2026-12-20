import React from 'react';
import {
  Box,
  Button,
  IconButton,
  MenuItem,
  Select,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from '@mui/material';
import DeleteIcon from '@mui/icons-material/Delete';
import { lineProductOptions, type CatalogProduct, type LineRowDraft } from './saleLines';

export const SaleLineTable: React.FC<{
  rows: readonly LineRowDraft[];
  products: readonly CatalogProduct[];
  idPrefix: string;
  weOweAllowed: boolean;
  disabled: boolean;
  onRow: (index: number, patch: Partial<LineRowDraft>) => void;
  onRemove: (index: number) => void;
  onAdd: () => void;
}> = ({ rows, products, idPrefix, weOweAllowed, disabled, onRow, onRemove, onAdd }) => {
  const options = lineProductOptions(products, rows);
  return (
    <>
      <Box sx={{ overflowX: 'auto' }}>
        <Table size="small" aria-label="Sale lines">
          <TableHead>
            <TableRow>
              <TableCell>Product</TableCell>
              <TableCell>Taken at the table</TableCell>
              <TableCell>Owed later</TableCell>
              <TableCell aria-label="Remove line" />
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.map((row, index) => (
              <SaleLineRow
                key={row.lineItemId ?? `new-${index}`}
                row={row}
                index={index}
                options={options}
                idPrefix={idPrefix}
                weOweAllowed={weOweAllowed}
                disabled={disabled}
                onRow={onRow}
                onRemove={onRemove}
              />
            ))}
          </TableBody>
        </Table>
      </Box>
      <Button size="small" onClick={onAdd} disabled={disabled} data-testid={`${idPrefix}-add-line`} sx={{ mt: 1 }}>
        Add another line
      </Button>
    </>
  );
};

const SaleLineRow: React.FC<{
  row: LineRowDraft;
  index: number;
  options: readonly { productId: string; productName: string }[];
  idPrefix: string;
  weOweAllowed: boolean;
  disabled: boolean;
  onRow: (index: number, patch: Partial<LineRowDraft>) => void;
  onRemove: (index: number) => void;
}> = ({ row, index, options, idPrefix, weOweAllowed, disabled, onRow, onRemove }) => (
  <TableRow data-testid={`${idPrefix}-line-${index}`}>
    <TableCell>
      <Select
        size="small"
        value={row.productId}
        onChange={(change) => onRow(index, { productId: change.target.value })}
        disabled={disabled}
        displayEmpty
        data-testid={`${idPrefix}-product-${index}`}
        inputProps={{ 'aria-label': `Product for sale line ${index + 1}` }}
      >
        <MenuItem value="">Choose a product</MenuItem>
        {options.map((option) => (
          <MenuItem key={option.productId} value={option.productId}>
            {option.productName}
          </MenuItem>
        ))}
      </Select>
    </TableCell>
    <TableCell>
      <TextField
        size="small"
        inputMode="numeric"
        value={row.immediateQty}
        onChange={(change) => onRow(index, { immediateQty: change.target.value })}
        disabled={disabled}
        inputProps={{
          'aria-label': `Kernels taken at the table on line ${index + 1}`,
          'data-testid': `${idPrefix}-immediate-${index}`,
        }}
        sx={{ width: 110 }}
      />
    </TableCell>
    <TableCell>
      <TextField
        size="small"
        inputMode="numeric"
        value={row.weOweQty}
        onChange={(change) => onRow(index, { weOweQty: change.target.value })}
        disabled={disabled || !weOweAllowed}
        inputProps={{
          'aria-label': `Kernels owed later on line ${index + 1}`,
          'data-testid': `${idPrefix}-weowe-${index}`,
        }}
        sx={{ width: 110 }}
      />
    </TableCell>
    <TableCell>
      <IconButton
        size="small"
        onClick={() => onRemove(index)}
        disabled={disabled}
        aria-label={`Remove line ${index + 1}`}
        data-testid={`${idPrefix}-remove-line-${index}`}
      >
        <DeleteIcon fontSize="small" />
      </IconButton>
      {row.lineItemId === null ? null : (
        <Typography variant="caption" data-testid={`${idPrefix}-correcting-${index}`}>
          Correcting this line
        </Typography>
      )}
    </TableCell>
  </TableRow>
);
