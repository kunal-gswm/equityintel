"use client";

import { useEffect, useRef, useState } from "react";
import { ApiClientError } from "@/lib/api/client";
import { searchSecurities } from "@/lib/api/research";
import type { SecuritySearchMatch, SecuritySearchResponse } from "@/types/research";

interface SecuritySearchPanelProps {
  selectedSecurityId: string | null;
  onSelectSecurity: (match: SecuritySearchMatch) => void;
}

type SearchState =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "ok"; response: SecuritySearchResponse }
  | { kind: "error"; message: string };

export function SecuritySearchPanel({
  selectedSecurityId,
  onSelectSecurity,
}: SecuritySearchPanelProps) {
  const [query, setQuery] = useState("");
  const [state, setState] = useState<SearchState>({ kind: "idle" });
  const requestSeqRef = useRef(0);

  useEffect(() => {
    const trimmed = query.trim();
    if (!trimmed) {
      requestSeqRef.current += 1;
      setState({ kind: "idle" });
      return;
    }

    const seq = ++requestSeqRef.current;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      setState({ kind: "loading" });
      try {
        const response = await searchSecurities(trimmed, controller.signal);
        if (seq === requestSeqRef.current) {
          setState({ kind: "ok", response });
        }
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
        if (seq === requestSeqRef.current) {
          const message =
            err instanceof ApiClientError
              ? err.detail
              : err instanceof Error
                ? err.message
                : "Failed to search securities";
          setState({ kind: "error", message });
        }
      }
    }, 280);

    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [query]);

  return (
    <div className="panel-stack">
      <div className="field-group">
        <label htmlFor="security-search-input" className="field-label">
          Search NSE / BSE Security
        </label>
        <input
          id="security-search-input"
          type="search"
          className="text-input"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Company name, symbol (e.g. RELIANCE), BSE code, or ISIN"
          autoComplete="off"
        />
      </div>

      {state.kind === "idle" && (
        <p className="muted-text">
          Enter a company name, NSE/BSE symbol, 6-digit BSE code, or 12-character ISIN.
        </p>
      )}

      {state.kind === "loading" && (
        <p className="muted-text" role="status">
          Searching securities...
        </p>
      )}

      {state.kind === "error" && (
        <div className="alert-box alert-error" role="alert">
          {state.message}
        </div>
      )}

      {state.kind === "ok" && state.response.matches.length === 0 && (
        <p className="muted-text">
          No matching securities found for &ldquo;{state.response.query}&rdquo;.
        </p>
      )}

      {state.kind === "ok" && state.response.matches.length > 0 && (
        <div className="panel-stack">
          {state.response.resolution_status === "ambiguous" && (
            <p className="muted-text">
              Multiple listings matched. Select the exact NSE or BSE listing below.
            </p>
          )}
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Issuer</th>
                  <th>Exchange</th>
                  <th>Symbol / BSE Code</th>
                  <th>Series</th>
                  <th>ISIN</th>
                  <th>Status</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {state.response.matches.map((m) => {
                  const isSelected = m.security_id === selectedSecurityId;
                  return (
                    <tr
                      key={m.security_id}
                      className={isSelected ? "row-selected" : undefined}
                    >
                      <td>
                        <div className="cell-primary">{m.company_common_name}</div>
                        <div className="cell-secondary">{m.company_legal_name}</div>
                      </td>
                      <td className="mono">{m.exchange}</td>
                      <td className="mono">
                        {m.symbol}
                        {m.bse_security_code ? ` (${m.bse_security_code})` : ""}
                      </td>
                      <td className="mono">{m.series || "-"}</td>
                      <td className="mono">{m.isin}</td>
                      <td>
                        <span className="status-label">{m.listing_status}</span>
                      </td>
                      <td>
                        <button
                          type="button"
                          className={isSelected ? "btn-secondary" : "btn-primary"}
                          onClick={() => onSelectSecurity(m)}
                        >
                          {isSelected ? "Selected" : "Select"}
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
