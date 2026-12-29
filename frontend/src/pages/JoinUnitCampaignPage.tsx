/**
 * JoinUnitCampaignPage - Join a Show & Sell unit campaign with its join code
 *
 * A thin host for the shared join workflow (`UnitCampaignJoinFlow`), which is
 * also rendered by the Accept Invite page's Unit Campaign Invite mode — the
 * join logic lives in exactly one place. The page reads the optional
 * `?code=<joinCode>` URL parameter and hands it to the workflow as the
 * pre-filled, auto-looked-up join code, so invite-style links (including the
 * unit campaign's join QR code) land straight on the campaign details.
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
import { useSearchParams } from 'react-router-dom';
import { Container } from '@mui/material';
import { PageHeader } from '../components/PageHeader';
import { UnitCampaignJoinFlow } from '../components/units/UnitCampaignJoinFlow';

export const JoinUnitCampaignPage: React.FC = () => {
  const [searchParams] = useSearchParams();
  const urlCode = searchParams.get('code') ?? '';

  return (
    <Container maxWidth="sm" sx={{ py: 3 }}>
      <PageHeader
        title="Join a Unit Campaign"
        subtitle="Enter the join code your unit administrator shared, pick your Scout profile, and join"
      />
      <UnitCampaignJoinFlow initialCode={urlCode} />
    </Container>
  );
};
