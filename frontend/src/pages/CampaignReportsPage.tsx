/**
 * CampaignReportsPage - Generate and view campaign sales reports
 *
 * Provides three report views:
 * 1. Unit Summary - Overall campaign totals
 * 2. Seller Report - Totals by seller with product breakdown
 * 3. Order Details - Each seller with all their orders
 *
 * Campaigns are selected from the caller's own profiles (listMyProfiles +
 * listCampaignsByProfile). The report itself still comes from getUnitReport,
 * whose money fields are legacy dollar Floats (UnitReport.totalSales,
 * UnitSellerSummary.totalSales, UnitOrderDetail.totalAmount) until Slice 6
 * retires it; its line items are already the integer-cents LineItem type.
 */

import React, { useMemo, useState, useEffect, useCallback } from 'react';
import { useQuery } from '@apollo/client/react';
import {
  Box,
  Typography,
  Paper,
  Stack,
  Button,
  CircularProgress,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  MenuItem,
  Alert,
  Chip,
  Snackbar,
} from '@mui/material';
import { Download as DownloadIcon, Assessment as ReportIcon } from '@mui/icons-material';
import { PageHeader } from '../components/PageHeader';
import { useSnackbar } from '../hooks/useSnackbar';
import { GET_UNIT_REPORT, LIST_MY_PROFILES, LIST_CAMPAIGNS_BY_PROFILE } from '../lib/graphql';
import { formatCents } from '../lib/money';
import { sanitizeReportValue } from '../lib/reportExport';
import type { MyProfile } from '../lib/myProfiles';
import type { GqlCampaign, GqlLineItem } from '../types';

// Report line items are the integer-cents LineItem type: pricePerUnitCents
// and subtotalCents are integer cents, never dollars.
type LineItem = GqlLineItem;

// Money fields on the report shapes below are legacy dollar Floats served by
// getUnitReport, which has not migrated to integer cents yet. They stay
// dollars until Slice 6 retires getUnitReport; display routes them through
// formatLegacyDollars so every money surface on this page still renders via
// formatCents.

interface UnitOrderDetail {
  orderId: string;
  customerName: string;
  orderDate: string;
  /** Legacy dollar Float (getUnitReport has not migrated it). */
  totalAmount: number;
  lineItems: LineItem[];
}

interface UnitSellerSummary {
  profileId: string;
  sellerName: string;
  /** Legacy dollar Float (getUnitReport has not migrated it). */
  totalSales: number;
  orderCount: number;
  orders: UnitOrderDetail[];
}

interface UnitReport {
  unitType: string;
  unitNumber: number;
  campaignName: string;
  campaignYear: number;
  sellers: UnitSellerSummary[];
  /** Legacy dollar Float (getUnitReport has not migrated it). */
  totalSales: number;
  totalOrders: number;
}

type ReportView = 'summary' | 'detailed' | 'unit';

type SellerOrder = UnitOrderDetail & { sellerName: string };

type ProductTotals = Record<string, number>;

/**
 * Convert a legacy getUnitReport dollar Float to integer cents for display.
 *
 * Math.round(dollars * 100) applies exactly the two-decimal rounding that
 * currency formatting already performs, so display output is unchanged while
 * the value flows through the integer-cents money formatter. Remove together
 * with getUnitReport in Slice 6.
 */
const legacyDollarsToCents = (dollars: number): number => Math.round(dollars * 100);

/** Format a legacy dollar Float through the integer-cents money formatter. */
const formatLegacyDollars = (dollars: number): string => formatCents(legacyDollarsToCents(dollars));

const getProfiles = (data?: { listMyProfiles: { profiles: MyProfile[] } }): MyProfile[] =>
  data?.listMyProfiles.profiles || [];

const getActiveCampaigns = (data?: { listCampaignsByProfile: { campaigns: GqlCampaign[] } }): GqlCampaign[] =>
  data?.listCampaignsByProfile.campaigns.filter((campaign) => campaign.isActive) || [];

/** The profile id to drive queries with; empty while no profile is selected. */
const getSelectedProfileId = (profile: MyProfile | undefined): string => profile?.profileId ?? '';

/** The campaign id the selector shows as selected; empty while none is selected. */
const getSelectedCampaignId = (campaign: GqlCampaign | undefined): string => campaign?.campaignId ?? '';

/** getUnitReport requires a unit identity; campaigns without one cannot produce a unit report. */
const campaignHasUnitIdentity = (campaign: GqlCampaign | undefined): boolean =>
  Boolean(campaign?.unitType && campaign?.unitNumber);

/** Dropdown label for a campaign: its unit (when identified) and its season. */
const getCampaignLabel = (campaign: GqlCampaign): string => {
  const unit = campaign.unitType && campaign.unitNumber ? `${campaign.unitType} ${campaign.unitNumber}` : '';
  const season = `${campaign.campaignName} ${campaign.campaignYear}`;
  return unit ? `${unit} - ${season}` : season;
};

