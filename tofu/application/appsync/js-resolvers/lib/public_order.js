import { util } from '@aws-appsync/utils';
import { stripIdPrefix } from './ids.js';
import { parseOrderKey } from './order_keys.js';
import { validateAddress, validatePhone } from './validation.js';

// Restricted to APPSYNC_JS 1.0.0 subset (ADR-0007).

export const PUBLIC_ORDER_CAP = 500;

export const PUBLIC_ORDER_UNAVAILABLE = 'Order could not be placed';

export const PUBLIC_METHOD_UNAVAILABLE = 'Payment method is not available for this seller';

export const GLOBAL_PAYMENT_METHODS = ['cash', 'check'];

export const MAX_NAME_LENGTH = 100;
export const MAX_NOTES_LENGTH = 500;
export const MAX_EMAIL_LENGTH = 254;
export const MAX_ADDRESS_FIELD_LENGTH = 400;
export const MAX_LINE_ITEMS = 20;
export const MAX_QUANTITY = 999;
export const MAX_PRODUCT_ID_LENGTH = 200;

export function isConditionFailure(error) {
    if (!error) {
        return false;
    }
    const type = error.type === undefined ? '' : error.type;
    return type === 'DynamoDB:ConditionalCheckFailedException' || type === 'ConditionalCheckFailedException'
        || (typeof error.message === 'string' && error.message.includes('ConditionalCheckFailed'));
}

function invalidInput(message) {
    util.error(message, 'INVALID_INPUT');
}

function isFilledString(value) {
    return typeof value === 'string' && value.trim() !== '';
}

function validateName(value, label) {
    if (!isFilledString(value)) {
        invalidInput(label + ' is required');
        return null;
    }
    const trimmed = value.trim();
    if (trimmed.length > MAX_NAME_LENGTH) {
        invalidInput(label + ' must be at most ' + MAX_NAME_LENGTH + ' characters');
        return null;
    }
    return trimmed;
}

function validateEmail(value) {
    if (value === undefined || value === null) {
        return null;
    }
    if (typeof value !== 'string' || value.length > MAX_EMAIL_LENGTH) {
        invalidInput('Email address must be at most ' + MAX_EMAIL_LENGTH + ' characters');
        return null;
    }
    const parts = value.trim().split('@');
    const domain = parts.length === 2 ? parts[1].split('.') : [];
    let domainLabelsOk = parts.length === 2 && parts[0] !== '' && domain.length >= 2;
    for (const label of domain) {
        if (label === '') {
            domainLabelsOk = false;
        }
    }
    if (!domainLabelsOk) {
        invalidInput('Email address is not valid');
        return null;
    }
    return value.trim();
}

function validateNotes(value) {
    if (value === undefined || value === null) {
        return null;
    }
    if (typeof value !== 'string' || value.length > MAX_NOTES_LENGTH) {
        invalidInput('Notes must be at most ' + MAX_NOTES_LENGTH + ' characters');
        return null;
    }
    return value;
}

function validateAddressFields(value) {
    const addressResult = validateAddress(value);
    if (!addressResult.valid) {
        invalidInput(addressResult.error);
        return null;
    }
    const cleaned = {};
    for (const field of ['street', 'city', 'state', 'zipCode']) {
        const raw = value[field];
        const text = typeof raw === 'string' ? raw.trim() : '' + raw;
        if (text.length > MAX_ADDRESS_FIELD_LENGTH) {
            invalidInput('Address fields must be at most ' + MAX_ADDRESS_FIELD_LENGTH + ' characters');
            return null;
        }
        cleaned[field] = text;
    }
    return cleaned;
}

function validateLineItems(value) {
    if (!Array.isArray(value) || value.length === 0) {
        invalidInput('Order must have at least one line item');
        return null;
    }
    if (value.length > MAX_LINE_ITEMS) {
        invalidInput('Order must have at most ' + MAX_LINE_ITEMS + ' line items');
        return null;
    }
    const items = [];
    for (const item of value) {
        if (!item || typeof item !== 'object') {
            invalidInput('Line items must carry a product id and a quantity');
            return null;
        }
        const productId = item.productId;
        if (typeof productId !== 'string' || productId === '' || productId.length > MAX_PRODUCT_ID_LENGTH) {
            invalidInput('Product id must be between 1 and ' + MAX_PRODUCT_ID_LENGTH + ' characters');
            return null;
        }
        const quantity = item.quantity;
        if (typeof quantity !== 'number' || quantity < 1 || quantity > MAX_QUANTITY) {
            invalidInput('Quantity must be between 1 and ' + MAX_QUANTITY);
            return null;
        }
        items.push({ productId: productId, quantity: quantity });
    }
    return items;
}

export function validateAndMapPublicOrderInput(input) {
    if (!input || typeof input !== 'object') {
        invalidInput('Order input is required');
        return null;
    }

    const firstName = validateName(input.firstName, 'First name');
    if (firstName === null) {
        return null;
    }
    const lastName = validateName(input.lastName, 'Last name');
    if (lastName === null) {
        return null;
    }

    const phoneGiven = input.phone !== undefined && input.phone !== null && ('' + input.phone).trim() !== '';
    const addressGiven = input.address !== undefined && input.address !== null;
    if (!phoneGiven && !addressGiven) {
        invalidInput('A phone number or a complete address is required');
        return null;
    }

    let customerPhone = null;
    if (phoneGiven) {
        const phoneResult = validatePhone('' + input.phone);
        if (!phoneResult.valid) {
            invalidInput(phoneResult.error);
            return null;
        }
        customerPhone = phoneResult.value;
    }

    let customerAddress = null;
    if (addressGiven) {
        customerAddress = validateAddressFields(input.address);
        if (customerAddress === null) {
            return null;
        }
    }

    const customerEmail = validateEmail(input.email);
    const notes = validateNotes(input.notes);
    const lineItems = validateLineItems(input.lineItems);
    if (lineItems === null) {
        return null;
    }

    if (!isFilledString(input.paymentMethod)) {
        invalidInput('Payment method is required');
        return null;
    }

    return {
        customerFirstName: firstName,
        customerLastName: lastName,
        customerName: firstName + ' ' + lastName,
        customerEmail: customerEmail,
        customerPhone: customerPhone,
        customerAddress: customerAddress,
        notes: notes,
        paymentMethod: input.paymentMethod.trim(),
        lineItems: lineItems,
        orderDate: util.time.nowISO8601()
    };
}

export function composePublicOrderReceipt(order) {
    if (!order || typeof order.orderId !== 'string') {
        util.error('Order could not be written', 'INTERNAL_ERROR');
        return null;
    }

    const parsed = parseOrderKey(order.orderId);
    const orderSuffix = parsed ? parsed.suffix : '';
    const receiptToken = typeof order.receiptToken === 'string' ? order.receiptToken : '';
    const campaignId = typeof order.campaignId === 'string' ? stripIdPrefix(order.campaignId, 'CAMPAIGN#') : '';

    let receiptUrl = null;
    if (orderSuffix !== '' && receiptToken !== '' && campaignId !== '') {
        receiptUrl = '/r/' + campaignId + '/' + orderSuffix + '/' + receiptToken;
    }

    return {
        orderId: order.orderId,
        receiptUrl: receiptUrl,
        totalAmount: order.totalAmount,
        buyerEmailProvided: typeof order.customerEmail === 'string' && order.customerEmail !== '',
        confirmationEmailSent: false
    };
}
