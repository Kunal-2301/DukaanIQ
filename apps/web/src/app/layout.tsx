import type { Metadata, Viewport } from "next";
import { Anek_Devanagari, Anek_Latin } from "next/font/google";
import { Providers } from "./providers";
import "./globals.css";

const latin = Anek_Latin({ subsets: ["latin", "latin-ext"], axes: ["wdth"], variable: "--font-anek-latin", display: "swap" });
// Devanagari (251 KB) is fetched only when Hindi text is on screen, and without the width axis, which would make it
// 709 KB: Hindi headings are set at normal width; figures use the Latin face and stay condensed.
const deva = Anek_Devanagari({ subsets: ["devanagari"], variable: "--font-anek-devanagari", display: "swap", preload: false });

export const metadata: Metadata = {
  title: { default: "DukaanIQ", template: "%s · DukaanIQ" },
  description: "Billing, stock, purchasing and insight for your shop.",
  manifest: "/manifest.webmanifest",
  applicationName: "DukaanIQ",
  appleWebApp: { capable: true, title: "DukaanIQ", statusBarStyle: "default" },
  icons: { icon: "/icon.svg", apple: "/icons/icon-192.png" },
};

export const viewport: Viewport = {
  themeColor: "#1e2a44",
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${latin.variable} ${deva.variable}`} suppressHydrationWarning>
      <body className="min-h-dvh antialiased">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
