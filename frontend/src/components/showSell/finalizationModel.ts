import type { CashDraft, ReturnDraft } from '../../lib/finalization';
import { SHOW_AND_SELL_PAGE_SIZE } from '../../lib/showSell';
import { isOversizedWriteError, isStaleVersionError, refreshQuery } from '../../lib/units';
import type { GqlFinalizationPreviewFieldsFragment, GqlFinalizeShowAndSellMutation, GqlUpdateShowAndSellRoundingDraftMutation, GqlReopenShowAndSellMutation, GqlShowAndSellAdminFieldsFragment, GqlShowAndSellFinalizationFieldsFragment, GqlShowAndSellFinalizationSummaryFieldsFragment, GqlShowAndSellStatus } from '../../types/graphql-generated';

export type Event = GqlShowAndSellAdminFieldsFragment;

export type Preview = GqlFinalizationPreviewFieldsFragment;

export type Share = Preview['baseAllocations'][number];

export type Version = GqlShowAndSellFinalizationSummaryFieldsFragment;

export type VersionDetail = GqlShowAndSellFinalizationFieldsFragment;

type Failure = (message: string | null) => void;

export type FinalizationSection = 'approval' | 'history';

export interface PanelProps {
  event: Event;
  timezone: string;
  onChanged: () => Promise<unknown>;
}

export const historyVariables = (showAndSellId: string) => ({
  showAndSellId,
  page: { limit: SHOW_AND_SELL_PAGE_SIZE },
});

export function approvalIsOpen(status: GqlShowAndSellStatus): boolean {
  return status !== 'FINALIZED' && status !== 'CANCELLED';
}

export function anyTrue(...flags: boolean[]): boolean {
  return flags.some(Boolean);
}

export function firstError(errors: readonly (string | null)[]): string | null {
  for (const error of errors) {
    if (error !== null) return error;
  }
  return null;
}

export function answersStillStand(nextVersion: number, answersFor: number, producedHere: number | null): boolean {
  if (nextVersion === answersFor) return true;
  return producedHere === nextVersion;
}

export type WriteNoticeState = 'stale' | 'oversized' | null;

export async function write<T>(
  run: () => Promise<T>,
  setError: Failure,
  setNotice: (notice: WriteNoticeState) => void,
  fallback: string,
  onSuccess?: (result: T) => void,
): Promise<'ok' | 'stale' | 'oversized' | 'failed'> {
  try {
    const result = await run();
    if (onSuccess) onSuccess(result);
    setError(null);
    setNotice(null);
    return 'ok';
  } catch (error) {
    return refuse(error, setError, setNotice, fallback);
  }
}

function refuse(
  error: unknown,
  setError: Failure,
  setNotice: (notice: WriteNoticeState) => void,
  fallback: string,
): 'stale' | 'oversized' | 'failed' {
  if (isOversizedWriteError(error)) {
    setError(null);
    setNotice('oversized');
    return 'oversized';
  }
  if (isStaleVersionError(error)) {
    setError(null);
    setNotice('stale');
    return 'stale';
  }
  setError(sentenceOf(error) ?? fallback);
  setNotice(null);
  return 'failed';
}

export function clearAnswers(setters: {
  setReturnDrafts: (value: Map<string, ReturnDraft>) => void;
  setRoundingDrafts: (value: Map<string, string>) => void;
  setCash: (value: CashDraft) => void;
}): void {
  setters.setReturnDrafts(new Map());
  setters.setRoundingDrafts(new Map());
  setters.setCash({ actual: '', adjustment: '', adjustmentReason: '', explanation: '' });
}

function sentenceOf(error: unknown): string | null {
  const message = (error as { message?: string } | undefined)?.message;
  return typeof message === 'string' && message !== '' ? message : null;
}

export function savedPictureOf(result: unknown): Preview | null {
  const data = (result as { data?: GqlUpdateShowAndSellRoundingDraftMutation } | undefined)?.data;
  return (data?.updateShowAndSellRoundingDraft as Preview | undefined) ?? null;
}

export function approvedVersionOf(result: unknown): VersionDetail | null {
  const data = (result as { data?: GqlFinalizeShowAndSellMutation } | undefined)?.data;
  return (data?.finalizeShowAndSell?.finalization as VersionDetail | undefined) ?? null;
}

export async function reloadAfter(onChanged: () => Promise<unknown>, refetchPreview: () => Promise<unknown>): Promise<void> {
  await refreshQuery(onChanged);
  await refreshQuery(refetchPreview);
}

export function reopenedVersionOf(result: unknown): VersionDetail | null {
  const data = (result as { data?: GqlReopenShowAndSellMutation } | undefined)?.data;
  return (data?.reopenShowAndSell?.finalization as VersionDetail | undefined) ?? null;
}
