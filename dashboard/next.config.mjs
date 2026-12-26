/** Local API destination is server configuration, never supplied by browser input. */
const apiPort = Number(process.env.TESTFORGE_API_PORT ?? 8000);
if (!Number.isInteger(apiPort) || apiPort < 1 || apiPort > 65535) throw new Error('Invalid API port');
const distDir = process.env.TESTFORGE_UI_DIST_DIR ?? '.next';
if (!/^[.a-zA-Z0-9_-]+$/.test(distDir) || ['.', '..'].includes(distDir)) throw new Error('Invalid build directory');
const config = {
  distDir,
  experimental: { cpus: 1 },
  async rewrites() {
    return [{source: '/api/:path*', destination: `http://127.0.0.1:${apiPort}/:path*`}];
  },
};
export default config;
