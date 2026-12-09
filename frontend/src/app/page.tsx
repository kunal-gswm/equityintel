import { BackendHealthStatus } from "@/components/BackendHealthStatus";
import { ResearchWorkspace } from "@/features/research/ResearchWorkspace";

export default function HomePage() {
  return (
    <>
      <ResearchWorkspace />

      <section className="surface-card" aria-labelledby="system-status-heading">
        <h2 id="system-status-heading" className="section-heading">
          System Status
        </h2>
        <BackendHealthStatus />
      </section>
    </>
  );
}
