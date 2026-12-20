export const ensurePrefixed = (prefix: string, id?: string | null) => {
  if (!id) return id || null;
  const wanted = `${prefix}#`;
  return id.startsWith(wanted) ? id : `${wanted}${id}`;
};

export const stripPrefix = (id?: string | null): string => {
  if (!id) return '';
  const hashIndex = id.indexOf('#');
  return hashIndex >= 0 ? id.slice(hashIndex + 1) : id;
};

export const ensureProfileId = (id?: string | null) => ensurePrefixed('PROFILE', id);
export const ensureCampaignId = (id?: string | null) => ensurePrefixed('CAMPAIGN', id);
export const ensureCatalogId = (id?: string | null) => ensurePrefixed('CATALOG', id);
export const ensureOrderId = (id?: string | null) => ensurePrefixed('ORDER', id);

export const toUrlId = stripPrefix;
