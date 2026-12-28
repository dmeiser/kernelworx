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
 * catalog, active status), lets them link one of their accessible Scout
 * profiles — owned, or shared with WRITE access — and one of that profile's
 * campaigns, offers to create the required seller campaign when the profile
 * has none on the unit campaign's catalog, and carries an idempotency key on
 * every join so a retried request replays the original join.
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
      <PageHeader title="Join a Unit Campaign" subtitle="Enter the join code your unit administrator shared" />
      <UnitCampaignJoinFlow initialCode={urlCode} />
    </Container>
  );
};
