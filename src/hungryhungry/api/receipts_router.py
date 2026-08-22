"""Receipt management API — upload, review, duplicates, reprocess, images."""

from __future__ import annotations

import datetime as dt
import io
from pathlib import Path

from fastapi import APIRouter, Query, UploadFile, File
from fastapi.responses import Response
from pydantic import BaseModel
from PIL import Image

from hungryhungry import config, matching, merchant_resolution, receipt_watcher
from hungryhungry.matching import receipt_category_label
from hungryhungry.db import db_setup
from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/receipts", tags=["receipts"])


@router.get("")
def list_receipts() -> list[dict]:
    with db_setup.get_connection() as conn:
        rows = conn.execute(
            "SELECT id, date, uploaded_at, llm_merchant_name, llm_receipt_total, "
            "llm_processed, has_discrepancy, match_status, is_removed, image_path "
            "FROM receipts ORDER BY COALESCE(date, uploaded_at) DESC LIMIT 100"
        ).fetchall()
    return [dict(r) for r in rows]


@router.post("/upload")
async def upload_receipt(file: UploadFile = File(...)) -> dict:
    data = await file.read()
    filename = file.filename or "receipt"
    try:
        receipt_id = receipt_watcher.register_receipt_bytes(filename, data)
    except ValueError as exc:
        return {"error": str(exc), "duplicate": True}
    return {"receipt_id": receipt_id}


