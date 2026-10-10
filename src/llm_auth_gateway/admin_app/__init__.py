"""The LAG admin app (#64): operators manage keys and console accounts in a browser.

A separate process from the gateway. It reaches the same Redis through the shared admin
operations (`llm_auth_gateway.admin_ops`) with its own actor and paths, and reads the audit
ledger from PostgreSQL. Installed with the `admin` extra; run as `wmah-lag-admin`.
"""
