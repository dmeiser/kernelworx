
import "../setup.ts";
import { describe, test, expect, beforeAll, afterAll } from "vitest";
import { ApolloClient, gql } from "@apollo/client";
import {
  createAuthenticatedClient,
  AuthenticatedClientResult,
} from "../setup/apolloClient";

const PAYMENT_METHODS_FOR_PROFILE = gql`
  query PaymentMethodsForProfile($profileId: ID!) {
    paymentMethodsForProfile(profileId: $profileId) {
      name
      qrCodeUrl
    }
  }
`;

const MY_PAYMENT_METHODS = gql`
  query MyPaymentMethods {
    myPaymentMethods {
      name
      qrCodeUrl
    }
  }
`;

const CREATE_PAYMENT_METHOD = gql`
  mutation CreatePaymentMethod($name: String!) {
    createPaymentMethod(name: $name) {
      name
      qrCodeUrl
    }
  }
`;

const DELETE_PAYMENT_METHOD = gql`
  mutation DeletePaymentMethod($name: String!) {
    deletePaymentMethod(name: $name)
  }
`;

const REQUEST_QR_UPLOAD = gql`
  mutation RequestPaymentMethodQRCodeUpload($paymentMethodName: String!) {
    requestPaymentMethodQRCodeUpload(paymentMethodName: $paymentMethodName) {
      uploadUrl
      fields
      s3Key
    }
  }
`;

const CREATE_PROFILE = gql`
  mutation CreateSellerProfile($input: CreateSellerProfileInput!) {
    createSellerProfile(input: $input) {
      profileId
      sellerName
      ownerAccountId
    }
  }
`;

const DELETE_PROFILE = gql`
  mutation DeleteSellerProfile($profileId: ID!) {
    deleteSellerProfile(profileId: $profileId)
  }
`;

const LIST_ORDERS_BY_CAMPAIGN = gql`
  query ListOrdersByCampaign($campaignId: ID!) {
    listOrdersByCampaign(campaignId: $campaignId) {
      orders {
        orderId
        customerName
        paymentMethod
        totalAmount
        lineItems {
          productId
          quantity
        }
      }
    }
  }
`;

