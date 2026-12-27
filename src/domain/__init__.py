"""Pure domain logic for KernelWorx.

Modules in this package carry business rules with NO AWS dependencies (no
boto3, no botocore, no service clients): the Python standard library only,
plus the shared error vocabulary from ``utils.errors`` via the repo's
dual-import fallback. That keeps the rules unit-testable without mocks and
reusable from any handler layer.
"""
