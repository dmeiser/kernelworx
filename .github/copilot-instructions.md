````instructions
# KernelWorx - GitHub Copilot Instructions

Essential knowledge for GitHub Copilot when working on this volunteer-run Scouting America popcorn sales management application.

## 0. CRITICAL GIT AND DEPLOYMENT RULES

**NEVER push directly to main branch!**

- ❌ NEVER use `git push origin main`
- ❌ NEVER bypass pull requests
- ❌ NEVER approve PRs (`gh pr review --approve`)
- ❌ NEVER merge PRs (`gh pr merge`)
- ✅ ALWAYS work on feature branches
- ✅ ALWAYS create PRs for all changes
- ✅ Let humans review and approve PRs
- ✅ Let humans merge PRs after approval

**NEVER modify AWS resources directly without explicit permission!**

- ❌ NEVER run AWS CLI commands that modify resources (create, delete, update) without explicit user instruction
- ❌ NEVER manually delete AWS resources created by CloudFormation
- ❌ NEVER run `aws cloudformation update-stack` or similar commands without permission
- ❌ NEVER deploy to production environment without explicit permission
- ❌ NEVER run aws cloudformation delete-stack
- ❌ NEVER create situations where rollback will destroy resources
- ❌ NEVER perform AWS operations without understanding their impact on stack state
- ✅ You ARE permitted to deploy to **dev environment only** by running `./tofu/application/scripts/deploy.sh dev apply` from the repo root as part of normal workflow
- ✅ ALWAYS use `tofu plan` to preview changes before deploying
- ✅ ONLY use read-only AWS CLI commands (describe, list, get) for verification
- ✅ ASK before running any AWS command that modifies infrastructure outside of OpenTofu
- ✅ ALWAYS preserve existing resources (RemovalPolicy.RETAIN)
- ✅ ALWAYS import existing resources instead of creating new ones
- ✅ ALWAYS ask before running ANY AWS CLI command that modifies infrastructure
- ✅ ALWAYS fix problems via code changes, not by deleting resources


**NEVER modify .env files without explicit permission!**

- ❌ NEVER modify `tofu/.env` or `frontend/.env` without explicit user authorization
- ❌ NEVER add new environment variables to .env files without permission
- ❌ NEVER change existing values in .env files
- ✅ You MAY read .env.example files to understand configuration
- ✅ You MAY suggest changes to .env files, but ALWAYS ask first
- ✅ The .env files contain minimal configuration - most values are derived automatically

## 1. Project Architecture

**Full-stack serverless application**:
- **Frontend**: React + TypeScript + Vite + MUI + Apollo Client
- **API**: AWS AppSync (GraphQL)
- **Functions**: AWS Lambda (Python 3.14)
- **Data**: Amazon DynamoDB (ten separate tables)
- **Auth**: Amazon Cognito User Pools (Google social login and email/password)
- **Infrastructure**: OpenTofu (Infrastructure as Code)
- **Package Management**: uv (Python), npm (root tooling + frontend)

**Key Design Patterns**:
- **Multi-table DynamoDB**: Ten separate tables with named GSIs (see `tofu/application/modules/dynamodb/main.tf`)
- **GraphQL schema**: See `tofu/application/schema/schema.graphql`
- **Authorization**: Owner-based + Share-based (READ/WRITE permissions)
- **100% test coverage**: No exceptions, all tests must pass

## 2. Domain Model (Quick Reference)

**Core Entities**:
- **Account**: Cognito user + app metadata (`isAdmin`)
- **SellerProfile**: Individual seller (Scout), owned by Account
- **Campaign**: Fundraising campaign for a SellerProfile
- **Catalog**: Product catalog (admin-managed or user-created)
- **Order**: Customer order with line items, payment method
- **Share**: Per-profile access grant (READ or WRITE permissions)

**Key Relationships**:
- Account owns multiple SellerProfiles
- SellerProfile has multiple Campaigns
- Campaign uses one Catalog and has multiple Orders
- Share grants Account access to another Account's SellerProfile

## 3. Python Code Standards (Backend)

**CRITICAL**: 100% test coverage required. All tests must pass.

