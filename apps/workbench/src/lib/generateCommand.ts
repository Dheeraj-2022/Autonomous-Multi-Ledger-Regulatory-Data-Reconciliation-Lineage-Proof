/**
 * Builds an `lp-chaos generate` command line from a form. It mirrors the argparse
 * definition in libs/testing/src/ledgerproof/testing/chaos_generator/cli.py; the CLI stays
 * authoritative. The workbench never executes anything: L00 has no API.
 */

export interface GenerateForm {
  seed: string;
  rows: string;
  evidence: "all" | "none";
  injectionRate: string;
  minPerSubtype: string;
  workers: string;
  config: string;
  out: string;
  force: boolean;
}

export type GenerateField = Exclude<keyof GenerateForm, "evidence" | "force">;

export interface GenerateCommand {
  argv: string[];
  display: string;
  outDir: string;
  errors: Partial<Record<GenerateField, string>>;
}

export const DEFAULT_ROWS = "100000";
export const DEFAULT_CONFIG = "config/generator/default.v1.yaml";

export function defaultGenerateForm(): GenerateForm {
  return {
    seed: "42",
    rows: DEFAULT_ROWS,
    evidence: "all",
    injectionRate: "",
    minPerSubtype: "",
    workers: "",
    config: DEFAULT_CONFIG,
    out: "",
    force: false,
  };
}

/** Mirrors `_count(minimum)`: a base-10 integer at least `minimum`. */
export function validateCount(text: string, minimum: number): string | null {
  const trimmed = text.trim();
  if (!/^[+-]?\d+$/.test(trimmed)) return "Enter a whole number.";
  if (BigInt(trimmed) < BigInt(minimum)) return `Must be at least ${String(minimum)}.`;
  return null;
}

const RATE = /^\+?(\d+\.?\d*|\.\d+)(?:[eE]([+-]?\d+))?$/;

/** Mirrors `_rate`: a finite, unsigned decimal fraction within 0..1 (exact, no floats). */
export function validateRate(text: string): string | null {
  const trimmed = text.trim();
  const found = RATE.exec(trimmed);
  if (found === null) return "Enter a decimal fraction such as 0.005.";
  const [, mantissa = "0", exp = "0"] = found;
  const [whole = "", frac = ""] = mantissa.split(".");
  const digits = BigInt((whole + frac) || "0");
  // value = digits * 10^(exponent - frac.length); compare with 1 exactly.
  const shift = Number(exp) - frac.length;
  const exceedsOne = shift >= 0 ? digits * 10n ** BigInt(shift) > 1n : digits > 10n ** BigInt(-shift);
  return exceedsOne ? "Must be within 0..1." : null;
}

function shellQuote(arg: string): string {
  return /^[\w./:=+-]+$/.test(arg) ? arg : `'${arg.replace(/'/g, `'\\''`)}'`;
}

export function buildGenerateCommand(form: GenerateForm): GenerateCommand {
  const errors: Partial<Record<GenerateField, string>> = {};
  const check = (field: GenerateField, message: string | null): void => {
    if (message !== null) errors[field] = message;
  };
  check("seed", validateCount(form.seed, 0));
  check("rows", validateCount(form.rows, 1));
  if (form.injectionRate.trim() !== "") check("injectionRate", validateRate(form.injectionRate));
  if (form.minPerSubtype.trim() !== "") check("minPerSubtype", validateCount(form.minPerSubtype, 1));
  if (form.workers.trim() !== "") check("workers", validateCount(form.workers, 1));
  if (form.config.trim() === "") check("config", "Enter a config path.");

  const seed = form.seed.trim();
  const rows = form.rows.trim();
  const outDir = form.out.trim() === "" ? `out/chaos/seed-${seed}-rows-${rows}` : form.out.trim();
  if (Object.keys(errors).length > 0) return { argv: [], display: "", outDir, errors };

  // --seed and --rows are always explicit, as in the gate's own generate step.
  const argv = ["uv", "run", "lp-chaos", "generate", "--seed", seed, "--rows", rows];
  if (form.evidence === "none") argv.push("--evidence", "none");
  if (form.injectionRate.trim() !== "") argv.push("--injection-rate", form.injectionRate.trim());
  if (form.minPerSubtype.trim() !== "") argv.push("--min-per-subtype", form.minPerSubtype.trim());
  if (form.workers.trim() !== "") argv.push("--workers", form.workers.trim());
  if (form.config.trim() !== DEFAULT_CONFIG) argv.push("--config", form.config.trim());
  if (form.out.trim() !== "") argv.push("--out", form.out.trim());
  if (form.force) argv.push("--force");
  return { argv, display: argv.map(shellQuote).join(" "), outDir, errors };
}
