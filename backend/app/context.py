from dataclasses import dataclass, field
from uuid import UUID, uuid4


@dataclass(frozen=True)
class Actor:
    """Who is acting, and the request they act through."""

    tenant_id: UUID
    type: str  # user | agent | system
    label: str
    id: UUID | None = None
    role: str = ""
    permissions: frozenset[str] = frozenset()
    request_id: UUID = field(default_factory=uuid4)

    def can(self, permission: str) -> bool:
        return permission in self.permissions
