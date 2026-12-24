from uuid import UUID

from ..context import Actor
from ..jsonutil import jsonb


def record(conn, actor: Actor, action: str, entity_type: str, entity_id, *, before=None, after=None,
           correlation_id: UUID | None = None) -> None:
    """Written in the same transaction as the change, so neither exists without the other."""
    conn.execute(
        """INSERT INTO audit_event (tenant_id, actor_type, actor_id, actor_label, action, entity_type,
             entity_id, before, after, correlation_id, request_id)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (actor.tenant_id, actor.type, actor.id, actor.label, action, entity_type, str(entity_id),
         jsonb(before), jsonb(after), correlation_id or actor.request_id, actor.request_id))