@router.get("/{receipt_id}/items")
def receipt_items(receipt_id: int) -> list[dict]:
    with db_setup.get_connection() as conn:
        rows = conn.execute(
            "SELECT id, item_name, category, price_final, quantity, "
            "verification_status, sort_order "
            "FROM receipt_items WHERE receipt_id = ? ORDER BY sort_order",
            (receipt_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def _resolve_receipt_path(receipt_id: int) -> Path | None:
    with db_setup.get_connection() as conn:
        row = conn.execute(
            "SELECT image_path FROM receipts WHERE id = ?", (receipt_id,)
        ).fetchone()
    if not row or not row["image_path"]:
        return None
    path = Path(row["image_path"])
    if not path.is_absolute():
        path = config.REPO_ROOT / path
    return path if path.exists() else None


@router.get("/{receipt_id}/image")
def receipt_image(receipt_id: int, page: int = Query(0, ge=0)) -> Response:
    path = _resolve_receipt_path(receipt_id)
    if not path:
        return Response(status_code=404)

    suffix = path.suffix.lower()

    if suffix in (".heic", ".heif"):
        from pillow_heif import register_heif_opener
        register_heif_opener()
        img = Image.open(path)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return Response(content=buf.getvalue(), media_type="image/png")

    if suffix == ".pdf":
        import pymupdf as fitz
        with fitz.open(str(path)) as doc:
            page_idx = min(page, len(doc) - 1)
            pix = doc[page_idx].get_pixmap(matrix=fitz.Matrix(2, 2))
            return Response(content=pix.tobytes("png"), media_type="image/png")

    return Response(content=path.read_bytes(), media_type=f"image/{suffix.lstrip('.')}")


@router.get("/{receipt_id}/page-count")
def receipt_page_count(receipt_id: int) -> dict:
    path = _resolve_receipt_path(receipt_id)
    if not path:
        return {"pages": 0}
    if path.suffix.lower() == ".pdf":
        import pymupdf as fitz
        with fitz.open(str(path)) as doc:
            return {"pages": len(doc)}
    return {"pages": 1}


@router.get("/{receipt_id}/item-page/{item_id}")
def item_page(receipt_id: int, item_id: int) -> dict:
    """Determine which page of a multi-page receipt an item most likely appears on."""
    with db_setup.get_connection() as conn:
        receipt = conn.execute(
            "SELECT ocr_text_pass1 FROM receipts WHERE id = ?", (receipt_id,)
        ).fetchone()
        item = conn.execute(
            "SELECT item_name, price_pass1, price_pass2 FROM receipt_items WHERE id = ? AND receipt_id = ?",
            (item_id, receipt_id),
        ).fetchone()
    if not receipt or not item or not receipt["ocr_text_pass1"]:
        return {"page": 0}

    pages = receipt["ocr_text_pass1"].split("\n\f\n")
    item_name = (item["item_name"] or "").lower()
    prices = [p for p in [item["price_pass1"], item["price_pass2"]] if p is not None]

    for i, page_text in enumerate(pages):
        lower = page_text.lower()
        if item_name and item_name in lower:
            return {"page": i}
        for price in prices:
            price_str = f"{price:.2f}"
            if price_str in page_text:
                return {"page": i}

    return {"page": 0}


@router.post("/{receipt_id}/remove")
def remove(receipt_id: int) -> dict:
    receipt_watcher.remove_receipt(receipt_id)
    return {"removed": receipt_id}


@router.post("/{receipt_id}/restore")
def restore(receipt_id: int) -> dict:
    with db_setup.get_connection() as conn:
        conn.execute(
            "UPDATE receipts SET is_removed = 0, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (receipt_id,),
        )
        conn.commit()
    return {"restored": receipt_id}


@router.post("/{receipt_id}/reprocess")
def reprocess(receipt_id: int) -> dict:
    from hungryhungry import ocr, process_llm

    receipt_watcher.reprocess_receipt(receipt_id)

    with db_setup.get_connection() as conn:
        row = conn.execute("SELECT image_path FROM receipts WHERE id = ?", (receipt_id,)).fetchone()
        if not row or not row["image_path"]:
            return {"error": "no image path"}

        path = Path(row["image_path"])
        if not path.is_absolute():
            path = config.REPO_ROOT / path

        ocr_result = ocr.run_ocr(path)
        pass1 = ocr_result.get("ocr_text_pass1") or ""
        pass2 = ocr_result.get("ocr_text_pass2") or ""
        conn.execute(
            "UPDATE receipts SET ocr_text_pass1=?, ocr_text_pass2=?, "
            "ocr_pass1_method=?, ocr_pass2_method=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (pass1, pass2,
             ocr_result["ocr_pass1_method"], ocr_result["ocr_pass2_method"], receipt_id),
        )
        conn.commit()

        if not pass1.strip() and not pass2.strip():
            return {"error": "OCR produced no text — the receipt image may be missing or unreadable"}

        process_llm.parse_single_receipt(conn, receipt_id, keep_alive="1m")
        conn.commit()

        match_result = matching.match_receipt(conn, receipt_id)
        conn.commit()

    return {"reprocessed": receipt_id, "match_result": match_result}


@router.get("/flagged-items")
def flagged_items() -> list[dict]:
    with db_setup.get_connection() as conn:
        rows = conn.execute(
            "SELECT ri.id, ri.receipt_id, r.date, r.llm_merchant_name, ri.item_name, "
            "ri.price_pass1, ri.price_pass2, ri.price_final "
            "FROM receipt_items ri JOIN receipts r ON r.id = ri.receipt_id "
            "WHERE ri.verification_status = 'needs_review' AND r.is_removed = 0 "
            "ORDER BY r.date DESC"
        ).fetchall()
    return [dict(r) for r in rows]


class CorrectionItem(BaseModel):
    item_id: int
    correct_price: float


class SaveCorrectionsBody(BaseModel):
    corrections: list[CorrectionItem]


@router.post("/save-corrections")
def save_corrections(body: SaveCorrectionsBody) -> dict:
    now = dt.datetime.now().isoformat()
    updated = 0
    with db_setup.get_connection() as conn:
        for c in body.corrections:
            conn.execute(
                "UPDATE receipt_items SET price_final=?, verification_status='user_corrected', "
                "verified_by='user', verified_at=?, include_in_totals=1, "
                "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (c.correct_price, now, c.item_id),
            )
            updated += 1
        conn.commit()
    return {"updated": updated}


@router.get("/ambiguous")
def ambiguous_receipts() -> list[dict]:
    with db_setup.get_connection() as conn:
        receipts = conn.execute(
            "SELECT * FROM receipts WHERE match_status = 'unmatched' AND needs_review = 1 "
            "AND llm_processed = 1 AND is_removed = 0 ORDER BY date DESC"
        ).fetchall()

        result = []
        for r in receipts:
            receipt = dict(r)
            candidates = matching.find_candidate_transactions(conn, receipt)[:5]
            result.append({
                "receipt": {
                    "id": receipt["id"],
                    "date": receipt["date"],
                    "merchant": receipt["llm_merchant_name"],
                    "total": receipt["llm_receipt_total"],
                },
                "candidates": [
                    {"id": t["id"], "date": t["date"],
                     "merchant": t.get("llm_normalized_merchant") or t["raw_name"],
                     "amount": t["amount"]}
                    for t in candidates
                ],
            })
    return result


@router.post("/{receipt_id}/link/{txn_id}")
def link_receipt(receipt_id: int, txn_id: int) -> dict:
    with db_setup.get_connection() as conn:
        cat_label = receipt_category_label(conn, receipt_id)
        update_sql = "UPDATE transactions SET matched_receipt_id=?"
        params: list = [receipt_id]
        if cat_label:
            update_sql += ", llm_category=?"
            params.append(cat_label)
        update_sql += ", updated_at=CURRENT_TIMESTAMP WHERE id=?"
        params.append(txn_id)
        conn.execute(update_sql, params)
        conn.execute(
            "UPDATE receipts SET match_status='matched', needs_review=0, "
            "updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (receipt_id,),
        )
        conn.commit()
    return {"linked": True}


@router.post("/{receipt_id}/unlink")
def unlink_receipt(receipt_id: int) -> dict:
    with db_setup.get_connection() as conn:
        conn.execute(
            "UPDATE receipts SET match_status='manually_unmatched', needs_review=0, "
            "updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (receipt_id,),
        )
        conn.commit()
    return {"unlinked": True}


@router.get("/duplicates")
def duplicate_receipts() -> list[dict]:
    with db_setup.get_connection() as conn:
        rows = conn.execute(
            "SELECT r.id, r.date, r.llm_merchant_name, r.llm_receipt_total, "
            "r.image_path, r.uploaded_at, "
            "orig.id AS original_id, orig.date AS original_date, "
            "orig.llm_merchant_name AS original_merchant, "
            "orig.llm_receipt_total AS original_total, orig.image_path AS original_image_path, "
            "orig.uploaded_at AS original_uploaded_at "
            "FROM receipts r JOIN receipts orig ON orig.id = r.duplicate_of_receipt_id "
            "WHERE r.duplicate_of_receipt_id IS NOT NULL AND r.needs_review = 1 "
            "AND r.is_removed = 0 ORDER BY r.date DESC"
        ).fetchall()
    return [dict(r) for r in rows]


@router.post("/{receipt_id}/confirm-duplicate")
def confirm_duplicate(receipt_id: int) -> dict:
    with db_setup.get_connection() as conn:
        row = conn.execute(
            "SELECT image_path FROM receipts WHERE id = ?", (receipt_id,)
        ).fetchone()
        if not row:
            return {"error": "not found"}
        conn.execute("DELETE FROM receipt_items WHERE receipt_id = ?", (receipt_id,))
        conn.execute(
            "DELETE FROM merchant_receipt_examples WHERE receipt_id = ?", (receipt_id,)
        )
        conn.execute("DELETE FROM receipts WHERE id = ?", (receipt_id,))
        conn.commit()
        if row["image_path"]:
            image = Path(row["image_path"])
            if not image.is_absolute():
                image = config.REPO_ROOT / image
            if image.exists():
                image.unlink()
    return {"deleted": True}


@router.post("/{receipt_id}/reject-duplicate")
def reject_duplicate(receipt_id: int) -> dict:
    with db_setup.get_connection() as conn:
        conn.execute(
            "UPDATE receipts SET duplicate_of_receipt_id=NULL, needs_review=0, "
            "match_status='unmatched', updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (receipt_id,),
        )
        conn.commit()
    return {"rejected": True}


class UpdateItemCategoryBody(BaseModel):
    category: str | None


@router.post("/{receipt_id}/items/{item_id}/category")
def update_item_category(receipt_id: int, item_id: int, body: UpdateItemCategoryBody) -> dict:
    with db_setup.get_connection() as conn:
        row = conn.execute(
            "SELECT id FROM receipt_items WHERE id = ? AND receipt_id = ?",
            (item_id, receipt_id),
        ).fetchone()
        if not row:
            return {"error": "item not found"}
        conn.execute(
            "UPDATE receipt_items SET category = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (body.category, item_id),
        )
        conn.commit()
    return {"updated": item_id, "category": body.category}


class AssignMerchantBody(BaseModel):
    merchant_id: int


@router.post("/{receipt_id}/assign-merchant")
def assign_merchant(receipt_id: int, body: AssignMerchantBody) -> dict:
    with db_setup.get_connection() as conn:
        conn.execute(
            "UPDATE receipts SET bank_merchant_id = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (body.merchant_id, receipt_id),
        )
        merchant_resolution.save_receipt_example(conn, body.merchant_id, receipt_id)
        conn.commit()
    return {"assigned": True}
