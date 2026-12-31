/**
 * The Slice 6A reporting suite: structural input/output types, the
 * order-line pagination loader, and the four report builders (Show & Sell,
 * seller, inventory & council, Scout Campaign). Every builder is a pure
 * function over integer cents; display money renders through `formatCents`
 * from `../money`, so screen data, CSV, and XLSX stay in exact parity.
 */

export * from './types';
export * from './loadUnitOrderLines';
export * from './buildShowAndSellReport';
export * from './buildSellerReport';
export * from './buildInventoryAndCouncilReport';
export * from './buildScoutCampaignReport';
export * from './adaptGraphqlDatasets';
