import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "EQUITYINTEL | Indian Equity Research Workspace",
  description:
    "Deterministic equity research workspace for NSE and BSE listed securities.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body>
        <header className="shell-header">
          <div className="shell-header-inner">
            <h1 className="brand-title">EQUITYINTEL</h1>
            <p className="brand-subtitle">NSE / BSE Equity Research Workspace</p>
          </div>
        </header>
        <main className="shell-main">{children}</main>
      </body>
    </html>
  );
}
