import hashlib
from collections.abc import Callable

from ..context import Actor
from ..db import one
from ..errors import AppError
from ..jsonutil import dumps, jsonb, plain


def run_once(conn, actor: Actor, scope: str, key: str | None, request, action: Callable[[], tuple[int, dict]]):
    """Run `action` once per key; a retry gets the first answer back.

    The key row and the action share a transaction. A concurrent duplicate waits
    on the key's unique index until the first commits, then replays its response.
    If the first rolls back, its key goes too and the duplicate runs normally.
    """
    if not key or not 8 <= len(key) <= 200:
        raise AppError(400, "idempotency_key_required", "Send an Idempotency-Key header of 8 to 200 characters.")
    digest = hashlib.sha256(dumps(request).encode()).hexdigest()
    ids = (actor.tenant_id, actor.id, scope, key)
    claimed = one(conn, """INSERT INTO idempotency_key (tenant_id, actor_id, scope, key, request_hash)
                           VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING key""", (*ids, digest))
    if not claimed:
        seen = one(conn, """SELECT request_hash, status, response FROM idempotency_key
                            WHERE tenant_id=%s AND actor_id=%s AND scope=%s AND key=%s""", ids)
        if seen["request_hash"] != digest:
            raise AppError(409, "idempotency_key_reused", "That Idempotency-Key was used for a different request.")
        return seen["status"], seen["response"]
    status, response = action()
    conn.execute("""UPDATE idempotency_key SET status=%s, response=%s
                    WHERE tenant_id=%s AND actor_id=%s AND scope=%s AND key=%s""",
                 (status, jsonb(response), *ids))
    return status, plain(response)
