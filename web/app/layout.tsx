import type { Metadata } from "next";
import "./globals.css";
export const metadata: Metadata = {
  title: "Quant Brain — Research workspace",
  description:
    "Source-linked company research, financials and saved assumptions.",
};
export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
