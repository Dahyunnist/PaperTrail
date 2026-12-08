"""SQL fragments for collection-level read authorization."""

from __future__ import annotations


def collection_read_predicate(alias: str = "col") -> str:
    if not alias.isidentifier():
        raise ValueError("invalid collection SQL alias")
    return (
        "EXISTS (SELECT 1 FROM collection_memberships acl "
        f"WHERE acl.collection_id={alias}.collection_id AND acl.user_id=? "
        f"AND acl.tenant_id={alias}.tenant_id "
        "AND acl.access_level IN ('owner','editor','reader') "
        "AND ((? IS NULL AND acl.access_level='owner') OR acl.tenant_id=?))"
    )


def collection_read_params(user_id: str, tenant_id: str | None) -> tuple[str, str | None, str | None]:
    return user_id, tenant_id, tenant_id
