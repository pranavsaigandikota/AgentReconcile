import type { Metadata } from "next";
import "./styles.css";

export const metadata: Metadata = {
  title: "Korson | Agent State Guard",
  description: "Check the state behind an agent action, isolate what changed, and keep a record of the decision."
};

export default function Layout({children}: Readonly<{children: React.ReactNode}>) {
  return <html lang="en"><body>{children}</body></html>;
}
