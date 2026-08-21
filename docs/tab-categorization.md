# Categorization Tab

## What it shows

The spending categorization hub: visual breakdowns, the category tree, LLM
suggestions, and a full transaction browser with inline editing.

### Spending Breakdown (pie chart)

Donut chart showing spend per category for the selected time frame (7d / 30d /
1y). Colors are stable across time frame changes — each category is assigned a
color based on its alphabetical position among all category names.

- **Tooltip**: white text with black outline (no background box)
- **Legend**: bottom-aligned, colored labels
- **Data**: `analytics.get_category_breakdown()` — respects the
  matched-receipt double-counting rule (see `docs/categorization.md`)

### Category Flow (Sankey diagram)

Shows how "Total Spending" flows through top-level categories into
sub-categories. Built with Recharts' Sankey component. Only categories with
actual spend in the selected period appear.

- **Endpoint**: `GET /api/analytics/category-flow?start=&end=`
- **Logic**: walks the category tree to find each transaction's top-level
  ancestor, building nodes and links for Total → top-level → sub-categories

### Category Tree

Interactive SVG visualization of the full category hierarchy.

- **Layout**: custom subtree-width algorithm — each leaf node gets equal
  horizontal space, parents center above their children, L-shaped SVG paths
  connect levels
- **Click**: toggles active/inactive (deactivation cascades to children,
  reassigns existing transactions/receipt items/merchant rules to the parent)
- **Right-click**: context menu with Add child, Rename, Deactivate/Reactivate
- **Root**: "All Spending (Other By Default)" — cannot be deactivated

### Category Suggestions

LLM-powered suggestions for new categories based on uncategorized transaction
patterns. Each suggestion can be accepted (adds the category + children) or
dismissed.

### Transaction Browser

Filterable table of recent transactions. Click a category in the filter to see
only those transactions.

- **Columns**: date, merchant (raw bank name shown in grey parentheses when
  different from normalized), amount, category (editable dropdown)
- **Merchant rules**: changing a transaction's category via the dropdown creates
  a persistent merchant→category rule that auto-applies to all future
  transactions from that merchant

### Re-scan on child category addition

When adding a child category to a parent, transactions categorized as the
parent from the last 30 days are cleared for re-categorization. Receipt items
under the parent from recent receipts are also cleared. This ensures the LLM
can assign the new, more specific child category on the next batch run.

## API endpoints

| Method | Path | Handler |
|--------|------|---------|
| GET | `/api/categories/tree?include_inactive=` | `categories.get_category_tree()` |
| GET | `/api/categories/names?active_only=` | `categories.get_all_category_names()` |
| POST | `/api/categories` | `categories.add_category()` |
| POST | `/api/categories/with-children` | `categories.add_category_with_children()` |
| POST | `/api/categories/{id}/deactivate` | `categories.deactivate_category()` |
| POST | `/api/categories/{id}/reactivate` | `categories.reactivate_category()` |
| POST | `/api/categories/{id}/rename` | `categories.rename_category()` |
| POST | `/api/categories/suggest` | `process_llm.suggest_categories()` |
| GET | `/api/analytics/category-breakdown?start=&end=` | `analytics.get_category_breakdown()` |
| GET | `/api/analytics/category-flow?start=&end=` | Sankey data (nodes + links) |
| GET | `/api/transactions?category=&limit=` | Filtered transaction list |
| POST | `/api/transactions/batch-update-category` | Bulk merchant rule updates |
| GET | `/api/merchant-rules` | `categories.list_merchant_rules()` |
| POST | `/api/merchant-rules` | `categories.set_merchant_category()` |
| DELETE | `/api/merchant-rules/{id}` | `categories.remove_merchant_rule()` |
| GET | `/api/merchants` | List normalized merchants |
| GET | `/api/merchants/{id}/raw-names` | Raw bank names for a merchant |

## Frontend components

- `CategorizationPage.tsx` — page layout, time frame selector, data fetching
- `CategoryPieChart.tsx` — Recharts donut with stable colors + custom tooltip
- `CategorySankey.tsx` — Recharts Sankey with custom node/link renderers
- `CategoryTree.tsx` — custom SVG tree with interactive nodes
- `TreeContextMenu.tsx` — right-click context menu for tree operations
- `CategorySuggestions.tsx` — LLM suggestion cards with accept/dismiss
- `TransactionBrowser.tsx` — filterable transaction table with category editing