const getProductList = (report?: UnitReport): string[] => {
  if (!report) return [];
  const allProducts = new Set<string>();
  report.sellers.forEach((seller) => {
    seller.orders.forEach((order) => {
      order.lineItems.forEach((item) => allProducts.add(item.productName));
    });
  });
  return Array.from(allProducts).sort();
};

const getAllOrders = (report?: UnitReport): SellerOrder[] => {
  if (!report) return [];
  return report.sellers.flatMap((seller) =>
    seller.orders.map((order) => ({ ...order, sellerName: seller.sellerName })),
  );
};

const calculateSellerProductTotals = (
  seller: UnitSellerSummary,
  productList: string[],
): { totals: ProductTotals; totalItems: number } => {
  const totals: ProductTotals = {};
  productList.forEach((product) => {
    totals[product] = 0;
  });
  let totalItems = 0;
  seller.orders.forEach((order) => {
    order.lineItems.forEach((item) => {
      totals[item.productName] = (totals[item.productName] || 0) + item.quantity;
      totalItems += item.quantity;
    });
  });
  return { totals, totalItems };
};

const calculateGrandTotals = (report: UnitReport, productList: string[]) => {
  const grandTotals: ProductTotals = {};
  productList.forEach((product) => {
    grandTotals[product] = 0;
  });
  let grandTotalItems = 0;
  report.sellers.forEach((seller) => {
    seller.orders.forEach((order) => {
      order.lineItems.forEach((item) => {
        grandTotals[item.productName] = (grandTotals[item.productName] || 0) + item.quantity;
        grandTotalItems += item.quantity;
      });
    });
  });
  return { grandTotals, grandTotalItems };
};

const calculateProductTotalsForOrders = (orders: SellerOrder[]) => {
  const totals: ProductTotals = {};
  orders.forEach((order) => {
    order.lineItems.forEach((item) => {
      totals[item.productName] = (totals[item.productName] || 0) + item.quantity;
    });
  });
  return totals;
};

const calculateTotalItems = (report?: UnitReport): number => {
  if (!report) return 0;
  return report.sellers.reduce((sum, seller) => {
    const sellerItems = seller.orders.reduce((orderSum, order) => {
      return orderSum + order.lineItems.reduce((itemSum, item) => itemSum + item.quantity, 0);
    }, 0);
    return sum + sellerItems;
  }, 0);
};

const getTopSellers = (report?: UnitReport) => {
  if (!report) return [] as UnitSellerSummary[];
  return [...report.sellers].sort((a, b) => b.totalSales - a.totalSales).slice(0, 5);
};

const buildSellerReportWorkbook = async (report: UnitReport, productList: string[]) => {
  const XLSX = await import('xlsx');

  const wb = XLSX.utils.book_new();

  const headerRow = ['Scout Name', ...productList, 'Total Items', 'Total Sales'].map(sanitizeReportValue);

  const dataRows = report.sellers.map((seller) => {
    const { totals, totalItems } = calculateSellerProductTotals(seller, productList);
    return [
      sanitizeReportValue(seller.sellerName),
      ...productList.map((product) => totals[product] || 0),
      totalItems,
      // Legacy dollar Float from getUnitReport; kept numeric so the workbook
      // stays analyzable until Slice 6 retires the report.
      seller.totalSales,
    ];
  });

  const { grandTotals, grandTotalItems } = calculateGrandTotals(report, productList);
  const totalsRow = [
    sanitizeReportValue('Total'),
    // grandTotals is pre-initialized for every product; no fallback needed.
    ...productList.map((product) => grandTotals[product]),
    grandTotalItems,
    report.totalSales,
  ];

  const sheetData = [headerRow, ...dataRows, totalsRow];
  const sheet = XLSX.utils.aoa_to_sheet(sheetData);
  XLSX.utils.book_append_sheet(wb, sheet, 'Seller Report');

  const fileName = `${report.unitType}_${report.unitNumber}_${report.campaignName}_${report.campaignYear}_Seller_Report.xlsx`;
  XLSX.writeFile(wb, fileName);
};