**Development Workflow**:
1. Write code
2. Write tests (100% coverage)
3. Run: `uv run ruff check --select I --fix src/ tests/`
4. Run: `uv run ruff format src/ tests/`
5. Run: `uv run mypy src/` (0 errors)
6. Run: `uv run pytest tests/unit --cov=src --cov-fail-under=100` (100% coverage, all pass)

**Configuration** (`pyproject.toml`):
```toml
[tool.ruff]
line-length = 120

[tool.ruff]
line-length = 120
lint.select = ["E", "F", "I"]

[tool.mypy]
strict = true
```

**Testing with moto**:
```python
from moto import mock_dynamodb
import boto3

@mock_dynamodb
def test_create_profile():
    # Create mock DynamoDB table
    dynamodb = boto3.resource('dynamodb', region_name='us-east-1')
    table = dynamodb.create_table(
        TableName='kernelworx-profiles-ue1-dev',
        KeySchema=[
            {'AttributeName': 'PK', 'KeyType': 'HASH'},
            {'AttributeName': 'SK', 'KeyType': 'RANGE'}
        ],
        # ... GSIs, etc.
    )
    # Test your function
    result = create_profile(...)
    assert result['profileId'] is not None
    # moto automatically cleans up all DynamoDB/S3 data after @mock_* decorator exits
```

**Test Cleanup Requirements**:
- **CRITICAL**: All automated tests (unit, integration, and any other) MUST clean up after themselves
- Each test must delete any DynamoDB records it created
- Each test must delete any S3 objects it created
- Before marking a test as "complete", verification is REQUIRED:
  1. The test must run and pass
  2. DynamoDB/S3 must be checked to confirm all test data has been deleted
- Use `@mock_dynamodb`, `@mock_s3`, etc. from `moto` - they automatically clean up when the test ends
- **Important**: Tests with leftover data (orphaned records) are INCOMPLETE and MUST be fixed before merge
- **Global cleanup** (integration tests): The global teardown process deletes all test user data EXCEPT Account records and Cognito user profiles. This allows tests to reuse the same test user accounts across multiple runs while cleaning up generated data (campaigns, orders, shares, invites, catalogs, etc.).

## 4. TypeScript/React Code Standards (Frontend)

**CRITICAL**: All tests must pass and frontend unit-test coverage must meet the thresholds in `vite.config.ts`. True 100% coverage of UI flows (MUI Select, dialogs, Apollo mutations, navigation) requires Playwright e2e tests; do not paper over jsdom-unreachable branches with `// v8 ignore` comments except as a last resort with a clear explanation.

**Development Workflow**:
1. Write component
2. Write tests covering reachable logic, branches, and error handlers
3. Run: `npm run lint`
4. Run: `npm run format`
5. Run: `npm run typecheck`
6. Run: `npm run test -- --coverage` (must pass the configured thresholds)

**Testing with Vitest**:
```typescript
import { render, screen } from '@testing-library/react';
import { MockedProvider } from '@apollo/client/testing';
import { ProfileCard } from './ProfileCard';

test('renders profile card with owner badge', () => {
  const mocks = [/* Apollo mocks */];
  
  render(
    <MockedProvider mocks={mocks}>
      <ProfileCard profileId="123" isOwner={true} />
    </MockedProvider>
  );
  
  expect(screen.getByText('Owner')).toBeInTheDocument();
});
```

**Accessibility Requirements**:
- All interactive elements must have ARIA labels
- Support keyboard navigation (Tab, Enter, Escape)
- High contrast colors (WCAG 2.1 AAA aspirational)
- Test with screen readers when possible

## 5. OpenTofu Infrastructure Patterns

**Module Organization**:
```hcl
# tofu/application/modules/dynamodb/main.tf
resource "aws_dynamodb_table" "profiles" {
  name         = "${var.name_prefix}-profiles-${var.region_abbrev}-${var.environment}"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "ownerAccountId"
  range_key    = "profileId"

  attribute {
    name = "ownerAccountId"
    type = "S"
  }
  attribute {
    name = "profileId"
    type = "S"
  }

  global_secondary_index {
    name            = "profileId-index"
    hash_key        = "profileId"
    projection_type = "ALL"
  }

  point_in_time_recovery {
    enabled = true
  }
}
```

