"""Who may do what. Roles follow the personas in section 2 of the PRD."""

PERMISSIONS: dict[str, set[str]] = {
    "owner": {
        "orders:read", "orders:write", "approvals:decide", "inventory:read", "inventory:write",
        "fulfil:read", "fulfil:write", "receivables:read", "receivables:write", "parties:read",
        "parties:write", "credit:write", "products:write", "alerts:read", "audit:read",
        "imports:write", "policy:read", "policy:write",
    },
    "operations": {
        "orders:read", "orders:write", "approvals:decide", "inventory:read", "fulfil:read",
        "parties:read", "parties:write", "products:write", "alerts:read",
    },
    "finance": {
        "orders:read", "approvals:decide", "receivables:read", "receivables:write",
        "parties:read", "alerts:read",
    },
    "warehouse": {"inventory:read", "inventory:write", "fulfil:read", "fulfil:write", "alerts:read"},
    # Tenant configuration only: no orders, stock or receivables.
    "admin": {"users:write", "policy:read", "policy:write", "imports:write", "audit:read"},
}
ROLES = tuple(PERMISSIONS)