const buildOrderDetailsWorkbook = async (report: UnitReport, allOrders: SellerOrder[], allProducts: string[]) => {
  const XLSX = await import('xlsx');

  const wb = XLSX.utils.book_new();

  const headerRow = ['Scout', 'Customer', ...allProducts, 'Total'].map(sanitizeReportValue);

  const dataRows = allOrders.map((order) => {
    const productQuantities = allProducts.map((product) => {
      const totalQuantity = order.lineItems
        .filter((li) => li.productName === product)
        .reduce((sum, item) => sum + item.quantity, 0);
      return totalQuantity || '';
    });

    return [
      sanitizeReportValue(order.sellerName),
      sanitizeReportValue(order.customerName),
      ...productQuantities,
      // Legacy dollar Float from getUnitReport; kept numeric so the workbook
      // stays analyzable until Slice 6 retires the report.
      order.totalAmount,
    ];
  });

  const productTotals = calculateProductTotalsForOrders(allOrders);
  const totalsRow = [
    sanitizeReportValue('Total'),
    sanitizeReportValue(''),
    // productTotals covers every product in allProducts (both derive from the
    // same orders), so no fallback is needed.
    ...allProducts.map((product) => productTotals[product]),
    report.totalSales,
  ];

  const sheetData = [headerRow, ...dataRows, totalsRow];
  const sheet = XLSX.utils.aoa_to_sheet(sheetData);
  XLSX.utils.book_append_sheet(wb, sheet, 'Order Details');

  const fileName = `${report.unitType}_${report.unitNumber}_${report.campaignName}_${report.campaignYear}_Order_Details.xlsx`;
  XLSX.writeFile(wb, fileName);
};

interface CampaignSelectorProps {
  profiles: MyProfile[];
  profilesLoading: boolean;
  campaigns: GqlCampaign[];
  campaignsLoading: boolean;
  selectedProfileId: string;
  selectedCampaign: GqlCampaign | undefined;
  onSelectProfile: (profileId: string) => void;
  onSelectCampaign: (campaignId: string) => void;
  onGenerate: () => void;
  canGenerate: boolean;
  loadingReport: boolean;
}

const CampaignSelectorCard: React.FC<CampaignSelectorProps> = ({
  profiles,
  profilesLoading,
  campaigns,
  campaignsLoading,
  selectedProfileId,
  selectedCampaign,
  onSelectProfile,
  onSelectCampaign,
  onGenerate,
  canGenerate,
  loadingReport,
}) => {
  if (profilesLoading) {
    return (
      <CampaignSelectorShell>
        <CircularProgress />
      </CampaignSelectorShell>
    );
  }

  if (!profiles.length) {
    return (
      <CampaignSelectorShell>
        <Alert severity="info">
          You don't have any seller profiles yet. Create a profile to start generating reports.
        </Alert>
      </CampaignSelectorShell>
    );
  }

  return (
    <CampaignSelectorShell>
      <CampaignSelectorForm
        profiles={profiles}
        selectedProfileId={selectedProfileId}
        campaigns={campaigns}
        campaignsLoading={campaignsLoading}
        selectedCampaign={selectedCampaign}
        onSelectProfile={onSelectProfile}
        onSelectCampaign={onSelectCampaign}
        onGenerate={onGenerate}
        canGenerate={canGenerate}
        loadingReport={loadingReport}
      />
    </CampaignSelectorShell>
  );
};

const CampaignSelectorShell: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <Paper sx={{ p: 3 }}>
    <Stack spacing={2}>
      <Typography variant="h6">Select Campaign</Typography>
      {children}
    </Stack>
  </Paper>
);

const CampaignSelectorForm: React.FC<{
  profiles: MyProfile[];
  selectedProfileId: string;
  campaigns: GqlCampaign[];
  campaignsLoading: boolean;
  selectedCampaign: GqlCampaign | undefined;
  onSelectProfile: (profileId: string) => void;
  onSelectCampaign: (campaignId: string) => void;
  onGenerate: () => void;
  canGenerate: boolean;
  loadingReport: boolean;
}> = ({
  profiles,
  selectedProfileId,
  campaigns,
  campaignsLoading,
  selectedCampaign,
  onSelectProfile,
  onSelectCampaign,
  onGenerate,
  canGenerate,
  loadingReport,
}) => (
  <Stack spacing={2}>
    <ProfileSelectField
      profiles={profiles}
      selectedProfileId={selectedProfileId}
      onSelectProfile={onSelectProfile}
    />

    <CampaignSelectField
      campaigns={campaigns}
      campaignsLoading={campaignsLoading}
      profileSelected={selectedProfileId !== ''}
      selectedCampaignId={getSelectedCampaignId(selectedCampaign)}
      onSelectCampaign={onSelectCampaign}
    />

    {selectedCampaign ? <CampaignDetails campaign={selectedCampaign} /> : null}

    <GenerateReportButton onGenerate={onGenerate} canGenerate={canGenerate} loadingReport={loadingReport} />
  </Stack>
);

const GenerateReportButton: React.FC<{
  onGenerate: () => void;
  canGenerate: boolean;
  loadingReport: boolean;
}> = ({ onGenerate, canGenerate, loadingReport }) => (
  <Button
    variant="contained"
    onClick={onGenerate}
    disabled={!canGenerate || loadingReport}
    startIcon={loadingReport ? <CircularProgress size={20} /> : <ReportIcon />}
  >
    {loadingReport ? 'Generating...' : 'Generate Report'}
  </Button>
);

