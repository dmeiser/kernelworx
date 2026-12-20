import { fetchAuthSession } from 'aws-amplify/auth';
import { extractCognitoErrorMessage, getCognitoIdpEndpoint } from './passkeyMfa';

interface GetUserMfaFields {
  UserMFASettingList?: string[];
  PreferredMfaSetting?: string;
}

const hasAnyMfaSetting = (body: GetUserMfaFields): boolean =>
  (body.UserMFASettingList?.length ?? 0) > 0 || Boolean(body.PreferredMfaSetting);

export async function getMfaEnabledFromCognito(): Promise<boolean> {
  const { tokens } = await fetchAuthSession();
  const accessToken = tokens?.accessToken;
  if (!accessToken) {
    throw new Error('No signed-in access token; cannot read MFA status');
  }
  const response = await fetch(getCognitoIdpEndpoint(), {
    method: 'POST',
    headers: {
      'content-type': 'application/x-amz-json-1.1',
      'x-amz-target': 'AWSCognitoIdentityProviderService.GetUser',
    },
    body: JSON.stringify({ AccessToken: accessToken.toString() }),
  });
  if (!response.ok) {
    throw new Error(await extractCognitoErrorMessage(response));
  }
  const body = (await response.json()) as GetUserMfaFields;
  return hasAnyMfaSetting(body);
}
