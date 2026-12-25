import type { Metadata } from "next"
import Script from "next/script"
import { Source_Sans_3, Geist_Mono } from "next/font/google"

import { Analytics } from "@vercel/analytics/next"
import { ThemeProvider } from "@/components/theme-provider"
import { Toaster } from "@/components/ui/toaster"
import { ServiceWorkerRegister } from "@/components/pwa/register-sw"
import { NetworkStatus } from "@/components/pwa/network-status"
import { SyncStatus } from "@/components/pwa/sync-status"
import "./globals.css"

// Source Sans 3, self-hosted via next/font. latin-ext covers Setswana
// characters (e.g. š, U+0161). One UI family; Geist_Mono is kept only for
// code/technical identifiers.
const sourceSans = Source_Sans_3({
  subsets: ["latin", "latin-ext"],
  variable: "--font-source-sans",
  display: "swap",
  weight: ["400", "600", "700"],
})

const geistMono = Geist_Mono({
  subsets: ["latin"],
  variable: "--font-mono-geist",
  display: "swap",
  weight: ["400", "500", "600", "700"],
})

export const metadata: Metadata = {
  title: "Sesigo Data Portal",
  description:
    "Sesigo Data Portal — enterprise data management for health indicators, projects, and analytics. Powered by BONASO.",
  icons: {
    icon: "/favicon.ico",
    apple: "/apple-icon.png",
  },
}

const isVercelDeployment = process.env.VERCEL === "1"
const enableSwInDev = process.env.NEXT_PUBLIC_ENABLE_SW === "true"
const disableSwInDev = process.env.NODE_ENV !== "production" && !enableSwInDev

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode
}>) {
  return (
    <html lang="en" className={`${sourceSans.variable} ${geistMono.variable}`} suppressHydrationWarning>
      <body className="font-sans antialiased">
        {disableSwInDev ? (
          <Script id="disable-dev-sw" strategy="beforeInteractive">
            {`
              try {
                if ('serviceWorker' in navigator) {
                  navigator.serviceWorker.getRegistrations().then(function (registrations) {
                    registrations.forEach(function (registration) { registration.unregister(); });
                  });
                }
                if ('caches' in window) {
                  caches.keys().then(function (keys) {
                    keys.forEach(function (key) {
                      if (key.indexOf('bonaso-') === 0 || key.indexOf('sesigo-') === 0) { caches.delete(key); }
                    });
                  });
                }
              } catch (e) {}
            `}
          </Script>
        ) : null}
        <ThemeProvider
          attribute="class"
          defaultTheme="system"
          enableSystem
          disableTransitionOnChange
        >
          <ServiceWorkerRegister />
          <NetworkStatus />
          <SyncStatus />
          {children}
          <Toaster />
          {isVercelDeployment ? <Analytics debug={false} /> : null}
        </ThemeProvider>
      </body>
    </html>
  )
}
