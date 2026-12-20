/**
 * Exact decimal handling for money strings (engineering law: no binary floats in money
 * paths). Amounts arrive as plain decimal strings ("-425565.22") and are compared and
 * displayed via BigInt units, never `Number`/`parseFloat`.
 */

const DECIMAL = /^(-)?(\d+)(?:\.(\d+))?$/;

export interface ParsedDecimal {
  /** Signed integer count of 10^-scale units. */
  readonly units: bigint;
  readonly scale: number;
}

export function isDecimalString(text: string): boolean {
  return DECIMAL.test(text);
}

export function parseDecimal(text: string): ParsedDecimal {
  const found = DECIMAL.exec(text);
  if (found === null) {
    throw new RangeError(`not a plain decimal string: ${JSON.stringify(text)}`);
  }
  const [, sign, whole = "0", frac = ""] = found;
  const magnitude = BigInt(whole + frac);
  return { units: sign === "-" ? -magnitude : magnitude, scale: frac.length };
}

function rescale(d: ParsedDecimal, scale: number): bigint {
  return d.units * 10n ** BigInt(scale - d.scale);
}

/** -1, 0 or 1, exactly. */
export function compareDecimal(a: string, b: string): -1 | 0 | 1 {
  const x = parseDecimal(a);
  const y = parseDecimal(b);
  const scale = Math.max(x.scale, y.scale);
  const ux = rescale(x, scale);
  const uy = rescale(y, scale);
  if (ux === uy) return 0;
  return ux < uy ? -1 : 1;
}

export function absDecimal(text: string): string {
  parseDecimal(text);
  return text.startsWith("-") ? text.slice(1) : text;
}

export function isZeroDecimal(text: string): boolean {
  return parseDecimal(text).units === 0n;
}

/** Group the integer part with commas; every fractional digit is kept verbatim. */
export function formatDecimal(text: string, options: { signed?: boolean } = {}): string {
  const d = parseDecimal(text);
  const negative = d.units < 0n;
  const body = absDecimal(text);
  const [whole = "0", frac] = body.split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const unsigned = frac === undefined ? grouped : `${grouped}.${frac}`;
  if (negative) return `\u2212${unsigned}`;
  if (options.signed === true && d.units > 0n) return `+${unsigned}`;
  return unsigned;
}