**Environment-specific configuration**:
```hcl
# tofu/application/environments/dev/main.tf
module "dynamodb" {
  source      = "../../modules/dynamodb"
  environment = "dev"
  # ... other variables
}
```

## 6. Authorization Pattern

**Access Control Logic**:
```python
def check_profile_access(caller_account_id: str, profile_id: str, required_permission: str = "READ") -> bool:
    """
    Check if caller can perform required_permission on profile.
    
    Permissions: "READ", "WRITE"
    
    Returns True if:
    - Caller is owner (strongly consistent base-table lookup succeeds)
    - Caller has a Share with appropriate permissions AND the share's
      stored ownerAccountId still matches the profile's current owner
    
    Raises NOT_FOUND if the profile does not exist.
    Admin checks are performed separately via is_admin(); do not add them here.
    """
    # Check ownership with a strongly consistent base-table read
    # (utils.auth._is_profile_owner(tables.profiles, caller_account_id, db_profile_id))
    if profile_exists_for_owner(caller_account_id, profile_id):
        return True
    
    # Check shares with strongly consistent reads and validate against
    # the profile's current owner to reject stale/revoked shares.
    share = get_share(profile_id, caller_account_id)
    if share and share_still_valid(share, profile_id):
        return required_permission in share["permissions"]
    
    # Distinguish missing profiles from forbidden access
    if not profile_exists(profile_id):
        raise NotFound(f"Profile {profile_id} not found")
    
    return False
```

**Important implementation details**:
- Owner checks use strongly consistent `get_item` on the profiles base table.
- Share lookups use strongly consistent `get_item` / `BatchGetItem`.
- A share stores the `ownerAccountId` that existed when it was created; auth validates that owner still owns the profile. After an ownership transfer, old shares become invalid automatically because the old owner's base-table record is gone.
- Use `check_profile_access()` or `require_profile_access()` for access-control decisions. They read ownership from a strongly consistent base-table `get_item`; never authorize off the eventually consistent `profileId-index` GSI.

## 7. GraphQL Resolver Pattern - PREFER NON-LAMBDA

**⚠️ IMPORTANT**: Before creating a Lambda resolver, consider whether the operation can be expressed as a VTL, JavaScript, or Pipeline resolver first.

**Resolver Type Priority** (use first option that works):
1. **VTL Resolver** - Simple CRUD, single DynamoDB operation
2. **JavaScript Resolver** - ID generation, computed fields, simple logic
3. **Pipeline Resolver** - Multi-step operations (GSI query → update/delete)
4. **Lambda Resolver** - ONLY for external services (S3, SES email), Cognito admin APIs, or transactions

### VTL Resolver Example (preferred for simple queries):
```vtl
{
    "version": "2017-02-28",
    "operation": "Query",
    "query": {
        "expression": "PK = :pk AND begins_with(SK, :sk)",
        "expressionValues": {
            ":pk": $util.dynamodb.toDynamoDBJson($ctx.args.campaignId),
            ":sk": $util.dynamodb.toDynamoDBJson("ORDER#")
        }
    }
}
```

### JavaScript Resolver Example (for computed values):
```javascript
export function request(ctx) {
    const inviteCode = util.autoId().substring(0, 8).toUpperCase();
    return {
        operation: "PutItem",
        key: util.dynamodb.toMapValues({ PK: ctx.args.profileId, SK: `INVITE#${inviteCode}` }),
        attributeValues: util.dynamodb.toMapValues({
            inviteCode,
            expiresAt: util.time.nowEpochSeconds() + (14 * 24 * 60 * 60),
        }),
        condition: { expression: "attribute_not_exists(PK)" }  // Prevents collisions
    };
}

export function response(ctx) {
    return ctx.result;
}
```

### Pipeline Resolver (for GSI lookup → mutation):
Use when you need to query a GSI to find PK/SK, then update or delete the item.

### Lambda Resolver (ONLY when necessary):
```python
def lambda_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """Only use for: S3 operations, SES email, Cognito admin APIs, cross-table transactions."""
    # ...
