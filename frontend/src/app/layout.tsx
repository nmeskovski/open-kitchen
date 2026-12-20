import type { Metadata, Viewport } from "next";
import "@fontsource/instrument-sans/400.css";
import "@fontsource/instrument-sans/500.css";
import "@fontsource/instrument-sans/600.css";
import "@fontsource/instrument-sans/700.css";
import "./globals.css";
import { Suspense, type ReactNode } from "react";
import { LoadingShell, Shell } from "@/components/Shell";
import { FactoryProvider } from "@/lib/useFactory";

export const metadata: Metadata = {
  title: "Imploa Factory",
  description: "See what your team and its AI agents are doing, what needs a decision, and what it costs.",
};

/** Edge to edge on phones with a notch; the shell pads itself with env(safe-area-inset-*). */
export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
};

/** Runs before first paint, so a saved theme never flashes the other one. Dark is the default. Key and values: ThemeToggle in Shell. */
const THEME_SCRIPT = `try{document.documentElement.dataset.theme=localStorage.getItem("imploa-factory:theme")==="light"?"light":"dark"}catch(e){document.documentElement.dataset.theme="dark"}`;

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" className="h-full" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      <body className="h-full">
        <FactoryProvider>
          {/* Shell reads the URL; Suspense gives prerendering a static fallback. */}
          <Suspense fallback={<LoadingShell />}>
            <Shell>{children}</Shell>
          </Suspense>
        </FactoryProvider>
      </body>
    </html>
  );
}
