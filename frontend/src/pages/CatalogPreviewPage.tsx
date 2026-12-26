import React, { useMemo } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { useQuery } from '@apollo/client/react';
import {
  Box,
  Button,
  Typography,
  Alert,
  Stack,
  Paper,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Chip,
} from '@mui/material';
import { Add as AddIcon, Share as ShareIcon, ArrowBack as BackIcon } from '@mui/icons-material';
import { GET_CATALOG } from '../lib/graphql';
import { ensureCatalogId } from '../lib/ids';
import { LoadingState } from '../components/LoadingState';
import { ErrorAlert } from '../components/ErrorAlert';
import type { GqlCatalog, GqlProduct } from '../types';

interface CatalogPreviewPageProps {
  onCreateCampaign?: (catalogId: string) => void;
  onCreateSharedCampaign?: (catalogId: string) => void;
}

const NotFoundState: React.FC = () => (
  <Box sx={{ p: 3 }}>
    <Alert severity="warning">Catalog not found</Alert>
  </Box>
);

const NoCatalogIdState: React.FC = () => (
  <Box sx={{ p: 3 }}>
    <Alert severity="error">No catalog ID provided</Alert>
  </Box>
);

export const CatalogPreviewPage: React.FC<CatalogPreviewPageProps> = ({
  onCreateCampaign,
  onCreateSharedCampaign,
  // eslint-disable-next-line complexity -- Many early returns for different states, but each is simple
}) => {
  const { catalogId: catalogUuid } = useParams<{ catalogId: string }>();
  const navigate = useNavigate();

  const catalogId = ensureCatalogId(catalogUuid);

  const { data, loading, error } = useQuery<{ getCatalog: GqlCatalog }>(GET_CATALOG, {
    variables: { catalogId },
    skip: !catalogId,
    fetchPolicy: 'network-only',
  });

  const catalog: GqlCatalog | undefined = data?.getCatalog;
  const products: GqlProduct[] = useMemo(() => catalog?.products || [], [catalog?.products]);

  const handleCreateCampaign = () => {
    if (onCreateCampaign) {
      onCreateCampaign(catalogId!);
    } else {
      void navigate('/create-campaign', { state: { catalogId } });
    }
  };

  const handleCreateSharedCampaign = () => {
    if (onCreateSharedCampaign) {
      onCreateSharedCampaign(catalogId!);
    } else {
      void navigate('/shared-campaigns/create', { state: { catalogId } });
    }
  };

  if (!catalogId) return <NoCatalogIdState />;
  if (loading) return <LoadingState minHeight="400px" />;
  if (error) return <ErrorAlert message={`Error loading catalog: ${error.message}`} />;
  if (!catalog) return <NotFoundState />;

  return (
    <Box sx={{ p: 3 }}>
      <Stack direction="row" spacing={2} alignItems="center" sx={{ mb: 3 }} flexWrap="wrap">
        <Button
          startIcon={<BackIcon />}
          onClick={() => {
            void navigate('/catalogs');
          }}
          variant="outlined"
        >
          Back
        </Button>
        <Box sx={{ flex: 1, minWidth: 0 }}>
          <Typography variant="h5" sx={{ wordBreak: 'break-word' }}>
            {catalog.catalogName}
          </Typography>
          <Typography variant="body2" color="text.secondary">
            {products.length} product{products.length !== 1 ? 's' : ''}
          </Typography>
        </Box>
      </Stack>

      <Paper sx={{ p: 2, mb: 3 }}>
        <Stack direction="row" spacing={2} alignItems="center" justifyContent="space-between" flexWrap="wrap" gap={1}>
          <Stack direction="row" spacing={2} flexWrap="wrap">
            <Chip
              label={catalog.catalogType === 'ADMIN_MANAGED' ? 'Admin-Managed' : 'User-Created'}
              variant="outlined"
              color={catalog.catalogType === 'ADMIN_MANAGED' ? 'primary' : 'default'}
            />
            {catalog.isPublic && <Chip label="Public" variant="filled" />}
          </Stack>
          <Stack direction="row" spacing={1} flexWrap="wrap">
            <Button variant="contained" startIcon={<AddIcon />} onClick={handleCreateCampaign}>
              Create Campaign
            </Button>
            <Button variant="outlined" startIcon={<ShareIcon />} onClick={handleCreateSharedCampaign}>
              Create Shared Campaign
            </Button>
          </Stack>
        </Stack>
      </Paper>

      {products.length === 0 ? (
        <Paper sx={{ p: 4, textAlign: 'center' }}>
          <Typography color="text.secondary">No products in this catalog</Typography>
        </Paper>
      ) : (
        <TableContainer component={Paper} sx={{ width: '100%', overflowX: 'auto' }}>
          <Table>
            <TableHead sx={{ bgcolor: 'grey.100' }}>
              <TableRow>
                <TableCell sx={{ fontWeight: 600 }}>Product Name</TableCell>
                <TableCell sx={{ fontWeight: 600 }}>Description</TableCell>
                <TableCell align="right" sx={{ fontWeight: 600 }}>
                  Price
                </TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {products.map((product) => (
                <TableRow key={product.productId} hover>
                  <TableCell sx={{ fontWeight: 500 }}>{product.productName}</TableCell>
                  <TableCell sx={{ maxWidth: { xs: 150, sm: 300 }, whiteSpace: 'normal', wordBreak: 'break-word' }}>
                    {product.description || '-'}
                  </TableCell>
                  <TableCell align="right">${product.price.toFixed(2)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      )}

      <Stack direction="row" spacing={2} sx={{ mt: 3, justifyContent: 'center' }} flexWrap="wrap">
        <Button variant="contained" size="large" startIcon={<AddIcon />} onClick={handleCreateCampaign}>
          Create Campaign
        </Button>
        <Button variant="outlined" size="large" startIcon={<ShareIcon />} onClick={handleCreateSharedCampaign}>
          Create Shared Campaign
        </Button>
      </Stack>
    </Box>
  );
};

export default CatalogPreviewPage;
