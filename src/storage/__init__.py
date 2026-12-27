"""Transactional write helpers for Lambda handlers.

``uow`` batches DynamoDB writes into a single ``TransactWriteItems`` call and
owns the idempotency-marker conventions (fingerprint, key shape, replay read)
that every retried write path shares, so the retry-safety rules live in one
module instead of being re-derived per handler.
"""
