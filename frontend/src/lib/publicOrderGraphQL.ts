import { gql } from '@apollo/client';

export const PUBLIC_GET_ORDER_OFFER = gql`
  query PublicGetOrderOffer($campaignId: ID!, $token: String!) {
    publicGetOrderOffer(campaignId: $campaignId, token: $token) {
      sellerName
      campaignId
      campaignName
      products {
        productId
        productName
        price
        description
        sortOrder
      }
      paymentMethods {
        name
        qrCodeUrl
      }
    }
  }
`;

export const PUBLIC_CREATE_ORDER = gql`
  mutation PublicCreateOrder($input: PublicCreateOrderInput!) {
    publicCreateOrder(input: $input) {
      orderId
      receiptUrl
      totalAmount
      buyerEmailProvided
      confirmationEmailSent
    }
  }
`;

export const PUBLIC_GET_ORDER_RECEIPT = gql`
  query PublicGetOrderReceipt($campaignId: ID!, $orderSuffix: String!, $receiptToken: String!) {
    publicGetOrderReceipt(campaignId: $campaignId, orderSuffix: $orderSuffix, receiptToken: $receiptToken) {
      sellerName
      orderId
      orderDate
      lineItems {
        productId
        productName
        quantity
        pricePerUnit
        subtotal
      }
      totalAmount
      paymentMethodName
      status
      buyerFirstName
      buyerLastName
    }
  }
`;
