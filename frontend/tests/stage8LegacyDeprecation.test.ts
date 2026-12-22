/**
 * Deprecation and retirement boundary for the legacy report endpoints
 * (delivery checklist §8.2.6, `WEB-MIG-01` / `WEB-MIG-02`).
 *
 * Three separate claims, checked against the artifacts themselves:
 *
 * 1. Repository search: no shipped frontend module or test issues a
 *    `GetUnitReport` or `requestCampaignReport` GraphQL operation.
 * 2. Retirement (§8.3.1): `getUnitReport` and `requestCampaignReport` are absent
 *    from the SDL, their AppSync resolver and Lambda data source are gone, the
 *    generated frontend types carry neither field nor the report types, and a
 *    `-call to either name fails GraphQL validation as an unknown field.
 * 3. No unintended deletion: the unrelated raw-data fields the browser reports
 *    read (`listMyProfiles`, `listMyShares`, `listCampaignsByProfile`,
 *    `listOrdersByCampaign`) and their resolvers remain wired.
 */

import { describe, it, expect } from 'vitest';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { buildSchema, parse, validate } from 'graphql';

const REPO_ROOT = join(process.cwd(), '..');

function allFiles(dir: string): string[] {
  const found: string[] = [];
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) found.push(...allFiles(full));
    else found.push(full);
  }
  return found;
}


describe('no browser caller of the legacy report endpoints remains', () => {
  const CALL_PATTERN = /\bgetUnitReport\s*\(|\bGET_UNIT_REPORT\b|\bGetUnitReport\b|\brequestCampaignReport\s*\(|\bREQUEST_CAMPAIGN_REPORT\b/;

  it('finds zero callers across shipped frontend code', () => {
    const sources = ['src/lib', 'src/pages', 'src/hooks', 'src/components']
      .flatMap((dir) => allFiles(join(process.cwd(), dir)))
      .filter((file) => /\.tsx?$/.test(file) && !file.endsWith('.test.ts') && !file.endsWith('.test.tsx'));
    expect(sources.some((file) => file.endsWith('CampaignReportsPage.tsx'))).toBe(true);
    const offenders = sources.filter((file) => CALL_PATTERN.test(readFileSync(file, 'utf8')));
    expect(offenders).toEqual([]);
  });

  it('issues no GetUnitReport mock or operation in the page tests', () => {
    const pageTests = allFiles(join(process.cwd(), 'tests')).filter((file) => /\.tsx?$/.test(file) && !file.includes('reportFixtures'));
    const offenders = pageTests.filter((file) => /query:\s*GET_UNIT_REPORT|query\s+GetUnitReport/.test(readFileSync(file, 'utf8')));
    expect(offenders).toEqual([]);
  });
});

describe('the legacy report endpoints are retired from the schema and AppSync (§8.3.1)', () => {
  const schemaSource = readFileSync(join(REPO_ROOT, 'tofu/application/schema/schema.graphql'), 'utf8');
  const schema = buildSchema(schemaSource, { assumeValidSDL: true });
  const queryType = schema.getQueryType();
  const mutationType = schema.getMutationType();

  it('WEB-MIG-03: the SDL carries neither legacy field nor the report types', () => {
    expect(queryType?.getFields().getUnitReport).toBeUndefined();
    expect(mutationType?.getFields().requestCampaignReport).toBeUndefined();
    for (const retired of ['UnitReport', 'UnitSellerSummary', 'UnitOrderDetail', 'CampaignReport']) {
      expect(schema.getType(retired), `${retired} still in schema`).toBeUndefined();
    }
  });

  it('rejects a call to either retired field as an unknown field', () => {
    const unitCall = parse('query { getUnitReport(unitType: "Pack", unitNumber: 1, campaignName: "Fall", campaignYear: 2026, catalogId: "CATALOG#1") { totalSales } }');
    expect(validate(schema, unitCall).map((e) => e.message)).toEqual([
      expect.stringContaining('Cannot query field "getUnitReport" on type "Query"'),
    ]);
    const campaignCall = parse('mutation { requestCampaignReport(campaignId: "CAMPAIGN#1", profileId: "PROFILE#1", format: CSV) { reportId } }');
    expect(validate(schema, campaignCall).map((e) => e.message)).toEqual([
      expect.stringContaining('Cannot query field "requestCampaignReport" on type "Mutation"'),
    ]);
  });

  it('leaves no AppSync resolver or data source for the retired fields', () => {
    const resolversTf = readFileSync(join(REPO_ROOT, 'tofu/application/modules/appsync/resolvers_queries.tf'), 'utf8');
    const mutationsTf = readFileSync(join(REPO_ROOT, 'tofu/application/modules/appsync/resolvers_mutations.tf'), 'utf8');
    const datasourcesTf = readFileSync(join(REPO_ROOT, 'tofu/application/modules/appsync/datasources_lambda.tf'), 'utf8');
    for (const source of [resolversTf, mutationsTf, datasourcesTf]) {
      expect(source).not.toContain('getUnitReport');
      expect(source).not.toContain('requestCampaignReport');
      expect(source).not.toContain('unit_reporting');
      expect(source).not.toContain('UnitReportingDS');
    }
  });

  it('carries neither field nor report type in the codegen-owned frontend types', () => {
    const generated = readFileSync(join(process.cwd(), 'src/types/graphql-generated.ts'), 'utf8');
    for (const retired of ['getUnitReport', 'requestCampaignReport', 'GqlUnitReport', 'GqlUnitSellerSummary', 'GqlUnitOrderDetail', 'GqlCampaignReport']) {
      expect(generated, `${retired} still in generated types`).not.toContain(retired);
    }
  });

  it('deletes nothing unrelated: the browser raw-data fields and resolvers remain', () => {
    const fields = queryType?.getFields() ?? {};
    for (const kept of ['listMyProfiles', 'listMyShares', 'listCampaignsByProfile', 'listOrdersByCampaign', 'myPaymentMethods', 'paymentMethodsForProfile']) {
      expect(fields[kept], `${kept} missing from Query`).toBeDefined();
    }
    const resolversTf = readFileSync(join(REPO_ROOT, 'tofu/application/modules/appsync/resolvers_queries.tf'), 'utf8');
    expect(resolversTf).toContain('aws_appsync_datasource.list_catalogs_in_use.name');
    expect(resolversTf).toContain('"myPaymentMethods"');
  });
});
