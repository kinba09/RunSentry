import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "RunSentry",
  description: "Framework-neutral AI agent observability and evaluation",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
