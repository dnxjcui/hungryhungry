"""Category tree and merchant-rule API endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Query
from pydantic import BaseModel

from hungryhungry import categories
from hungryhungry.db import db_setup
from hungryhungry.process_llm import suggest_categories

router = APIRouter(prefix="/categories", tags=["categories"])


@router.get("/tree")
def category_tree(include_inactive: bool = Query(True)) -> list[dict]:
    return categories.get_category_tree(include_inactive=include_inactive)


@router.get("/names")
def category_names(active_only: bool = Query(True)) -> list[str]:
    return categories.get_all_category_names(active_only=active_only)


class AddCategoryBody(BaseModel):
    name: str
    parent_name: str | None = None


@router.post("")
def add_category(body: AddCategoryBody) -> dict:
    return categories.add_category(body.name, body.parent_name)


class AddWithChildrenBody(BaseModel):
    name: str
    children: list[str]


@router.post("/with-children")
def add_category_with_children(body: AddWithChildrenBody) -> dict:
    categories.add_category_with_children(body.name, body.children)
    return {"added": body.name, "children": body.children}


class RenameCategoryBody(BaseModel):
    name: str


@router.post("/{category_id}/rename")
def rename(category_id: int, body: RenameCategoryBody) -> dict:
    return categories.rename_category(category_id, body.name)


@router.post("/{category_id}/deactivate")
def deactivate(category_id: int) -> dict:
    return categories.deactivate_category(category_id)


@router.delete("/{category_id}")
def delete_category(category_id: int) -> dict:
    return categories.delete_category(category_id)


class ReparentBody(BaseModel):
    new_parent_id: int


@router.post("/{category_id}/reparent")
def reparent(category_id: int, body: ReparentBody) -> dict:
    return categories.reparent_category(category_id, body.new_parent_id)


@router.post("/{category_id}/reactivate")
def reactivate(category_id: int) -> dict:
    return categories.reactivate_category(category_id)


@router.post("/suggest")
def suggest() -> list[dict]:
    return suggest_categories()


rules_router = APIRouter(prefix="/merchant-rules", tags=["merchant-rules"])


@rules_router.get("")
def list_rules() -> list[dict]:
    return categories.list_merchant_rules()


class SetRuleBody(BaseModel):
    merchant_name: str
    category: str


@rules_router.post("")
def set_rule(body: SetRuleBody) -> dict:
    updated = categories.set_merchant_category(body.merchant_name, body.category)
    return {"updated": updated}


@rules_router.delete("/{rule_id}")
def delete_rule(rule_id: int) -> dict:
    categories.remove_merchant_rule(rule_id)
    return {"deleted": rule_id}


merchants_router = APIRouter(prefix="/merchants", tags=["merchants"])


@merchants_router.get("")
def list_merchants() -> list[dict]:
    with db_setup.get_connection() as conn:
        rows = conn.execute(
            "SELECT m.id, m.normalized_name, "
            "(SELECT COUNT(*) FROM merchant_raw_names r WHERE r.merchant_id = m.id) AS raw_count "
            "FROM merchants m ORDER BY m.normalized_name"
        ).fetchall()
    return [dict(r) for r in rows]


@merchants_router.get("/{merchant_id}/raw-names")
def merchant_raw_names(merchant_id: int) -> list[dict]:
    with db_setup.get_connection() as conn:
        rows = conn.execute(
            "SELECT id, raw_name FROM merchant_raw_names WHERE merchant_id = ? ORDER BY raw_name",
            (merchant_id,),
        ).fetchall()
    return [dict(r) for r in rows]