describe.sequential("Performance Sanity Tests", () => {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  let ownerClient: ApolloClient<any>;
  let testProfileId: string;
  const testPaymentMethods: string[] = [];

  const QUERY_THRESHOLD_MS = 3000;
  const S3_URL_THRESHOLD_MS = 3000;

  beforeAll(async () => {
    const ownerResult: AuthenticatedClientResult =
      await createAuthenticatedClient("owner");
    ownerClient = ownerResult.client;

    try {
      const { data: existingMethods } = await ownerClient.query({
        query: MY_PAYMENT_METHODS,
        fetchPolicy: "network-only",
      });

      for (const method of existingMethods.myPaymentMethods) {
        if (method.name.startsWith("PerfTest-")) {
          try {
            await ownerClient.mutate({
              mutation: DELETE_PAYMENT_METHOD,
              variables: { name: method.name },
            });
          } catch (e) {
          }
        }
      }
    } catch (e) {
    }

    const { data } = await ownerClient.mutate({
      mutation: CREATE_PROFILE,
      variables: {
        input: {
          sellerName: "Performance Test Profile",
        },
      },
    });
    testProfileId = data.createSellerProfile.profileId;
  }, 30000);

  afterAll(async () => {
    for (const methodName of testPaymentMethods) {
      try {
        await ownerClient.mutate({
          mutation: DELETE_PAYMENT_METHOD,
          variables: { name: methodName },
        });
      } catch (e) {
      }
    }

    if (testProfileId) {
      try {
        await ownerClient.mutate({
          mutation: DELETE_PROFILE,
          variables: { profileId: testProfileId },
        });
      } catch (e) {
      }
    }
  }, 30000);

  describe("Payment Methods Query Performance", () => {
    test("myPaymentMethods query completes within threshold", async () => {
      const startTime = performance.now();

      const { data } = await ownerClient.query({
        query: MY_PAYMENT_METHODS,
        fetchPolicy: "network-only",
      });

      const endTime = performance.now();
      const duration = endTime - startTime;

      console.log(`myPaymentMethods query took ${duration.toFixed(2)}ms`);

      expect(data.myPaymentMethods).toBeDefined();
      expect(data.myPaymentMethods.length).toBeGreaterThanOrEqual(2);
      expect(duration).toBeLessThan(QUERY_THRESHOLD_MS);
    }, 10000);

    test("paymentMethodsForProfile query completes within threshold", async () => {
      const startTime = performance.now();

      const { data } = await ownerClient.query({
        query: PAYMENT_METHODS_FOR_PROFILE,
        variables: { profileId: testProfileId },
        fetchPolicy: "network-only",
      });

      const endTime = performance.now();
      const duration = endTime - startTime;

      console.log(
        `paymentMethodsForProfile query took ${duration.toFixed(2)}ms`,
      );

      expect(data.paymentMethodsForProfile).toBeDefined();
      expect(data.paymentMethodsForProfile.length).toBeGreaterThanOrEqual(2);
      expect(duration).toBeLessThan(QUERY_THRESHOLD_MS);
    }, 10000);

    test("paymentMethodsForProfile with multiple custom methods completes within threshold", async () => {
      const methodsToCreate = [
        "PerfTest-Venmo",
        "PerfTest-PayPal",
        "PerfTest-Zelle",
        "PerfTest-CashApp",
        "PerfTest-ApplePay",
      ];

      for (const methodName of methodsToCreate) {
        await ownerClient.mutate({
          mutation: CREATE_PAYMENT_METHOD,
          variables: { name: methodName },
        });
        testPaymentMethods.push(methodName);
      }

      const startTime = performance.now();

      const { data } = await ownerClient.query({
        query: PAYMENT_METHODS_FOR_PROFILE,
        variables: { profileId: testProfileId },
        fetchPolicy: "network-only",
      });

      const endTime = performance.now();
      const duration = endTime - startTime;

      console.log(
        `paymentMethodsForProfile with ${methodsToCreate.length} custom methods took ${duration.toFixed(2)}ms`,
      );

      expect(data.paymentMethodsForProfile.length).toBeGreaterThanOrEqual(
        2 + methodsToCreate.length,
      );
      expect(duration).toBeLessThan(QUERY_THRESHOLD_MS);
    }, 30000);
  });

  describe("S3 Pre-signed URL Generation Performance", () => {
    test("requestPaymentMethodQRCodeUpload generates URL within threshold (accounting for cold start)", async () => {
      const methodName = "PerfTest-QRUpload";
      await ownerClient.mutate({
        mutation: CREATE_PAYMENT_METHOD,
        variables: { name: methodName },
      });
      testPaymentMethods.push(methodName);

      const startTime = performance.now();

      const { data } = await ownerClient.mutate({
        mutation: REQUEST_QR_UPLOAD,
        variables: { paymentMethodName: methodName },
      });

      const endTime = performance.now();
      const duration = endTime - startTime;

      console.log(`S3 pre-signed URL generation took ${duration.toFixed(2)}ms`);

      expect(data.requestPaymentMethodQRCodeUpload.uploadUrl).toBeDefined();
      expect(data.requestPaymentMethodQRCodeUpload.s3Key).toBeDefined();

      const COLD_START_THRESHOLD_MS = 5000;
      expect(duration).toBeLessThan(COLD_START_THRESHOLD_MS);
    }, 10000);

    test("multiple consecutive URL generations complete within threshold each", async () => {
      const methodNames = [
        "PerfTest-Multi1",
        "PerfTest-Multi2",
        "PerfTest-Multi3",
      ];

      for (const methodName of methodNames) {
        await ownerClient.mutate({
          mutation: CREATE_PAYMENT_METHOD,
          variables: { name: methodName },
        });
        testPaymentMethods.push(methodName);
      }

      for (const methodName of methodNames) {
        const startTime = performance.now();

        const { data } = await ownerClient.mutate({
          mutation: REQUEST_QR_UPLOAD,
          variables: { paymentMethodName: methodName },
        });

        const endTime = performance.now();
        const duration = endTime - startTime;

        console.log(
          `URL generation for ${methodName} took ${duration.toFixed(2)}ms`,
        );

        expect(data.requestPaymentMethodQRCodeUpload.uploadUrl).toBeDefined();
        expect(duration).toBeLessThan(S3_URL_THRESHOLD_MS);
      }
    }, 30000);
  });
});
