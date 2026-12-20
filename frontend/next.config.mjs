/** @type {import('next').NextConfig} */
const nextConfig = {
  output: "standalone",
  // 47番: Packet Capture を Radio Stuck Check（/radio-check）に改名。既存のブックマークを転送する
  async redirects() {
    return [{ source: "/pcap", destination: "/radio-check", permanent: false }];
  },
};

export default nextConfig;
