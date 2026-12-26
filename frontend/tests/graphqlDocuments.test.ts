import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { buildSchema, coerceInputValue, type DocumentNode, isInputObjectType, parse, validate } from 'graphql';
import * as documents from '../src/lib/graphql';

const APPSYNC_DIRECTIVES = `
directive @aws_api_key on FIELD_DEFINITION | OBJECT | ARGUMENT_DEFINITION | INPUT_FIELD_DEFINITION
directive @aws_cognito_user_pools on FIELD_DEFINITION | OBJECT | ARGUMENT_DEFINITION | INPUT_FIELD_DEFINITION
`;

const schemaPath = resolve(process.cwd(), '../tofu/application/schema/schema.graphql');
const schema = buildSchema(APPSYNC_DIRECTIVES + readFileSync(schemaPath, 'utf8'));

const isDocument = (value: unknown): value is DocumentNode =>
  typeof value === 'object' && value !== null && (value as DocumentNode).kind === 'Document';

const namedDocuments = Object.entries(documents)
  .filter(([, value]) => isDocument(value))
  .map(([name, doc]) => ({ name, doc: doc as DocumentNode }));

const operations = namedDocuments.filter((entry) =>
  entry.doc.definitions.some((definition) => definition.kind === 'OperationDefinition'),
);

const collectFragmentNames = (doc: DocumentNode): string[] => {
  const names: string[] = [];
  for (const definition of doc.definitions) {
    JSON.stringify(definition, (_key, value) => {
      if (value && value.kind === 'FragmentSpread') names.push(value.name.value);
      return value;
    });
  }
  return names;
};

const selectedFields = (doc: DocumentNode): Set<string> => {
  const fields = new Set<string>();
  for (const definition of doc.definitions) {
    JSON.stringify(definition, (_key, value) => {
      if (value && value.kind === 'Field') fields.add(value.name.value);
      return value;
    });
  }
  return fields;
};

const documentNamed = (name: string): DocumentNode =>
  namedDocuments.find((entry) => entry.name === name)?.doc as DocumentNode;

const PARTICIPANT_DOCUMENTS = [
  'SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT',
  'CANCEL_SHOW_AND_SELL_SIGNUP',
  'LIST_UNIT_CAMPAIGN_OPPORTUNITIES',
  'GET_SHOW_AND_SELL_OPPORTUNITY',
  'LIST_MY_SCOUT_COMMITMENTS',
  'GET_SIGNUP_CALENDAR_DATA',
];

const ADMINISTRATOR_ONLY_FIELDS = [
  'signedUpByAccountId',
  'confirmedByAccountId',
  'confirmedAt',
  'cancelledByAccountId',
  'cancellationReason',
  'createdByAccountId',
  'updatedByAccountId',
  'allocations',
  'productIds',
  'activeSignupCount',
];

const ADMINISTRATOR_FRAGMENTS = [
  'ShowAndSellSignupFields',
  'ShowAndSellAdminFields',
  'ShowAndSellAllocationFields',
  'ShowAndSellSlotFields',
  'ShowAndSellWorkPreviewFields',
];

