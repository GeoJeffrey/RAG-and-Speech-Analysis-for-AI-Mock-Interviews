/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // Camera/mic access is requested only on the interview pages.
  async headers() {
    return [{ source: "/:path*", headers: [{ key: "X-Content-Type-Options", value: "nosniff" }] }];
  },
};

export default nextConfig;
