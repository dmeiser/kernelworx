/**
 * Pure helpers for the batch catalog resolution step (#332), shared by the
 * Campaign list-query pipelines. Kept in lib/ so the deleted-catalog contract
 * is unit-testable without rendering Terraform.
 */

/**
 * Extract the de-duplicated set of catalogIds from a campaign array,
 * preserving first-seen order.
 */
export function extractUniqueCatalogIds(campaigns) {
    const seen = {};
    const catalogIds = [];
    for (const campaign of campaigns) {
        const catalogId = campaign ? campaign.catalogId : null;
        if (catalogId && !seen[catalogId]) {
            seen[catalogId] = true;
            catalogIds.push(catalogId);
        }
    }
    return catalogIds;
}

/**
 * Map each campaign to its catalog from a BatchGetItem result. Campaigns with
 * a catalogId missing from the batch (dangling reference or unprocessed key)
 * get catalog = null, so the catalog field-resolver pipeline short-circuits
 * without a redundant GetItem.
 *
 * The raw item is attached even when soft-deleted: Campaign.catalog returns
 * the raw item, matching the removed campaign_catalog_response.vtl field
 * resolver contract.
 */
export function attachCatalogs(campaigns, tableData) {
    const catalogMap = {};
    if (Array.isArray(tableData)) {
        for (const catalog of tableData) {
            if (catalog && catalog.catalogId) {
                catalogMap[catalog.catalogId] = catalog;
            }
        }
    }

    return campaigns.map(campaign => {
        if (!campaign || !campaign.catalogId) {
            return campaign;
        }
        const catalog = catalogMap[campaign.catalogId] || null;
        return { ...campaign, catalog: catalog };
    });
}