describe('browser GraphQL documents against the served SDL', () => {
  it('finds the Show & Sell documents to guard', () => {
    const names = namedDocuments.map((entry) => entry.name);
    for (const required of [
      'CREATE_UNIT',
      'UPDATE_UNIT',
      'MY_UNITS',
      'GET_UNIT',
      'LIST_UNIT_ADMINS',
      'LIST_UNIT_INVITES',
      'CREATE_UNIT_CAMPAIGN',
      'JOIN_UNIT_CAMPAIGN',
      'LIST_UNIT_CAMPAIGN_ROSTER',
      'GET_INVENTORY_POSITIONS',
      'GET_INVENTORY_MOVEMENTS',
      'GET_SCOUT_CUSTODY_BALANCES',
      'GET_ORDER_FULFILLMENTS',
      'LIST_UNIT_SCOUT_CAMPAIGN_ORDERS',
      'RECORD_INVENTORY_RECEIPT',
      'ADJUST_INVENTORY',
      'ADJUST_COUNCIL_ON_ORDER',
      'ISSUE_STOCK_TO_SCOUT',
      'RETURN_STOCK_FROM_SCOUT',
      'RECORD_CUSTODY_SALE',
      'FULFILL_INDIVIDUAL_ORDER_LINE',
      'REVERSE_INDIVIDUAL_ORDER_FULFILLMENT',
      'GET_SHOW_AND_SELL',
      'LIST_SHOW_AND_SELLS',
      'CREATE_SHOW_AND_SELL',
      'UPDATE_SHOW_AND_SELL',
      'CANCEL_SHOW_AND_SELL',
      'ASSIGN_SHOW_AND_SELL_INVENTORY',
      'LIST_EVENT_INVENTORY_ALLOCATIONS',
      'UPSERT_SHOW_AND_SELL_SLOT',
      'DELETE_SHOW_AND_SELL_SLOT',
      'LIST_SHOW_AND_SELL_SIGNUPS',
      'SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT',
      'CANCEL_SHOW_AND_SELL_SIGNUP',
      'CONFIRM_SHOW_AND_SELL_WORK',
      'LIST_UNIT_CAMPAIGN_OPPORTUNITIES',
      'GET_SHOW_AND_SELL_OPPORTUNITY',
      'LIST_MY_SCOUT_COMMITMENTS',
      'GET_SIGNUP_CALENDAR_DATA',
      'LIST_SCOUT_CAMPAIGN_JOINS',
    ]) {
      expect(names).toContain(required);
    }
  });

  it('attaches every Show & Sell fragment to the request that shows it', () => {
    const attached = new Set(operations.flatMap((entry) => collectFragmentNames(entry.doc)));

    for (const fragment of [
      'UnitFields',
      'UnitAccessGrantFields',
      'UnitInviteFields',
      'UnitCampaignFields',
      'UnitCampaignMembershipFields',
      'InventoryPositionFields',
      'InventoryMovementFields',
      'ScoutCustodyBalanceFields',
      'OrderFulfillmentFields',
      'UnitOrderFields',
      'OrderWriteState',
      'UnitOrderWriteState',
      'ShowAndSellAdminFields',
      'ShowAndSellAllocationFields',
      'ShowAndSellSlotFields',
      'ShowAndSellSignupFields',
      'ShowAndSellWorkPreviewFields',
      'ShowAndSellOpportunityFields',
      'ParticipantSignupFields',
    ]) {
      expect(attached).toContain(fragment);
    }
  });

  it('keeps the fulfillment audit in the one read entitled to it', () => {
    const named = (name: string): DocumentNode => namedDocuments.find((entry) => entry.name === name)?.doc as DocumentNode;

    for (const auditField of ['actorAccountId', 'inventoryMovementId']) {
      expect(selectedFields(named('GET_ORDER_FULFILLMENTS'))).toContain(auditField);
    }

    const attached = new Set(operations.flatMap((entry) => collectFragmentNames(entry.doc)));
    expect(attached.has('ParticipantOrderFulfillmentFields'), 'no request selects the participant type').toBe(false);

    const writeState = selectedFields(named('REVERSE_INDIVIDUAL_ORDER_FULFILLMENT'));
    for (const needed of ['fulfillmentVersion', 'lineItemId', 'fulfilledQuantity']) {
      expect(writeState).toContain(needed);
    }
    for (const notNeeded of ['customerPhone', 'customerAddress', 'paymentMethod', 'totalAmount', 'status', 'notes']) {
      expect(writeState.has(notNeeded), `UnitOrderWriteState.${notNeeded} is not part of fulfilling`).toBe(false);
    }
    for (const mutationName of ['FULFILL_INDIVIDUAL_ORDER_LINE', 'REVERSE_INDIVIDUAL_ORDER_FULFILLMENT']) {
      const spreads = collectFragmentNames(documentNamed(mutationName));
      expect(spreads, `${mutationName} selects its Order through the UnitOrder projection`).toContain('UnitOrderWriteState');
      expect(spreads, `${mutationName} never selects the legacy Order write fragment`).not.toContain('OrderWriteState');
    }
  });

  it.each(PARTICIPANT_DOCUMENTS)('%s selects no administrative field and spreads no administrative fragment (SEC-04)', (name) => {
    const fields = selectedFields(documentNamed(name));
    const spread = collectFragmentNames(documentNamed(name));
    for (const field of ADMINISTRATOR_ONLY_FIELDS) {
      expect(fields.has(field), `${name} selects ${field}`).toBe(false);
    }
    for (const fragment of ADMINISTRATOR_FRAGMENTS) {
      expect(spread.includes(fragment), `${name} spreads ${fragment}`).toBe(false);
    }
  });

  it('names the actors only in the administrative signup reads', () => {
    for (const name of ['LIST_SHOW_AND_SELL_SIGNUPS', 'CONFIRM_SHOW_AND_SELL_WORK']) {
      const fields = selectedFields(documentNamed(name));
      expect(fields).toContain('signedUpByAccountId');
      expect(fields).toContain('confirmedByAccountId');
    }
    for (const name of ['SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT', 'CANCEL_SHOW_AND_SELL_SIGNUP']) {
      expect(selectedFields(documentNamed(name))).toContain('signupVersion');
    }
  });

  it.each(operations.map((entry) => [entry.name, entry.doc]))('%s validates against the SDL', (_name, doc) => {
    expect(validate(schema, doc)).toEqual([]);
  });

  it('accepts and preserves productId in ProductInput so catalog edits update products in place', () => {
    const productInput = schema.getType('ProductInput');
    if (!isInputObjectType(productInput)) throw new Error('ProductInput missing from schema');

    const product = {
      productId: 'PRODUCT#stable-id',
      productName: 'Caramel Corn',
      price: 20,
      sortOrder: 0,
    };
    expect(coerceInputValue(product, productInput)).toEqual(product);
  });

  it('trims buyer PII from list order lines and full child payloads from list events (PERF-26)', () => {
    const orderLineFields = selectedFields(documentNamed('LIST_UNIT_CAMPAIGN_ORDER_LINES'));
    for (const pii of ['customerName', 'customerPhone', 'customerAddress', 'street', 'city', 'state', 'zipCode']) {
      expect(orderLineFields.has(pii), `LIST_UNIT_CAMPAIGN_ORDER_LINES must not select ${pii}`).toBe(false);
    }
    expect(orderLineFields.has('orderId')).toBe(true);
    expect(orderLineFields.has('productId')).toBe(true);
    expect(orderLineFields.has('quantity')).toBe(true);
    expect(orderLineFields.has('fulfilledQuantity')).toBe(true);

    const listEvents = documentNamed('LIST_SHOW_AND_SELLS');
    const spreads = collectFragmentNames(listEvents);
    expect(spreads, 'LIST_SHOW_AND_SELLS must inline item fields so AppSync selectionSetGraphQL has no fragment spread').toEqual([]);

    const eventFields = selectedFields(listEvents);
    for (const trimmed of [
      'productIds',
      'allocations',
      'slots',
      'slotId',
      'allocatedQty',
      'soldQty',
      'releasedQty',
      'remainingQty',
      'capacity',
      'activeSignupCount',
      'createdByAccountId',
      'updatedByAccountId',
      'cancelledByAccountId',
      'cancelledAt',
      'cancellationReason',
    ]) {
      expect(eventFields.has(trimmed), `LIST_SHOW_AND_SELLS must not select ${trimmed}`).toBe(false);
    }
    expect(eventFields.has('openAllocationCount')).toBe(true);
    expect(eventFields.has('slotCount')).toBe(true);
    expect(eventFields.has('status')).toBe(true);

    const listCampaigns = documentNamed('LIST_CAMPAIGNS_BY_PROFILE');
    expect(
      collectFragmentNames(listCampaigns),
      'LIST_CAMPAIGNS_BY_PROFILE must inline campaign fields so AppSync selectionSetGraphQL has no fragment spread',
    ).toEqual([]);
    expect(selectedFields(listCampaigns).has('catalog')).toBe(false);
    expect(selectedFields(listCampaigns).has('unitCampaignId')).toBe(true);
  });

  it('rejects a document that spreads a fragment it did not include', () => {
    const broken = parse(`
      mutation CreateUnit($input: CreateUnitInput!) {
        createUnit(input: $input) {
          unit {
            ...UnitFields
          }
        }
      }
    `);

    expect(validate(schema, broken).map((error) => error.message).join(' ')).toContain('Unknown fragment "UnitFields"');
  });
});
