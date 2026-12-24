import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const ENTRY_LINE_CEILING = 300;

const MODULE_SPLITS = [
  {
    entry: 'src/pages/UnitCampaignJoinPage.tsx',
    siblings: [
      'src/pages/unitCampaignJoinModel.ts',
      'src/pages/useProfileCampaigns.ts',
      'src/pages/useCreateAndJoin.ts',
      'src/pages/JoinLookupPanels.tsx',
      'src/pages/JoinProfilePanel.tsx',
    ],
    entryImports: ['./unitCampaignJoinModel', './JoinLookupPanels', './JoinProfilePanel'],
  },
  {
    entry: 'src/components/showSell/FinalizationPanel.tsx',
    siblings: [
      'src/components/showSell/finalizationModel.ts',
      'src/components/showSell/useFinalizationQueries.ts',
      'src/components/showSell/FinalizationApprovalNotices.tsx',
      'src/components/showSell/FinalizationEntryTables.tsx',
      'src/components/showSell/FinalizationApprovalForm.tsx',
      'src/components/showSell/FinalizationReopen.tsx',
      'src/components/showSell/FinalizationHistoryPanel.tsx',
    ],
    entryImports: [
      './finalizationModel',
      './useFinalizationQueries',
      './FinalizationApprovalForm',
      './FinalizationReopen',
      './FinalizationHistoryPanel',
    ],
  },
  {
    entry: 'src/pages/CampaignReportsPage.tsx',
    siblings: [
      'src/pages/campaignReportModel.ts',
      'src/pages/useCampaignReportState.ts',
      'src/pages/CampaignReportSelector.tsx',
      'src/pages/CampaignReportSections.tsx',
    ],
    entryImports: ['./useCampaignReportState', './CampaignReportSelector', './CampaignReportSections'],
  },
  {
    entry: 'src/components/OrderFulfillmentPanel.tsx',
    siblings: [
      'src/components/fulfillmentPanelModel.ts',
      'src/components/useOrderFulfillment.ts',
      'src/components/FulfillmentOrderList.tsx',
      'src/components/FulfillmentSaleDialog.tsx',
      'src/components/FulfillmentDialogs.tsx',
    ],
    entryImports: [
      './fulfillmentPanelModel',
      './useOrderFulfillment',
      './FulfillmentOrderList',
      './FulfillmentDialogs',
    ],
  },
] as const;

function sourceOf(relPath: string): string {
  return readFileSync(join(process.cwd(), relPath), 'utf8');
}

function lineCount(text: string): number {
  return text.trimEnd().split('\n').length;
}

describe('entry module boundaries', () => {
  for (const split of MODULE_SPLITS) {
    it(`${split.entry} stays below ${ENTRY_LINE_CEILING} lines and delegates to sibling modules`, () => {
      const source = sourceOf(split.entry);
      expect(lineCount(source)).toBeLessThan(ENTRY_LINE_CEILING);
      for (const target of split.entryImports) {
        expect(source).toContain(`from '${target}'`);
      }
    });

    it(`${split.entry} sibling modules keep one-way imports`, () => {
      const entryStem = split.entry.replace(/\.tsx$/, '').split('/').pop()!;
      for (const sibling of split.siblings) {
        const source = sourceOf(sibling);
        expect(source.length).toBeGreaterThan(0);
        expect(source).not.toMatch(new RegExp(`from '\\./${entryStem}'`));
      }
    });
  }
});
