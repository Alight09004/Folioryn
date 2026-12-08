import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Folioryn | Your private book workspace",
  description: "Read, translate and question the books you bring to your private library.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="en"><body>{children}</body></html>;
}
