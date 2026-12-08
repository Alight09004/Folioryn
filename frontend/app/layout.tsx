import type { Metadata } from "next";
import { Inter, Noto_Serif } from "next/font/google";
import "./globals.css";

const inter = Inter({
  subsets: ["latin", "vietnamese"],
  weight: ["400", "500", "600", "700"],
  variable: "--font-sans",
  display: "swap",
});

const notoSerif = Noto_Serif({
  subsets: ["latin", "vietnamese"],
  weight: ["400", "600"],
  style: ["normal", "italic"],
  variable: "--font-reading",
  display: "swap",
});

export const metadata: Metadata = {
  title: "Folioryn | Không gian đọc & tri thức cá nhân",
  description: "Đọc hiểu sách ngoại văn bằng Tiếng Việt, nhất quán từ chương đầu đến trang cuối.",
  icons: {
    icon: [
      { url: "/favicon_io/favicon.ico?v=2" },
      { url: "/favicon_io/favicon-16x16.png?v=2", sizes: "16x16", type: "image/png" },
      { url: "/favicon_io/favicon-32x32.png?v=2", sizes: "32x32", type: "image/png" },
    ],
    apple: [
      { url: "/favicon_io/apple-touch-icon.png?v=2", sizes: "180x180", type: "image/png" },
    ],
    shortcut: ["/favicon_io/favicon.ico?v=2"],
  },
  manifest: "/favicon_io/site.webmanifest",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="vi" className={`${inter.variable} ${notoSerif.variable}`}>
      <body>{children}</body>
    </html>
  );
}
