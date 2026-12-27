/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  output: "standalone",
  // Both profiles use authenticated route handlers, never arbitrary rewrites.
  poweredByHeader: false,
  // This repo's agent rules are its own: next dev must not write an AGENTS.md or print upgrade reminders for agents.
  agentRules: false,
  experimental: { agentUpgrade: false },
};

module.exports = nextConfig;
