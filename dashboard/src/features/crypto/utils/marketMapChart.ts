import type { ChartLine, ChartMarker } from "@/types/chart";
import type { CryptoMarketMapResponse, CryptoZoneView } from "@/types/crypto";

const SUPPORT_COLOR = "#12b886";
const RESISTANCE_COLOR = "#fa5252";
const SWING_HIGH_COLOR = "#fab005";
const SWING_LOW_COLOR = "#4dabf7";

const MAX_EXTRA_ZONES = 4;

function zoneKey(zone: CryptoZoneView): string {
  return `${zone.kind}:${zone.low}:${zone.high}`;
}

function zoneMidPrice(zone: CryptoZoneView, digits: number): string {
  const low = Number(zone.low);
  const high = Number(zone.high);
  if (Number.isFinite(low) && Number.isFinite(high)) {
    return ((low + high) / 2).toFixed(digits);
  }
  return zone.low;
}

/** Convert MarketMap S/R zones (nearest support/resistance + up to 4 strongest) to chart price lines. */
export function buildMarketMapLines(
  map: CryptoMarketMapResponse,
  digits: number,
): ChartLine[] {
  const lines: ChartLine[] = [];
  const seen = new Set<string>();

  const pushZone = (zone: CryptoZoneView, title: string) => {
    const key = zoneKey(zone);
    if (seen.has(key)) return;
    seen.add(key);
    lines.push({
      price: zoneMidPrice(zone, digits),
      title,
      color: zone.kind === "support" ? SUPPORT_COLOR : RESISTANCE_COLOR,
    });
  };

  if (map.nearest_support) {
    pushZone(map.nearest_support, "Nearest S");
  }
  if (map.nearest_resistance) {
    pushZone(map.nearest_resistance, "Nearest R");
  }

  const extras = [...map.zones]
    .filter((z) => !seen.has(zoneKey(z)))
    .sort((a, b) => b.strength - a.strength)
    .slice(0, MAX_EXTRA_ZONES);

  for (const zone of extras) {
    const prefix = zone.kind === "support" ? "S" : "R";
    pushZone(zone, `${prefix} (${zone.touches}×)`);
  }

  return lines;
}

/** Convert MarketMap structure breaks (BOS/CHoCH) and swings to chart markers. */
export function buildMarketMapMarkers(
  map: CryptoMarketMapResponse,
): ChartMarker[] {
  const markers: ChartMarker[] = [];

  for (const brk of map.breaks) {
    const isUp = brk.direction === "up";
    markers.push({
      time: brk.time,
      position: isUp ? "aboveBar" : "belowBar",
      shape: isUp ? "arrowUp" : "arrowDown",
      color: isUp ? SUPPORT_COLOR : RESISTANCE_COLOR,
      text: brk.kind.toUpperCase(),
    });
  }

  for (const swing of map.swings) {
    const isHigh = swing.kind === "high";
    markers.push({
      time: swing.time,
      position: isHigh ? "aboveBar" : "belowBar",
      shape: "circle",
      color: isHigh ? SWING_HIGH_COLOR : SWING_LOW_COLOR,
      text: swing.label ?? (isHigh ? "SH" : "SL"),
    });
  }

  return markers;
}
