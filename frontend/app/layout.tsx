import type { Metadata } from "next";
import { Plus_Jakarta_Sans, DM_Sans, IBM_Plex_Mono } from "next/font/google";
import InteractiveDotCanvas from "@/components/InteractiveDotCanvas";
import "./globals.css";

const plusJakarta = Plus_Jakarta_Sans({
  subsets: ["latin"],
  variable: "--font-display",
  weight: ["500", "600", "700"],
  display: "swap",
});

const dmSans = DM_Sans({
  subsets: ["latin"],
  variable: "--font-sans",
  weight: ["400", "500", "600"],
  display: "swap",
});

const ibmPlexMono = IBM_Plex_Mono({
  subsets: ["latin"],
  variable: "--font-mono",
  weight: ["400", "500", "600"],
  display: "swap",
});

export const metadata: Metadata = {
  title: "CouncilExec — 3-Company Technical Deliberation Workspace",
  description:
    "Floating glass deliberation studio for multi-company architecture deliberation, web-grounded citations, and durable HITL approvals.",
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html
      lang="en"
      className={`${plusJakarta.variable} ${dmSans.variable} ${ibmPlexMono.variable} dark`}
    >
      <body className="min-h-screen full-stitch-canvas text-[#FAFAFA] font-sans antialiased relative selection:bg-sem-indigo/30">
        <InteractiveDotCanvas />
        <div className="relative z-10">{children}</div>
      </body>
    </html>
  );
}
