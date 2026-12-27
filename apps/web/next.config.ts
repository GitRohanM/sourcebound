import type { NextConfig } from "next";

const config: NextConfig = {
  output: "export",
  ...(process.env.SOURCEBOUND_RECORD_BUILD === "1" ? { distDir: "dist" } : {}),
  trailingSlash: true,
  devIndicators: false,
};
export default config;
