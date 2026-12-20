import { util } from '@aws-appsync/utils';
import { validateSellerName } from './lib/validate_seller_name.js';
import { validateUnitFields } from './lib/validate_unit_fields.js';

export function request(ctx) {
    const profile = ctx.stash.profile;
    const input = ctx.args.input;
    const now = util.time.nowISO8601();
    const sellerName = validateSellerName(input.sellerName);
    const unitFields = validateUnitFields(input);

    const expressionParts = ['sellerName = :sellerName', 'updatedAt = :updatedAt'];
    const expressionValues = {
        ':sellerName': sellerName,
        ':updatedAt': now
    };

    if (unitFields.unitType !== undefined) {
        expressionParts.push('unitType = :unitType');
        expressionValues[':unitType'] = unitFields.unitType;
    }

    if (unitFields.unitNumber !== undefined) {
        expressionParts.push('unitNumber = :unitNumber');
        expressionValues[':unitNumber'] = unitFields.unitNumber;
    }
    
    return {
        operation: 'UpdateItem',
        key: util.dynamodb.toMapValues({ 
            ownerAccountId: profile.ownerAccountId, 
            profileId: profile.profileId
        }),
        update: {
            expression: 'SET ' + expressionParts.join(', '),
            expressionValues: util.dynamodb.toMapValues(expressionValues)
        }
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    const profile = ctx.stash.profile;
    const input = ctx.args.input;
    const now = util.time.nowISO8601();
    
    const unitFields = validateUnitFields(input);
    return {
        ...profile,
        sellerName: validateSellerName(input.sellerName),
        unitType: unitFields.unitType !== undefined ? unitFields.unitType : profile.unitType,
        unitNumber: unitFields.unitNumber !== undefined ? unitFields.unitNumber : profile.unitNumber,
        updatedAt: now
    };
}
