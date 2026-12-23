import type { WorkbookCell } from './artifactReaders';

// Frozen golden expectations recorded from the pre-migration writers (commit 845e9dcd), not derived from
// campaignOrderReport: never regenerate these literals from the code under test when exports change.
export const legacyCampaignFileStem = 'campaign-reports-demo';

export const legacyCampaignCsvName = `${legacyCampaignFileStem}.csv`;
export const legacyCampaignCsvBlobType = 'text/csv;charset=utf-8;';

export const legacyCampaignCsvText = `"Name","Phone","Address","Butter Corn","Café Caramel","Kettle Corn","Sampler Mix","Total"
"Nina Park","555-0100","1 Main St, Springfield IL 62701","","1","2","","42.34"
"'=HYPERLINK(""http://evil.example"",""Omar"")","","","","","","1","11"
"Ivy West","(202) 555-0143","Springfield","","","3","","36"
"'@SUM(A:A)","555-0100","","","","","","0"`;

export const legacyCampaignXlsxName = `${legacyCampaignFileStem}.xlsx`;
export const legacyCampaignXlsxSheets: readonly string[] = ['Orders'];

export const legacyCampaignXlsxRows: WorkbookCell[][] = [
  ['Name', 'Phone', 'Address', 'Butter Corn', 'Café Caramel', 'Kettle Corn', 'Sampler Mix', 'Total'],
  ['Nina Park', '555-0100', '1 Main St, Springfield IL 62701', '', 1, 2, '', 42.34],
  ['\'=HYPERLINK("http://evil.example","Omar")', '', '', '', '', '', 1, 11],
  ['Ivy West', '(202) 555-0143', 'Springfield', '', '', 3, '', 36],
  ['\'@SUM(A:A)', "555-0100", '', '', '', '', '', 0],
];
