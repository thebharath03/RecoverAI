export function formatPaise(paise) {
  if (paise === null || paise === undefined) return "-";
  return `₹${(paise / 100).toLocaleString("en-IN", { maximumFractionDigits: 0 })}`;
}

export function formatPct(fraction) {
  if (fraction === null || fraction === undefined) return "-";
  return `${(fraction * 100).toFixed(1)}%`;
}

export function formatTimestamp(iso) {
  if (!iso) return "-";
  return new Date(iso).toLocaleString();
}
