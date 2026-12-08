// Root layout: wraps every page with the <html> and <body> tags, and loads the fonts.
import type { Metadata } from "next";
import { Instrument_Serif, Inter, Noto_Sans_Devanagari } from "next/font/google";
import "./globals.css";
import { cn } from "@/lib/utils";

// next/font downloads the fonts at build time and serves them from our own origin.
const inter = Inter({ subsets: ["latin"], variable: "--font-inter" });
// The display serif for headlines and page titles (2026-12-08 redesign). One weight only.
// preload: false keeps it off the Chat Page's first load (NFR-6, 200 KB): the Chat Page sets its
// headings in Inter, so the browser never fetches this font there.
const instrument = Instrument_Serif({
  subsets: ["latin"],
  weight: "400",
  variable: "--font-instrument",
  preload: false,
});
// Only the Devanagari subset. Its @font-face has a unicode-range, so the browser downloads
// it only when Hindi characters appear. preload: false keeps English pages from fetching it.
const devanagari = Noto_Sans_Devanagari({
  subsets: ["devanagari"],
  weight: ["400", "600", "700"],
  variable: "--font-devanagari",
  preload: false,
});

export const metadata: Metadata = {
  title: "SevaDesk · AI front desk for home-service businesses",
  description:
    "SevaDesk answers every customer chat, quotes your price, and books a free time, so AC, plumbing and electrical teams never miss a job.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={cn("h-full antialiased", inter.variable, instrument.variable, devanagari.variable)}>
      <body className="min-h-full flex flex-col">{children}</body>
    </html>
  );
}
