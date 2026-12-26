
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

export function attachCatalogs(campaigns, tableData, treatDeletedAsNull) {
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
        if (catalog && treatDeletedAsNull && catalog.isDeleted == true) {
            return { ...campaign, catalog: null };
        }
        return { ...campaign, catalog: catalog };
    });
}