const ProfileSelectField: React.FC<{
  profiles: MyProfile[];
  selectedProfileId: string;
  onSelectProfile: (profileId: string) => void;
}> = ({ profiles, selectedProfileId, onSelectProfile }) => (
  <TextField
    select
    label="Profile"
    value={selectedProfileId}
    onChange={(event) => onSelectProfile(event.target.value)}
    helperText="Select a profile to view its campaigns"
    fullWidth
  >
    {profiles.map((profile) => (
      <MenuItem key={profile.profileId} value={profile.profileId}>
        {profile.sellerName}
      </MenuItem>
    ))}
  </TextField>
);

const CampaignSelectField: React.FC<{
  campaigns: GqlCampaign[];
  campaignsLoading: boolean;
  /** Nothing to list until a profile is chosen; the field stays hidden. */
  profileSelected: boolean;
  selectedCampaignId: string;
  onSelectCampaign: (campaignId: string) => void;
}> = ({ campaigns, campaignsLoading, profileSelected, selectedCampaignId, onSelectCampaign }) => {
  if (!profileSelected) return null;

  if (campaignsLoading) {
    return (
      <Box display="flex" justifyContent="center" py={1}>
        <CircularProgress size={24} />
      </Box>
    );
  }

  if (!campaigns.length) {
    return <Alert severity="info">This profile has no active campaigns yet.</Alert>;
  }

  return (
    <TextField
      select
      label="Campaign"
      value={selectedCampaignId}
      onChange={(event) => onSelectCampaign(event.target.value)}
      helperText="Select a campaign to view its sales report"
      fullWidth
    >
      {campaigns.map((campaign) => (
        <MenuItem key={campaign.campaignId} value={campaign.campaignId}>
          {getCampaignLabel(campaign)}
        </MenuItem>
      ))}
    </TextField>
  );
};

const CampaignDetails: React.FC<{ campaign: GqlCampaign }> = ({ campaign }) => (
  <Paper variant="outlined" sx={{ p: 2, bgcolor: 'grey.50' }}>
    <Typography variant="subtitle2" gutterBottom>
      Campaign Details:
    </Typography>
    <Stack spacing={0.5}>
      <Typography variant="body2">
        <strong>Unit:</strong> {campaign.unitType} {campaign.unitNumber}
      </Typography>
      <Typography variant="body2">
        <strong>Location:</strong> {campaign.city}, {campaign.state}
      </Typography>
      <Typography variant="body2">
        <strong>Campaign:</strong> {campaign.campaignName} {campaign.campaignYear}
      </Typography>
    </Stack>
  </Paper>
);

const ReportSummaryChips: React.FC<{ report: UnitReport }> = ({ report }) => (
  <Stack direction="row" spacing={2} flexWrap="wrap">
    <Chip label={`${report.sellers.length} Sellers`} color="primary" variant="outlined" />
    <Chip label={`${report.totalOrders} Orders`} color="secondary" variant="outlined" />
    <Chip label={`${formatLegacyDollars(report.totalSales)} Total Sales`} color="success" variant="outlined" />
  </Stack>
);

const ReportViewSelector: React.FC<{
  view: ReportView;
  onChange: (view: ReportView) => void;
}> = ({ view, onChange }) => (
  <Stack direction="row" spacing={1} flexWrap="wrap">
    <Button variant={view === 'unit' ? 'contained' : 'outlined'} onClick={() => onChange('unit')}>
      Unit Summary
    </Button>
    <Button variant={view === 'summary' ? 'contained' : 'outlined'} onClick={() => onChange('summary')}>
      Seller Report
    </Button>
    <Button variant={view === 'detailed' ? 'contained' : 'outlined'} onClick={() => onChange('detailed')}>
      Order Details
    </Button>
  </Stack>
);

const SellerReportSection: React.FC<{
  report: UnitReport;
  productList: string[];
  onExport: () => void;
}> = ({ report, productList, onExport }) => (
  <Paper sx={{ p: { xs: 1.5, sm: 3 } }}>
    <Box
      sx={{
        display: 'flex',
        justifyContent: 'space-between',
        alignItems: 'center',
        mb: 2,
      }}
    >
      <Typography variant="h6">Seller Report</Typography>
      <Button size="small" variant="outlined" startIcon={<DownloadIcon />} onClick={onExport}>
        Export to Excel
      </Button>
    </Box>
    <TableContainer sx={{ overflowX: 'auto' }}>
      <Table size="small">
        <TableHead>
          <TableRow sx={{ bgcolor: 'grey.100' }}>
            <TableCell>
              <strong>Scout</strong>
            </TableCell>
            {productList.map((productName) => (
              <TableCell key={productName} align="center">
                <strong>{productName}</strong>
              </TableCell>
            ))}
            <TableCell align="center">
              <strong>Total Items</strong>
            </TableCell>
            <TableCell align="right">
              <strong>Total Sales</strong>
            </TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {report.sellers.map((seller) => {
            const { totals, totalItems } = calculateSellerProductTotals(seller, productList);
            return (
              <TableRow key={seller.profileId}>
                <TableCell>{seller.sellerName}</TableCell>
                {productList.map((productName) => (
                  <TableCell key={productName} align="center">
                    {totals[productName] || 0}
                  </TableCell>
                ))}
                <TableCell align="center">
                  <strong>{totalItems}</strong>
                </TableCell>
                <TableCell align="right">{formatLegacyDollars(seller.totalSales)}</TableCell>
              </TableRow>
            );
          })}
          <SellerTotalsRow report={report} productList={productList} />
        </TableBody>
      </Table>
    </TableContainer>
  </Paper>
);

