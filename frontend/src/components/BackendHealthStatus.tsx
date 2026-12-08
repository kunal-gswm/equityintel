"use client";

import { useEffect, useState } from "react";

type HealthPayload = {
  status: string;
  service: string;
  environment: string;
};

type FetchState =
  | { kind: "loading" }
  | { kind: "ok"; data: HealthPayload }
  | { kind: "error"; message: string };

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000";

export function BackendHealthStatus() {
  const [state, setState] = useState<FetchState>({ kind: "loading" });

  useEffect(() => {
    let active = true;

    async function checkHealth() {
      try {
        const response = await fetch(`${API_BASE_URL}/api/v1/health`, {
          cache: "no-store",
        });
        if (!response.ok) {
          throw new Error(`HTTP ${response.status}`);
        }
        const data = (await response.json()) as HealthPayload;
        if (active) {
          setState({ kind: "ok", data });
        }
      } catch (err) {
        if (active) {
          const message =
            err instanceof Error ? err.message : "Unable to reach backend API";
          setState({ kind: "error", message });
        }
      }
    }

    void checkHealth();
    return () => {
      active = false;
    };
  }, []);

  return (
    <div className="surface-inset">
      <table className="status-table">
        <thead>
          <tr>
            <th>Component</th>
            <th>Endpoint</th>
            <th>Status</th>
            <th>Detail</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>Backend API</td>
            <td className="mono">{API_BASE_URL}/api/v1/health</td>
            <td>
              {state.kind === "loading" && (
                <span className="status-label">Checking</span>
              )}
              {state.kind === "ok" && (
                <span className="status-label status-label-ok">
                  {state.data.status}
                </span>
              )}
              {state.kind === "error" && (
                <span className="status-label status-label-error">
                  Unavailable
                </span>
              )}
            </td>
            <td className="mono">
              {state.kind === "loading" && "Connecting"}
              {state.kind === "ok" &&
                `${state.data.service} (${state.data.environment})`}
              {state.kind === "error" && state.message}
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  );
}
