// The "Open map" link (Story 9.1, FR-32): Google Maps' public search link. A phone with the Maps
// app opens the app; any other device opens the site. No API key.
// encodeURIComponent: an "&" or "#" in an address would otherwise cut it short.
export function mapLink(address: string): string {
  return `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(address)}`;
}