const SellerTotalsRow: React.FC<{
  report: UnitReport;
  productList: string[];
}> = ({ report, productList }) => {
  const { grandTotals, grandTotalItems } = calculateGrandTotals(report, productList);
  return (
    <TableRow sx={{ bgcolor: 'grey.100' }}>
      <TableCell>
        <strong>Total</strong>
      </TableCell>
      {productList.map((productName) => (
        <TableCell key={productName} align="center">
          <strong>{grandTotals[productName]}</strong>
        </TableCell>
      ))}
      <TableCell align="center">
        <strong>{grandTotalItems}</strong>
      </TableCell>
      <TableCell align="right">
        <strong>{formatLegacyDollars(report.totalSales)}</strong>
      </TableCell>
    </TableRow>
  );
};

const OrderDetailsSection: React.FC<{
  report: UnitReport;
  allOrders: SellerOrder[];
  allProducts: string[];
  onExport: () => void;
}> = ({ report, allOrders, allProducts, onExport }) => (
  <Paper sx={{ p: { xs: 1.5, sm: 3 } }}>
    <Box
      sx={{
        display: 'flex',
        justifyContent: 'space-between',
        alignItems: 'center',
        mb: 2,
      }}
    >
      <Typography variant="h6">All Orders</Typography>
      <Button size="small" variant="outlined" startIcon={<DownloadIcon />} onClick={onExport}>
        Export to Excel
      </Button>
    </Box>
    <TableContainer sx={{ overflowX: 'auto' }}>
      <Table size="small">
        <TableHead>
          <TableRow sx={{ bgcolor: 'grey.100' }}>
            <TableCell>
              <strong>Scout</strong>
            </TableCell>
            <TableCell>
              <strong>Customer</strong>
            </TableCell>
            {allProducts.map((product) => (
              <TableCell key={product} align="center">
                <strong>{product}</strong>
              </TableCell>
            ))}
            <TableCell align="right">
              <strong>Total</strong>
            </TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {allOrders.map((order) => (
            <TableRow key={order.orderId}>
              <TableCell>{order.sellerName}</TableCell>
              <TableCell>{order.customerName}</TableCell>
              {allProducts.map((product) => {
                const totalQuantity = order.lineItems
                  .filter((line) => line.productName === product)
                  .reduce((sum, item) => sum + item.quantity, 0);
                return (
                  <TableCell key={product} align="center">
                    {totalQuantity > 0 ? totalQuantity : '-'}
                  </TableCell>
                );
              })}
              <TableCell align="right" sx={{ fontWeight: 'bold' }}>
                {formatLegacyDollars(order.totalAmount)}
              </TableCell>
            </TableRow>
          ))}
          <OrderTotalsRow report={report} allOrders={allOrders} allProducts={allProducts} />
        </TableBody>
      </Table>
    </TableContainer>
  </Paper>
);

const OrderTotalsRow: React.FC<{
  report: UnitReport;
  allOrders: SellerOrder[];
  allProducts: string[];
}> = ({ report, allOrders, allProducts }) => {
  const productTotals = calculateProductTotalsForOrders(allOrders);
  return (
    <TableRow sx={{ bgcolor: 'grey.100' }}>
      <TableCell colSpan={2}>
        <strong>Total</strong>
      </TableCell>
      {allProducts.map((product) => (
        <TableCell key={product} align="center">
          <strong>{productTotals[product]}</strong>
        </TableCell>
      ))}
      <TableCell align="right">
        <strong>{formatLegacyDollars(report.totalSales)}</strong>
      </TableCell>
    </TableRow>
  );
};

