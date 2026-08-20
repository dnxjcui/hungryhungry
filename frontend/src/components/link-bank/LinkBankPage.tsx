import { useCallback, useEffect, useState } from "react";
import { apiGet, apiPost } from "../../api/client";
import type { Institution } from "../../types";
import "./LinkBankPage.css";

interface UnlinkResult {
  institution_name: string;
  revoked_via_plaid: boolean;
  reason_not_revoked: string | null;
}

declare global {
  interface Window {
    pywebview?: {
      api?: {
        open_link_window: (kind: string) => void;
      };
    };
  }
}

export default function LinkBankPage() {
  const [institutions, setInstitutions] = useState<Institution[]>([]);
  const [loading, setLoading] = useState(true);
  const [confirmId, setConfirmId] = useState<number | null>(null);
  const [unlinkResult, setUnlinkResult] = useState<UnlinkResult | null>(null);
  const [unlinking, setUnlinking] = useState(false);

  const loadData = useCallback(() => {
    apiGet<Institution[]>("/institutions").then((data) => {
      setInstitutions(data);
      setLoading(false);
    });
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const hasPywebview = !!window.pywebview?.api;

  const openLink = (kind: string) => {
    if (window.pywebview?.api) {
      window.pywebview.api.open_link_window(kind);
    }
  };

  const handleUnlink = async (id: number) => {
    setUnlinking(true);
    try {
      const result = await apiPost<UnlinkResult>(`/institutions/${id}/unlink`);
      setUnlinkResult(result);
      setConfirmId(null);
      loadData();
    } finally {
      setUnlinking(false);
    }
  };

  if (loading) return <p className="loading-text">Loading...</p>;

  return (
    <div className="link-bank-page">
      <h1>Link Bank</h1>

      {unlinkResult && (
        <div
          className={`unlink-result ${unlinkResult.revoked_via_plaid ? "success" : "warning"}`}
        >
          {unlinkResult.revoked_via_plaid ? (
            <>
              Removed {unlinkResult.institution_name} and revoked access with
              Plaid.
            </>
          ) : (
            <>
              Removed {unlinkResult.institution_name} from this app, but could
              not revoke access with Plaid (
              {unlinkResult.reason_not_revoked ?? "unknown reason"}). It may
              still count toward your Plaid connection limit &mdash; use{" "}
              <strong>Open Plaid Portal</strong> below to fully revoke it.
            </>
          )}
        </div>
      )}

      <section className="add-section">
        <h2>Add an Account</h2>
        <p className="add-hint">
          Opens a separate window to securely log into your bank or brokerage
          through Plaid. Works for any institution &mdash; search for it there.
        </p>
        {!hasPywebview && (
          <div className="pywebview-warn">
            Plaid Link requires the native app window. The Add buttons are
            disabled in the browser.
          </div>
        )}
        <div className="add-buttons">
          <button
            className="add-btn"
            onClick={() => openLink("bank")}
            disabled={!hasPywebview}
          >
            Add a Bank Account
          </button>
          <button
            className="add-btn"
            onClick={() => openLink("brokerage")}
            disabled={!hasPywebview}
          >
            Add an Investment Account
          </button>
        </div>
      </section>

      <section className="manage-section">
        <h2>Manage Connections</h2>

        <div className="portal-row">
          <a
            href="https://my.plaid.com/"
            target="_blank"
            rel="noopener noreferrer"
            className="portal-link"
          >
            Open Plaid Portal
          </a>
          <p className="portal-hint">
            Plaid&apos;s own consumer portal &mdash; log in with your phone
            number to see every connection you&apos;ve ever made through any
            Plaid-powered app (not just this one) and fully revoke access,
            independent of this app&apos;s local state.
          </p>
        </div>

        <div className="inst-list">
          {institutions.length === 0 ? (
            <p className="empty-hint">Nothing linked yet.</p>
          ) : (
            <>
              {institutions.map((inst) => (
                <div key={inst.id} className="inst-row">
                  <div className="inst-info">
                    <div className="inst-name">{inst.institution_name}</div>
                    <div className="inst-meta">
                      {inst.account_count} account(s) &mdash; last synced:{" "}
                      {inst.last_synced_at ?? "never"}
                    </div>
                  </div>
                  <div className="inst-actions">
                    {confirmId === inst.id ? (
                      <>
                        <button
                          className="confirm-btn"
                          onClick={() => handleUnlink(inst.id)}
                          disabled={unlinking}
                        >
                          {unlinking ? "Removing..." : "Confirm"}
                        </button>
                        <button
                          className="cancel-btn"
                          onClick={() => setConfirmId(null)}
                          disabled={unlinking}
                        >
                          Cancel
                        </button>
                      </>
                    ) : (
                      <button
                        className="remove-btn"
                        onClick={() => setConfirmId(inst.id)}
                      >
                        Remove
                      </button>
                    )}
                  </div>
                </div>
              ))}
              <p className="remove-hint">
                Removing here revokes via Plaid&apos;s API when possible and
                always hides it from this app immediately &mdash; use Plaid
                Portal above if you want to be certain access is fully revoked
                on Plaid&apos;s side.
              </p>
            </>
          )}
        </div>
      </section>

      <p className="post-add-hint">
        After adding an account, click <strong>Sync Now</strong> on the Overview
        page &mdash; no restart needed.
      </p>
    </div>
  );
}
