/**
 * UnitCampaignJoinInviteDialog - the unit admin's join-invite presentation.
 *
 * Opens per unit campaign from the Campaigns section and shows everything a
 * unit administrator needs to share the campaign: a scannable QR code that
 * encodes the canonical invite URL (`{origin}/join/{joinCode}` — a clean
 * slash-based path with zero query strings, the same URL `buildJoinInviteUrl`
 * mints, so the QR, the visible code, and the copied link all describe one
 * destination), the visible join code, and Copy Code / Copy Link actions. An
 * inactive campaign gets a warning: the QR still works as a reference, but the
 * join page refuses the code until the campaign is reactivated.
 */

import React from 'react';
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Stack,
  Typography,
} from '@mui/material';
import { ContentCopy as CopyIcon } from '@mui/icons-material';

import { useQrDataUrl } from '../../hooks/useQrDataUrl';
import { buildJoinInviteUrl } from '../../lib/unitCampaignJoin';
import type { GqlUnitFieldsFragment } from '../../types';

/** One unit campaign, as fetched by the unit fragment. */
export type UnitCampaign = GqlUnitFieldsFragment['campaigns'][number];

export interface UnitCampaignJoinInviteDialogProps {
  /** The campaign whose join invite is presented; null keeps the dialog closed. */
  campaign: UnitCampaign | null;
  onClose: () => void;
}

// Stable identity: the QR hook's effect depends on the options object, so a
// fresh literal per render would regenerate the QR on every render.
const DIALOG_QR_OPTIONS = { width: 220, margin: 2 };

/** Copies text to the clipboard without awaiting the (fire-and-forget) write. */
const copyToClipboard = (text: string): void => {
  void navigator.clipboard.writeText(text);
};

/** The canonical invite URL for a join code, anchored at the site's origin. */
const getJoinInviteUrl = (joinCode: string): string => buildJoinInviteUrl(window.location.origin, joinCode);

/** Deterministic alt text so the QR image is identifiable in tests. */
const qrAltText = (campaign: UnitCampaign): string =>
  `Join invite QR code for ${campaign.campaignName} (${campaign.campaignYear})`;

/** The QR preview: an alert only for an actual generation failure, a spinner
 * while generating OR before the hook has produced a data URL (the initial
 * frame is loading=false + data=null, which must not flash the error), and the
 * image once the data URL arrives. */
const QrPreview: React.FC<{ campaign: UnitCampaign; url: string }> = ({ campaign, url }) => {
  const { qrDataUrl, loading, error } = useQrDataUrl(url, DIALOG_QR_OPTIONS);
  if (error !== null) {
    return (
      <Alert severity="error" sx={{ width: '100%' }}>
        The QR code could not be generated. Copy the join code or link instead.
      </Alert>
    );
  }
  if (loading || qrDataUrl === null) {
    return (
      <Stack alignItems="center" sx={{ width: 220, height: 220, justifyContent: 'center' }}>
        <CircularProgress />
      </Stack>
    );
  }
  return (
    <Box
      component="img"
      src={qrDataUrl}
      alt={qrAltText(campaign)}
      sx={{ width: 220, height: 220, display: 'block' }}
    />
  );
};

const JoinCodeBlock: React.FC<{ joinCode: string }> = ({ joinCode }) => (
  <Stack spacing={0.5}>
    <Typography variant="caption" color="text.secondary">
      Join code
    </Typography>
    <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
      <Typography variant="h6" sx={{ fontFamily: 'monospace' }}>
        {joinCode}
      </Typography>
      <Button size="small" startIcon={<CopyIcon />} onClick={() => copyToClipboard(joinCode)}>
        Copy Code
      </Button>
    </Stack>
  </Stack>
);

const InviteUrlBlock: React.FC<{ url: string }> = ({ url }) => (
  <Stack spacing={0.5}>
    <Typography variant="caption" color="text.secondary">
      Invite link (encoded in the QR code)
    </Typography>
    <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
      <Typography variant="body2" sx={{ fontFamily: 'monospace', wordBreak: 'break-all' }}>
        {url}
      </Typography>
      <Button size="small" startIcon={<CopyIcon />} onClick={() => copyToClipboard(url)}>
        Copy Link
      </Button>
    </Stack>
  </Stack>
);

export const UnitCampaignJoinInviteDialog: React.FC<UnitCampaignJoinInviteDialogProps> = ({ campaign, onClose }) => (
  <Dialog open={campaign !== null} onClose={onClose} fullWidth>
    {campaign && (
      <>
        <DialogTitle>Join Invite</DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ pt: 1 }}>
            {!campaign.isActive && (
              <Alert severity="warning">
                This campaign is inactive. Sellers cannot join until it is reactivated.
              </Alert>
            )}
            <Typography variant="body2" color="text.secondary">
              Share this with a Scout: scanning the QR code opens the join page with the code filled in, or copy
              the code or link below.
            </Typography>
            <Stack alignItems="center" sx={{ py: 1 }}>
              <QrPreview campaign={campaign} url={getJoinInviteUrl(campaign.joinCode)} />
            </Stack>
            <JoinCodeBlock joinCode={campaign.joinCode} />
            <InviteUrlBlock url={getJoinInviteUrl(campaign.joinCode)} />
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={onClose}>Close</Button>
        </DialogActions>
      </>
    )}
  </Dialog>
);
