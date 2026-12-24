# 🍿 KernelWorx

A volunteer-run web application to help Scouts and families manage in-person popcorn sales for fundraising.

## Overview

KernelWorx is an open-source, serverless application designed for Scouting America units to track popcorn sales during fall fundraising campaigns. Built with modern web technologies and AWS services, it provides families with an easy-to-use interface for managing orders, tracking inventory, and generating reports.

## Features

- **Seller Profile Management**: Create and manage multiple seller profiles (for families with multiple Scouts)
- **Campaign Tracking**: Organize sales by yearly campaigns with automatic metadata inheritance
- **Order Management**: Track customer orders with payment methods, line items, and payment-confirmation status for public orders
- **Catalog Support**: Use admin-managed catalogs or create custom product catalogs
- **Sharing & Collaboration**: Share profiles with trusted adults (READ or WRITE permissions)
- **Reports**: Generate CSV/XLSX reports for unit submission and personal tracking
- **Social Login**: Sign in with a Google account
- **Privacy-First**: All data encrypted in-flight and at-rest

## Tech Stack

### Frontend
- **React** + **TypeScript** + **Vite**
- **Material-UI (MUI)** for components
- **Apollo Client** for GraphQL
- **react-router** for navigation

### Backend
- **AWS AppSync** (GraphQL API)
- **AWS Lambda** (Python 3.14)
- **Amazon DynamoDB** (14 separate tables)
- **Amazon Cognito** (Google social login and native email/password)
- **Amazon S3** (static hosting + payment QR code images; report exports run in the browser, with legacy `reports/` expiration/cleanup retained)
- **Amazon CloudFront** (CDN)

### Infrastructure
- **OpenTofu** for infrastructure as code
- **uv** for Python package management
- **npm** for frontend tooling

## Project Status

**Current Phase**: v1 - Live / Production

## Getting Started

### Prerequisites

- **uv** (Python package manager)
- **AWS CLI** (configured with credentials)
- **Docker** (for optional LocalStack testing)
- **Node.js** 24+ and **npm** v10+

### Installation

```bash
# Install Python dependencies
uv sync

# Install root Node.js dependencies (resolver bundling tooling)
npm install

# Install frontend dependencies
cd frontend && npm install
```

## Development

### Python/Backend Development

```bash
# Install dependencies
uv sync

# Format code
uv run ruff check --select I --fix src/ tests/
uv run ruff format src/ tests/
# or: uv run ruff check src/ tests/ (to only check formatting) 

# Type check
uv run mypy src/

# Run tests with coverage
uv run pytest tests/unit --cov=src --cov-fail-under=100
```

### Frontend Development

Run frontend commands from the `frontend/` directory:

```bash
cd frontend

# Install dependencies
npm install

# Start dev server
npm run dev

# Format and lint
npm run format
npm run lint

# Type check
npm run typecheck

# Run tests with coverage
npm run test -- --coverage
```

### OpenTofu Deployment

Use the deployment helper, which builds the Lambda layer, bundles the AppSync resolver JavaScript, and runs OpenTofu:

```bash
# Preview changes
./tofu/application/scripts/deploy.sh dev plan

# Deploy to dev environment
./tofu/application/scripts/deploy.sh dev apply
```

The helper sources the root `.env` for `TF_VAR_encryption_passphrase`, builds
`.build/lambda-layer`, and bundles the AppSync resolver JavaScript before
invoking `tofu`. If you run `tofu` directly, export
`TF_VAR_encryption_passphrase`, build the layer, and run
`npm install && npm run build:resolvers` at the repo root first.

## Architecture

For detailed architecture and requirements documentation, see:
- [AGENTS.md](AGENTS.md) - Agent rules, commands, and quality standards
- [docs/adr/](docs/adr/README.md) - Architecture Decision Records
- [docs/](docs/) - Developer guides and getting started instructions

## Testing

This project maintains **100% unit test coverage** for both Python and TypeScript code.

### Backend Testing
- **Unit tests**: `moto` for AWS service mocking
- **Integration tests**: LocalStack Pro (if OSS license approved) or AWS dev account

### Frontend Testing
- **Unit/Component tests**: Vitest with React Testing Library
- **E2E tests** (optional): Playwright

## Contributing

This is a volunteer-run project. Contributions are welcome! Please read [AGENTS.md](AGENTS.md) for development guidelines.

### Contribution Guidelines

1. **Never push directly to main** - always use pull requests
2. **100% test coverage required** - all tests must pass
3. **Follow code quality standards** - ruff (linting + import sorting + formatting), mypy (Python); ESLint, Prettier (TypeScript)
4. **Document your changes** - update README and relevant docs

## Code Quality

- **Python**: ruff (linting + import sorting + formatting) + mypy + pytest (100% coverage)
- **TypeScript**: ESLint + Prettier + Vitest (100% coverage)
- **Git workflow**: Feature branches + pull requests only

See [AGENTS.md](AGENTS.md) for detailed quality standards.

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## Volunteer Context

This project is volunteer-maintained and operated. Operating costs are paid by volunteers. If you find this project helpful, consider:

- Contributing code or documentation
- Reporting bugs and suggesting features
- [Sponsoring the project on GitHub Sponsors](https://github.com/sponsors/dmeiser)

## Privacy & Compliance

- **Data Encryption**: All data encrypted in-flight (HTTPS) and at-rest (AWS-owned/server-side encryption)
- **Privacy Policy**: Users are responsible for their own customer data; customer-level privacy requests are handled directly by sellers

## Support

For questions or issues, please open a GitHub issue. Response times may vary due to volunteer availability.

## Acknowledgments

Built for the Scouting America community by volunteers who understand the challenges of managing popcorn sales. Special thanks to all contributors and families who provided feedback.

---

**Note**: v1 is live. Development continues incrementally.
