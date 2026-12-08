import { BackendHealthStatus } from "@/components/BackendHealthStatus";

export default function HomePage() {
  return (
    <>
      <section className="surface-card" aria-labelledby="workspace-overview-heading">
        <h2 id="workspace-overview-heading" className="section-heading">
          Research Workspace
        </h2>
        <p className="body-text">
          This is the initial application shell for EQUITYINTEL. Security
          search, market-data ingestion, financial normalization, deterministic
          analytics, valuation, and report export are scheduled in subsequent
          tasks.
        </p>
      </section>

      <section className="surface-card" aria-labelledby="system-status-heading">
        <h2 id="system-status-heading" className="section-heading">
          System Status
        </h2>
        <BackendHealthStatus />
      </section>
    </>
  );
}