```

**Currently required as Lambda:**
- `post-auth`, `pre-signup`, `pre-token-generation` (Cognito triggers)
- `admin-operations`, `delete-account` (Cognito admin APIs: AdminDeleteUser, AdminResetUserPassword, ListUsers)
- `delete-campaign-orders`, `delete-profile-cascade`, `transfer-ownership` (multi-table deletion/transfer transactions)
- `list-catalogs-in-use` (batch catalog in-use lookups)
- `request-qr-upload`, `confirm-qr-upload`, `generate-qr-code-presigned-url`, `delete-qr-code` (S3 payment-QR operations)
- `public-orders` (API-key order offer/receipt reads + SES confirmation email)
- `unit-operations`, `inventory-operations`, `order-operations`, `show-and-sell-operations` (multi-table inventory/order transactions)

## 8. Common Patterns

**DynamoDB Query Pattern** (multi-table):
```python
# Get all campaigns for a profile from the campaigns table
response = tables.campaigns.query(
    KeyConditionExpression='profileId = :profileId',
    ExpressionAttributeValues={':profileId': profile_id}
)
campaigns = response['Items']
```

**Reporting is browser-only** — there is no server-side report generation:

Reports (seller, scout campaign, show & sell, inventory/council, We Owe) are assembled client-side from the GraphQL datasets a page already fetched:

- `frontend/src/lib/reports/` — the `build*Report` builders, `loadUnitOrderLines`, `adaptGraphqlDatasets`
- `frontend/src/lib/reportExport.ts` — workbook assembly and export

The old `request-report`/`getUnitReport` Lambda handlers and the server-side openpyxl/S3 path are retired; the account-reporting role carries no S3 grants (the exports bucket remains only for payment-QR objects). Do not add report endpoints — extend the client builders.

## 9. Testing Requirements

**Backend (Python)**:
- 100% code coverage (enforced with `--cov-fail-under=100`)
- All tests must pass (zero failures)
- Use `moto` for AWS mocking
- Use `pytest` fixtures for test data

**Frontend (TypeScript/React)**:
- 100% code coverage
- All tests must pass
- Use Vitest for component tests
- Use MSW or Apollo MockedProvider for GraphQL mocking
- Test accessibility (ARIA labels, keyboard nav)

**Integration Tests** (Optional):
- Test against LocalStack Pro (if OSS license approved) or AWS dev account
- Validate end-to-end flows

## 10. Key Files Reference

- `AGENT.md`: Detailed AI agent rules and quality standards
- `docs/DEVELOPER_GUIDE.md`: Development workflow and code patterns
- `docs/GETTING_STARTED.md`: Setup and deployment instructions
- `tofu/application/schema/schema.graphql`: GraphQL API definition
- `tofu/application/modules/`: Infrastructure modules (DynamoDB, S3, Cognito, etc.)

## 11. Safety & Privacy Rules

- **NEVER commit secrets** (API keys, credentials)
- **NEVER delete user data** without explicit confirmation
- **Treat all PII as sensitive** (encrypt at rest and in-flight)
- **Test with test data only** (never production data)
- **Monitor AWS costs** (set budget alerts, use Free Tier)

## 12. Volunteer Context

**Remember**:
- This is a volunteer-run project with limited resources
- Optimize for simplicity and maintainability over perfection
- Document everything for future contributors
- Prefer AWS-managed services over custom solutions
- Cost-consciousness is critical (use serverless/pay-per-use)
- 100% test coverage ensures quality despite limited maintainer time

## 13. Quick Command Reference

**Backend (Python/OpenTofu)**:
```bash
# Install dependencies
uv sync

# Format code
uv run ruff check --select I --fix src/ tests/ && uv run ruff format src/ tests/ 

# Type check
uv run mypy src/

# Test with coverage
uv run pytest tests/unit --cov=src --cov-fail-under=100

# Deploy OpenTofu (from tofu/application/environments/dev directory)
cd tofu/application/environments/dev && tofu plan && tofu apply
```

**Frontend (React/TypeScript)**:
```bash
# Install dependencies
npm install

# Dev server
npm run dev

# Format & lint
npm run format && npm run lint

# Type check
npm run typecheck

# Test with coverage
npm run test -- --coverage
```

## 14. When in Doubt

- **Refer to AGENT.md and docs/** for requirements and architecture
- **Check AGENT.md** for detailed quality standards
- **Ask the repo owner** before making large design changes
- **Maintain 100% test coverage** - no exceptions!
````
