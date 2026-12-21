/**
 * The shipped campaign export answer, recorded (delivery checklist §8.2.4, §8.2.5).
 *
 * §8.2.4 migrates `ReportsPage` onto the shared loader and writers, and the claim is
 * that the file a volunteer already downloads is unchanged. That cannot be asserted
 * against a description of the old writer — the old writer is the code being
 * replaced. So these bytes were captured by *running* the shipped writers
 * (`reportExport.downloadAsCSV` / `downloadAsXLSX`) over the `legacyCampaignOrders`
 * fixture at `origin/dev` head `845e9dcd`, in jsdom, exactly as the page called them (the fixture phones sit in the reserved `555-01xx` range):
 * the CSV is the blob body the shipped writer handed the browser, and the workbook
 * rows are what `xlsx` reads back out of the workbook the shipped writer built.
 *
 * The capture was not hand-written, and nothing here is derived from the code under
 * test. A migrated writer that drops a column, quotes a cell differently, writes a
 * zero as `0` instead of empty, or loses the formula guard fails against this file.
 */

import type { WorkbookCell } from './artifactReaders';

/** The campaign id as the URL carries it, which is what the file is named from. */
export const legacyCampaignFileStem = 'campaign-reports-demo';

/** The CSV download name and blob type the shipped writer used. */
export const legacyCampaignCsvName = `${legacyCampaignFileStem}.csv`;
export const legacyCampaignCsvBlobType = 'text/csv;charset=utf-8;';

/** The CSV body exactly as the shipped writer produced it, every cell quoted. */
export const legacyCampaignCsvText = `"Name","Phone","Address","Butter Corn","Café Caramel","Kettle Corn","Sampler Mix","Total"
"Nina Park","555-0100","1 Main St, Springfield IL 62701","","1","2","","42.34"
"'=HYPERLINK(""http://evil.example"",""Omar"")","","","","","","1","11"
"Ivy West","(202) 555-0143","Springfield","","","3","","36"
"'@SUM(A:A)","555-0100","","","","","","0"`;

/** The workbook download name and sheet list the shipped writer used. */
export const legacyCampaignXlsxName = `${legacyCampaignFileStem}.xlsx`;
export const legacyCampaignXlsxSheets: readonly string[] = ['Orders'];

/**
 * The workbook rows as a spreadsheet reads them.
 *
 * A quantity stays a number, an unsold cell stays empty, and money stays a number —
 * which is the difference between a file a volunteer can pivot and a file of text.
 */
export const legacyCampaignXlsxRows: WorkbookCell[][] = [
  ['Name', 'Phone', 'Address', 'Butter Corn', 'Café Caramel', 'Kettle Corn', 'Sampler Mix', 'Total'],
  ['Nina Park', '555-0100', '1 Main St, Springfield IL 62701', '', 1, 2, '', 42.34],
  ['\'=HYPERLINK("http://evil.example","Omar")', '', '', '', '', '', 1, 11],
  ['Ivy West', '(202) 555-0143', 'Springfield', '', '', 3, '', 36],
  ['\'@SUM(A:A)', "555-0100", '', '', '', '', '', 0],
];
