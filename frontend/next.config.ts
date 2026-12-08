import type { NextConfig } from "next";
import path from "node:path";

const backend = process.env.BACKEND_ORIGIN || "http://127.0.0.1:8000";

const config: NextConfig = {
  turbopack: { root: path.resolve(__dirname) },
  async rewrites() {
    return [{ source: "/backend/:path*", destination: `${backend}/:path*` }];
  },
};

export default config;
