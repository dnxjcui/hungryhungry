import { useEffect, useState } from "react";
import { apiGet, apiPost } from "../../api/client";
import type { Account, LastSync, SyncSummary } from "../../types";
import BatchProgress from "./BatchProgress";
import "./OverviewPage.css";

function fmt(n: number | null): string {
  if (n == null) return "--";
  return n.toLocaleString("en-US", { style: "currency", currency: "USD" });
}

function fmtSyncTime(iso: string | null): string {
  if (!iso) return "Never";
  const d = new Date(iso + "Z");
  return (
    d.toLocaleString("en-US", { timeZone: "America/New_York" }) + " EST"
  );
}

export default function OverviewPage() {
  const [netWorth, setNetWorth] = useState<number | null>(null);
  const [mtdSpend, setMtdSpend] = useState<number | null>(null);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [lastSync, setLastSync] = useState<LastSync | null>(null);
  const [loading, setLoading] = useState(true);

  const [syncing, setSyncing] = useState(false);
  const [syncResult, setSyncResult] = useState<SyncSummary | null>(null);
  const [batchRunning, setBatchRunning] = useState(false);
  const [batchKey, setBatchKey] = useState(0);

  const loadData = () => {
    Promise.all([
      apiGet<{ net_worth: number }>("/analytics/net-worth"),
      apiGet<{ mtd_spend: number }>("/analytics/mtd-spend"),
      apiGet<Account[]>("/accounts"),
      apiGet<LastSync | null>("/accounts/last-sync"),
    ]).then(([nw, mtd, accts, sync]) => {
      setNetWorth(nw.net_worth);
      setMtdSpend(mtd.mtd_spend);
      setAccounts(accts);
      setLastSync(sync);
      setLoading(false);
    });
  };

  useEffect(() => {
    loadData();
    apiGet<{ running: boolean }>("/batch/status").then((s) =>
      setBatchRunning(s.running)
    );
  }, []);

  const handleSync = async () => {
    setSyncing(true);
    setSyncResult(null);
    try {
      const result = await apiPost<SyncSummary>("/sync/run");
      setSyncResult(result);
      loadData();
    } finally {
      setSyncing(false);
    }
  };

  const [batchMessage, setBatchMessage] = useState<string | null>(null);

  const handleCategorize = async () => {
    setBatchMessage(null);
    const res = await apiPost<{ started: boolean; reason?: string }>("/batch/run");
    if (res.started) {
      setBatchRunning(true);
      setBatchKey((k) => k + 1);
    } else if (res.reason === "nothing_to_process") {
      setBatchMessage("Nothing to process — no uncategorized transactions or unprocessed receipts.");
    }
  };

  if (loading) return <p className="loading-text">Loading...</p>;

  const grouped = new Map<string, Account[]>();
  for (const a of accounts) {
    const list = grouped.get(a.institution_name) ?? [];
    list.push(a);
    grouped.set(a.institution_name, list);
  }

  return (
    <div className="overview-page">
      <h1>Overview</h1>

      <div className="action-row">
        <button
          className="action-btn primary"
          onClick={handleSync}
          disabled={syncing}
        >
          {syncing ? "Syncing..." : "Sync Now"}
        </button>
        <button
          className="action-btn"
          onClick={handleCategorize}
          disabled={batchRunning}
        >
          Categorize Now
        </button>
      </div>

      {syncResult && (
        <div
          className={`sync-result ${syncResult.errors.length > 0 ? "sync-warning" : "sync-ok"}`}
        >
          {syncResult.errors.length > 0
            ? `Synced with ${syncResult.errors.length} issue(s): ${syncResult.errors.join("; ")}`
            : `Synced ${syncResult.items_synced} institution(s), ${syncResult.transactions_added} new transaction(s).`}
        </div>
      )}

      {batchMessage && (
        <div className="batch-result batch-info">
          <span>{batchMessage}</span>
          <button className="dismiss-btn" onClick={() => setBatchMessage(null)}>
            Dismiss
          </button>
        </div>
      )}

      {batchRunning && <BatchProgress key={batchKey} />}

      <div className="metrics-row">
        <div className="metric-card">
          <div className="metric-label">Net Worth</div>
          <div className="metric-value">{fmt(netWorth)}</div>
        </div>
        <div className="metric-card">
          <div className="metric-label">Month-to-Date Spend</div>
          <div className="metric-value">{fmt(mtdSpend)}</div>
        </div>
      </div>

      <div className="sync-info">
        {lastSync ? (
          <span className="text-muted">
            Last synced: {lastSync.institution_name} &mdash;{" "}
            {fmtSyncTime(lastSync.last_synced_at)}
          </span>
        ) : (
          <span className="text-muted">No sync data yet</span>
        )}
      </div>

      <h2>Accounts</h2>
      <div className="accounts-table-wrapper">
        <table className="accounts-table">
          <thead>
            <tr>
              <th>Account</th>
              <th>Type</th>
              <th>Last 4</th>
              <th className="right">Balance</th>
            </tr>
          </thead>
          {[...grouped.entries()].map(([inst, accts]) => (
            <tbody key={inst}>
              <tr className="institution-row">
                <td colSpan={4}>{inst}</td>
              </tr>
              {accts.map((a, i) => (
                <tr key={`${inst}-${i}`}>
                  <td className="account-name">{a.name}</td>
                  <td className="text-muted">
                    {a.subtype ?? a.type}
                  </td>
                  <td className="text-muted">{a.mask ?? "--"}</td>
                  <td className="right">{fmt(a.current_balance)}</td>
                </tr>
              ))}
            </tbody>
          ))}
        </table>
      </div>
    </div>
  );
}
