/**
 * JoinUnitCampaignPage - Join a Show & Sell unit campaign with its join code
 *
 * A thin host for the shared join workflow (`UnitCampaignJoinFlow`), which is
 * also rendered by the Accept Invite page's Unit Campaign Invite mode — the
 * join logic lives in exactly one place. The page reads the optional join code
 * from the clean path segment `/join/:code` (zero query strings) and hands it
 * to the workflow as the pre-filled, auto-looked-up join code, so invite-style
 * links (including the unit campaign's join QR code) land straight on the
 * campaign details. Legacy `/join?code=...` links — printed QRs minted before
 * the clean-URL rollout — are silently redirected into the canonical path, so
 * they keep working forever.
 *
 * The workflow itself shows what the caller would be joining (unit, campaign,
 * catalog, active status), lets them pick one of their accessible Scout
 * profiles — owned, or shared with WRITE access — and activates one Join
 * Campaign action. The server provisions or selects the profile's seller
 * campaign deterministically, so the page never shows a seller-campaign
 * picker or a create-campaign flow, and every join carries an idempotency key
 * so a retried request replays the original join.
 */

import React from 'react';
import { Navigate, useParams, useSearchParams } from 'react-router-dom';
import { Container } from '@mui/material';
import { PageHeader } from '../components/PageHeader';
import { UnitCampaignJoinFlow } from '../components/units/UnitCampaignJoinFlow';

export const JoinUnitCampaignPage: React.FC = () => {
  const { code: pathCode } = useParams<{ code?: string }>();
  const [searchParams] = useSearchParams();
  const legacyCode = (searchParams.get('code') ?? '').trim();

  // Legacy ?code= links keep working: redirect once, silently, into the
  // canonical /join/:code path (replace, so Back does not bounce between the
  // two spellings).
  if (!pathCode && legacyCode !== '') {
    return <Navigate to={`/join/${encodeURIComponent(legacyCode)}`} replace />;
  }

  return (
    <Container maxWidth="sm" sx={{ py: 3 }}>
      <PageHeader
        title="Join a Unit Campaign"
        subtitle="Enter the join code your unit administrator shared, pick your Scout profile, and join"
      />
      <UnitCampaignJoinFlow initialCode={pathCode ?? ''} />
    </Container>
  );
};