const UnitSummarySection: React.FC<{
  report: UnitReport;
  totalItems: number;
  topSellers: UnitSellerSummary[];
}> = ({ report, totalItems, topSellers }) => (
  <Paper sx={{ p: 3 }}>
    <Stack spacing={3}>
      <Typography variant="h6">Unit Overview</Typography>

      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={3}>
        <Box flex={1}>
          <Typography variant="body2" color="text.secondary">
            Total Sellers
          </Typography>
          <Typography variant="h4">{report.sellers.length}</Typography>
        </Box>
        <Box flex={1}>
          <Typography variant="body2" color="text.secondary">
            Total Orders
          </Typography>
          <Typography variant="h4">{report.totalOrders}</Typography>
        </Box>
        <Box flex={1}>
          <Typography variant="body2" color="text.secondary">
            Total Items
          </Typography>
          <Typography variant="h4">{totalItems}</Typography>
        </Box>
        <Box flex={1}>
          <Typography variant="body2" color="text.secondary">
            Total Sales
          </Typography>
          <Typography variant="h4" color="success.main">
            {formatLegacyDollars(report.totalSales)}
          </Typography>
        </Box>
        <Box flex={1}>
          <Typography variant="body2" color="text.secondary">
            Avg per Seller
          </Typography>
          <Typography variant="h4">
            {formatLegacyDollars(report.sellers.length > 0 ? report.totalSales / report.sellers.length : 0)}
          </Typography>
        </Box>
      </Stack>

      <Typography variant="h6" sx={{ mt: 2 }}>
        Top Sellers
      </Typography>
      <TableContainer sx={{ width: '100%', overflowX: 'auto' }}>
        <Table>
          <TableHead>
            <TableRow>
              <TableCell>Rank</TableCell>
              <TableCell>Seller</TableCell>
              <TableCell align="right">Items</TableCell>
              <TableCell align="right">Sales</TableCell>
              <TableCell align="right">% of Total</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {topSellers.map((seller, idx) => {
              const sellerItems = seller.orders.reduce((orderSum, order) => {
                return orderSum + order.lineItems.reduce((itemSum, item) => itemSum + item.quantity, 0);
              }, 0);

              return (
                <TableRow key={seller.profileId}>
                  <TableCell>{idx + 1}</TableCell>
                  <TableCell>{seller.sellerName}</TableCell>
                  <TableCell align="right">{sellerItems}</TableCell>
                  <TableCell align="right">{formatLegacyDollars(seller.totalSales)}</TableCell>
                  <TableCell align="right">
                    {report.totalSales > 0 ? ((seller.totalSales / report.totalSales) * 100).toFixed(1) : '0.0'}%
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </TableContainer>
    </Stack>
  </Paper>
);

export const CampaignReportsPage: React.FC = () => {
  const {
    profiles,
    profilesLoading,
    campaigns,
    campaignsLoading,
    selectedProfileId,
    selectedCampaign,
    canGenerateReport,
    onSelectProfile,
    onSelectCampaign,
    report,
    loading,
    error,
    reportView,
    setReportView,
    productList,
    allOrders,
    allProducts,
    totalItems,
    topSellers,
    handleGenerateReport,
    handleExportSellerReport,
    handleExportOrderDetails,
    snackbarMessage,
    snackbarOpen,
    snackbarKey,
    closeSnackbar,
  } = useCampaignReportState();

  return (
    <Box sx={{ p: 3 }}>
      <Stack spacing={3}>
        <PageHeader
          title="Campaign Reports"
          subtitle="View aggregated sales data for the campaigns on your profiles"
          icon={ReportIcon}
        />

        <CampaignSelectorCard
          profiles={profiles}
          profilesLoading={profilesLoading}
          campaigns={campaigns}
          campaignsLoading={campaignsLoading}
          selectedProfileId={selectedProfileId}
          selectedCampaign={selectedCampaign}
          onSelectProfile={onSelectProfile}
          onSelectCampaign={onSelectCampaign}
          onGenerate={handleGenerateReport}
          canGenerate={canGenerateReport}
          loadingReport={loading}
        />

        {error ? <Alert severity="error">Error loading report: {error.message}</Alert> : null}

        <ReportPanels
          report={report}
          reportView={reportView}
          onChangeView={setReportView}
          productList={productList}
          allOrders={allOrders}
          allProducts={allProducts}
          totalItems={totalItems}
          topSellers={topSellers}
          onExportSellerReport={handleExportSellerReport}
          onExportOrderDetails={handleExportOrderDetails}
        />
      </Stack>

      <Snackbar
        key={snackbarKey}
        open={snackbarOpen}
        autoHideDuration={4000}
        onClose={closeSnackbar}
        message={snackbarMessage}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }}
      />
    </Box>
  );
};

const useCampaignReportState = () => {
  const [reportView, setReportView] = useState<ReportView>('unit');

  const {
    profiles,
    profilesLoading,
    campaigns,
    campaignsLoading,
    selectedProfileId,
    selectedCampaign,
    canGenerateReport,
    onSelectProfile,
    onSelectCampaign,
  } = useCampaignSelection();

  const { report, loading, error, refetch } = useUnitReport(selectedCampaign, canGenerateReport);
  const { productList, allOrders, allProducts, totalItems, topSellers } = useReportDerivatives(report);

  const { message, open, key, show, close } = useSnackbar();

  const { handleGenerateReport, handleExportSellerReport, handleExportOrderDetails } = useReportActions({
    canGenerateReport,
    refetch,
    report,
    productList,
    allOrders,
    allProducts,
    showSnackbar: show,
  });

  return {
    profiles,
    profilesLoading,
    campaigns,
    campaignsLoading,
    selectedProfileId,
    selectedCampaign,
    canGenerateReport,
    onSelectProfile,
    onSelectCampaign,
    report,
    loading,
    error,
    reportView,
    setReportView,
    productList,
    allOrders,
    allProducts,
    totalItems,
    topSellers,
    handleGenerateReport,
    handleExportSellerReport,
    handleExportOrderDetails,
    snackbarMessage: message,
    snackbarOpen: open,
    snackbarKey: key,
    closeSnackbar: close,
  };
};

const useCampaignSelection = () => {
  const [selectedProfileId, setSelectedProfileId] = useState<string>('');
  const [selectedCampaignId, setSelectedCampaignId] = useState<string>('');

  const { data: profilesData, loading: profilesLoading } = useQuery<{
    listMyProfiles: { profiles: MyProfile[] };
  }>(LIST_MY_PROFILES);

  const profiles = getProfiles(profilesData);

  // Auto-select the only profile so single-profile users land on its campaigns.
  useEffect(() => {
    if (profiles.length === 1 && !selectedProfileId) {
      setSelectedProfileId(profiles[0].profileId);
    }
  }, [profiles, selectedProfileId]);

  const selectedProfile = profiles.find((profile) => profile.profileId === selectedProfileId);
  const selectedProfileKey = getSelectedProfileId(selectedProfile);

  const { data: campaignsData, loading: campaignsLoading } = useQuery<{
    listCampaignsByProfile: { campaigns: GqlCampaign[] };
  }>(LIST_CAMPAIGNS_BY_PROFILE, {
    variables: { profileId: selectedProfileKey },
    skip: !selectedProfile,
  });

  const campaigns = getActiveCampaigns(campaignsData);

  // A campaign selected on a previous profile is not valid here; clearing the
  // selection lets the auto-select below re-fire for the new profile.
  useEffect(() => {
    setSelectedCampaignId('');
  }, [selectedProfileKey]);

  // Auto-select the only active campaign of the selected profile.
  useEffect(() => {
    if (campaigns.length === 1 && !selectedCampaignId) {
      setSelectedCampaignId(campaigns[0].campaignId);
    }
  }, [campaigns, selectedCampaignId]);

  const selectedCampaign = campaigns.find((campaign) => campaign.campaignId === selectedCampaignId);

  return {
    profiles,
    profilesLoading,
    campaigns,
    campaignsLoading,
    selectedProfileId,
    selectedCampaign,
    canGenerateReport: campaignHasUnitIdentity(selectedCampaign),
    onSelectProfile: setSelectedProfileId,
    onSelectCampaign: setSelectedCampaignId,
  };
};

// Helper: Extract unit report variables from campaign
const getUnitReportVariables = (campaign: GqlCampaign | undefined) => {
  if (!campaign) {
    return {
      unitType: undefined,
      unitNumber: undefined,
      city: undefined,
      state: undefined,
      campaignName: undefined,
      campaignYear: undefined,
      catalogId: undefined,
    };
  }
  return {
    unitType: campaign.unitType,
    unitNumber: campaign.unitNumber,
    city: campaign.city,
    state: campaign.state,
    campaignName: campaign.campaignName,
    campaignYear: campaign.campaignYear,
    catalogId: campaign.catalogId,
  };
};

const useUnitReport = (selectedCampaign: GqlCampaign | undefined, canGenerateReport: boolean) => {
  const variables = getUnitReportVariables(selectedCampaign);
  const { data, loading, error, refetch } = useQuery<{
    getUnitReport: UnitReport;
  }>(GET_UNIT_REPORT, {
    variables,
    skip: !canGenerateReport,
  });

  return { report: data?.getUnitReport, loading, error, refetch };
};

const useReportDerivatives = (report: UnitReport | undefined) =>
  useMemo(() => {
    const productList = getProductList(report);
    const allOrders = getAllOrders(report);

    return {
      productList,
      allOrders,
      allProducts: productList,
      totalItems: calculateTotalItems(report),
      topSellers: getTopSellers(report),
    };
  }, [report]);

// Helper: Create generate report handler
const createGenerateHandler = (canGenerate: boolean, refetch: () => Promise<unknown>) => {
  if (!canGenerate) return;
  void refetch();
};

// Helper: Create export seller report handler
const createExportSellerHandler = async (
  report: UnitReport | undefined,
  productList: string[],
  showSnackbar: (message: string) => void,
) => {
  if (!report || !productList.length) return;
  try {
    await buildSellerReportWorkbook(report, productList);
  } catch (err) {
    if (import.meta.env.DEV) {
      console.error('Failed to download seller report:', err);
    }
    showSnackbar('Failed to download Excel file. Please try again.');
  }
};

const hasRequiredOrderData = (
  report: UnitReport | undefined,
  allOrders: SellerOrder[],
  allProducts: string[],
): boolean => Boolean(report && allOrders.length && allProducts.length);

// Helper: Create export order details handler
const createExportOrderHandler = async (
  report: UnitReport | undefined,
  allOrders: SellerOrder[],
  allProducts: string[],
  showSnackbar: (message: string) => void,
) => {
  if (!hasRequiredOrderData(report, allOrders, allProducts) || !report) return;
  try {
    await buildOrderDetailsWorkbook(report, allOrders, allProducts);
  } catch (err) {
    if (import.meta.env.DEV) {
      console.error('Failed to download order details:', err);
    }
    showSnackbar('Failed to download Excel file. Please try again.');
  }
};

const useReportActions = ({
  canGenerateReport,
  refetch,
  report,
  productList,
  allOrders,
  allProducts,
  showSnackbar,
}: {
  canGenerateReport: boolean;
  refetch: () => Promise<unknown>;
  report: UnitReport | undefined;
  productList: string[];
  allOrders: SellerOrder[];
  allProducts: string[];
  showSnackbar: (message: string) => void;
}) => {
  const handleGenerateReport = useCallback(
    () => createGenerateHandler(canGenerateReport, refetch),
    [canGenerateReport, refetch],
  );

  const handleExportSellerReport = useCallback(() => {
    void createExportSellerHandler(report, productList, showSnackbar);
  }, [productList, report, showSnackbar]);

  const handleExportOrderDetails = useCallback(() => {
    void createExportOrderHandler(report, allOrders, allProducts, showSnackbar);
  }, [allOrders, allProducts, report, showSnackbar]);

  return {
    handleGenerateReport,
    handleExportSellerReport,
    handleExportOrderDetails,
  };
};

const ReportPanels: React.FC<{
  report?: UnitReport;
  reportView: ReportView;
  onChangeView: (view: ReportView) => void;
  productList: string[];
  allOrders: SellerOrder[];
  allProducts: string[];
  totalItems: number;
  topSellers: UnitSellerSummary[];
  onExportSellerReport: () => void;
  onExportOrderDetails: () => void;
}> = ({
  report,
  reportView,
  onChangeView,
  productList,
  allOrders,
  allProducts,
  totalItems,
  topSellers,
  onExportSellerReport,
  onExportOrderDetails,
}) => {
  if (!report) return null;

  const hasSellers = report.sellers.length > 0;

  return (
    <>
      <ReportHeaderCard report={report} hasSellers={hasSellers} />
      {hasSellers ? (
        <ReportViewContent
          report={report}
          reportView={reportView}
          onChangeView={onChangeView}
          productList={productList}
          allOrders={allOrders}
          allProducts={allProducts}
          totalItems={totalItems}
          topSellers={topSellers}
          onExportSellerReport={onExportSellerReport}
          onExportOrderDetails={onExportOrderDetails}
        />
      ) : null}
    </>
  );
};

const ReportHeaderCard: React.FC<{
  report: UnitReport;
  hasSellers: boolean;
}> = ({ report, hasSellers }) => (
  <Paper sx={{ p: 3 }}>
    <Stack spacing={2}>
      <Typography variant="h5" sx={{ wordBreak: 'break-word' }}>
        {report.unitType} {report.unitNumber} - {report.campaignName} {report.campaignYear}
      </Typography>
      <ReportSummaryChips report={report} />
      {!hasSellers && (
        <Alert severity="info">
          No sales data found for this unit in {report.campaignYear}. Make sure sellers have set their unit type and
          number on their profiles.
        </Alert>
      )}
    </Stack>
  </Paper>
);

const ReportViewContent: React.FC<{
  report: UnitReport;
  reportView: ReportView;
  onChangeView: (view: ReportView) => void;
  productList: string[];
  allOrders: SellerOrder[];
  allProducts: string[];
  totalItems: number;
  topSellers: UnitSellerSummary[];
  onExportSellerReport: () => void;
  onExportOrderDetails: () => void;
}> = ({
  report,
  reportView,
  onChangeView,
  productList,
  allOrders,
  allProducts,
  totalItems,
  topSellers,
  onExportSellerReport,
  onExportOrderDetails,
}) => {
  const viewContent: Record<ReportView, React.ReactNode> = {
    summary: <SellerReportSection report={report} productList={productList} onExport={onExportSellerReport} />,
    detailed: (
      <OrderDetailsSection
        report={report}
        allOrders={allOrders}
        allProducts={allProducts}
        onExport={onExportOrderDetails}
      />
    ),
    unit: <UnitSummarySection report={report} totalItems={totalItems} topSellers={topSellers} />,
  };

  return (
    <>
      <ReportViewSelector view={reportView} onChange={onChangeView} />
      {viewContent[reportView]}
    </>
  );
};
