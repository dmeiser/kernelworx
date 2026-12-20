export function request(ctx) {
    return {};
}

export function response(ctx) {
    const campaign = ctx.prev.result;
    if (campaign && campaign.isActive == null) {
        campaign.isActive = true;
    }
    return campaign;
}
