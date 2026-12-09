import type { NextConfig } from "next";

const config: NextConfig = {
  output: "standalone", poweredByHeader: false, agentRules: false, devIndicators: false,
  experimental: {proxyClientMaxBodySize: "22mb"},
};
export default config;
