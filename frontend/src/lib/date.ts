const NAIVE_ISO_DATETIME_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?$/;

/**
 * Append 'Z' to naive ISO datetime strings returned by the UTC backend
 * so JavaScript Date() parses them as UTC and converts to the user's local timezone.
 */
export function normalizeUtcDates<T>(value: T): T {
  if (typeof value === 'string') {
    if (NAIVE_ISO_DATETIME_RE.test(value)) {
      return `${value}Z` as unknown as T;
    }
    return value;
  }
  if (Array.isArray(value)) {
    return value.map((item) => normalizeUtcDates(item)) as unknown as T;
  }
  if (
    value &&
    typeof value === 'object' &&
    Object.getPrototypeOf(value) === Object.prototype
  ) {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(value)) {
      out[k] = normalizeUtcDates(v);
    }
    return out as T;
  }
  return value;
}
