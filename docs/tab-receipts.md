# Receipts Tab

## What it shows

Receipt management: upload, OCR processing, price review, matching to bank
transactions, and duplicate detection.

### Upload section

Accepts `.jpg`, `.jpeg`, `.png`, `.heic`, `.heif`, `.pdf` files. Uploaded via
multipart POST to `/api/receipts/upload`. Files are:

1. Hash-checked against existing receipts (exact byte duplicate → rejected)
2. Copied to `data/receipts/pending/` with an anonymized filename
   (date-prefixed random hash, never the original name)
3. Registered in the `receipts` table

Processing (OCR + LLM parse) happens during the next "Categorize Now" batch or
via manual "Reprocess" on a specific receipt.

### Price Review table

Shows receipt items where the two OCR passes disagreed on price. Each row has:
- Merchant, item name, pass 1 price, pass 2 price
- An editable "Correct" field for manual correction
- "Save" button that marks the item as `user_corrected` and includes it in totals

### Ambiguous Matches

Receipts that couldn't be auto-matched to a bank transaction. Shows the receipt
(merchant, date, total) with up to 5 candidate transactions. User can:
- **Link** to a specific transaction
- **Leave unmatched** (receipt items count as separate cash spend)

### Duplicate Comparison

When the LLM detects a receipt with the same merchant + date + total as an
existing one, it's flagged as a potential duplicate with `needs_review=1`.

- Shows flagged receipt alongside the original (side-by-side images)
- **"Yes, it's a duplicate"**: hard deletes the duplicate (removes DB row,
  receipt items, and the image file from disk)
- **"No, keep it"**: clears the duplicate flag, sets match_status to
  `unmatched` so it enters normal matching

### All Receipts table

Columns: chevron (expand) → date → merchant → total → processed → discrepancy
→ match status → actions (remove ✕, reprocess ↻, restore ↻)

**Expandable rows**: click the chevron to see itemized breakdown with:
- Item name, category (editable dropdown), price, quantity, verification status
- Category dropdown lists all active categories, changes save immediately

**Reprocess**: runs synchronous OCR + LLM parse + matching on a single receipt.
Uses `keep_alive="1m"` so the model stays loaded for quick follow-ups.

### Receipt item category editing

Each item in the expanded receipt view has an editable category dropdown.
Changing the category immediately saves via
`POST /receipts/{receipt_id}/items/{item_id}/category`.

## Duplicate detection flow

1. **Upload time**: exact byte-hash check (`source_hash`). Rejects identical
   re-uploads before writing to disk.
2. **Parse time** (during batch): content-based check via
   `_check_duplicate_receipt()` — matches on merchant name + date + near-exact
   total. Sets `duplicate_of_receipt_id` and `needs_review=1`.
3. **User review**: confirm (hard delete) or reject (keep as separate receipt).

## Merchant resolution

After LLM parsing extracts a merchant name from a receipt, the merchant
resolution harness (`merchant_resolution.py`) attempts to link it to a known
bank merchant:

1. Fuzzy-match the extracted name against the `merchants` table
2. If ambiguous, pull stored example receipts for each candidate
3. A second LLM call compares the receipt's OCR text against examples
4. If confident (≥0.5), stores the `bank_merchant_id` on the receipt

This makes receipt→transaction matching deterministic: both sides share a
merchant_id, so matching needs only amount + date.

## API endpoints

| Method | Path | Handler |
|--------|------|---------|
| POST | `/api/receipts/upload` | `receipt_watcher.register_receipt_bytes()` |
| GET | `/api/receipts` | List all receipts (last 100) |
| GET | `/api/receipts/{id}/items` | Receipt items for a receipt |
| GET | `/api/receipts/{id}/image` | Serves receipt image (HEIC→PNG, PDF→PNG) |
| POST | `/api/receipts/{id}/remove` | Soft-delete (is_removed=1) |
| POST | `/api/receipts/{id}/restore` | Restore (is_removed=0) |
| POST | `/api/receipts/{id}/reprocess` | Synchronous OCR + parse + match |
| GET | `/api/receipts/flagged-items` | Items needing price review |
| POST | `/api/receipts/save-corrections` | Save price corrections |
| GET | `/api/receipts/ambiguous` | Unmatched receipts with candidates |
| POST | `/api/receipts/{receipt_id}/link/{txn_id}` | Manual receipt→transaction link |
| POST | `/api/receipts/{receipt_id}/unlink` | Leave receipt unmatched |
| GET | `/api/receipts/duplicates` | Duplicate pairs for review |
| POST | `/api/receipts/{id}/confirm-duplicate` | Hard delete duplicate |
| POST | `/api/receipts/{id}/reject-duplicate` | Keep as separate receipt |
| POST | `/api/receipts/{id}/items/{item_id}/category` | Update item category |
| POST | `/api/receipts/{id}/assign-merchant` | Manually assign merchant |

## Frontend components

- `ReceiptsPage.tsx` — page layout, upload, flagged items, ambiguous matches
- `ReceiptsTable.tsx` — all-receipts table with expandable item rows
- `DuplicateCompare.tsx` — side-by-side duplicate comparison
