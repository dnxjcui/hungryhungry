export interface Account {
  name: string;
  type: string;
  subtype: string | null;
  current_balance: number | null;
  available_balance: number | null;
  mask: string | null;
  institution_name: string;
}

export interface BalanceHistoryPoint {
  date: string;
  balance: number;
}

export interface LastSync {
  institution_name: string;
  last_synced_at: string | null;
}

export interface SyncSummary {
  items_synced: number;
  accounts_upserted: number;
  transactions_added: number;
  transactions_modified: number;
  transactions_removed: number;
  errors: string[];
}

export interface BatchSnapshot {
  running: boolean;
  done: number;
  total: number;
  step: string;
  feed: string[];
  summary: BatchSummary | null;
  error: string | null;
}

export interface BatchSummary {
  transactions_categorized: number;
  receipts_ocrd: number;
  receipts_parsed: number;
  receipts_matched: number;
  receipts_ambiguous: number;
  errors: string[];
}

export interface DailySpend {
  date: string;
  amount: number;
}

export interface CategoryBreakdown {
  category: string;
  amount: number;
}

export interface ProjectionPoint {
  date: string;
  balance: number;
  is_projected: boolean;
}

export interface CategoryNode {
  id: number;
  name: string;
  is_active: boolean;
  children: CategoryNode[];
}

export interface Transaction {
  id: number;
  date: string;
  raw_name: string;
  llm_normalized_merchant: string | null;
  amount: number;
  llm_category: string | null;
  matched_receipt_id: number | null;
}

export interface Receipt {
  id: number;
  date: string | null;
  uploaded_at: string;
  llm_merchant_name: string | null;
  llm_receipt_total: number | null;
  llm_processed: boolean;
  is_removed: boolean;
  match_status: string;
  has_discrepancy: boolean;
  image_path: string | null;
}

export interface ReceiptItem {
  id: number;
  item_name: string;
  category: string | null;
  price_final: number | null;
  quantity: number;
  verification_status: string;
  sort_order: number;
}

export interface Institution {
  id: number;
  institution_name: string;
  access_token_env_var: string;
  last_synced_at: string | null;
  account_count: number;
}

export interface SankeyData {
  nodes: { name: string }[];
  links: { source: number; target: number; value: number }[];
}

export interface MerchantRule {
  id: number;
  merchant_name: string;
  category: string;
}
