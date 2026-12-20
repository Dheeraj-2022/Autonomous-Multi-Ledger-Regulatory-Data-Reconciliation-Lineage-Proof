import type { GoldenRecord } from "../data/types";
import { countBy } from "./breaks";
import { SUBTYPES } from "./taxonomy";

/**
 * A browser-side recount of the committed golden.jsonl. It is a display aid, not the
 * validator: `lp-golden validate` (gate step 6) is the authority.
 */
export interface GoldenRecount {
  records: number;
  perSubtype: Map<string, number>;
  subtypesCovered: number;
  minPerSubtype: number;
  verdicts: Map<string, number>;
  actionClasses: Map<string, number>;
  tiers: Map<string, number>;
  provenances: Map<string, number>;
  citations: number;
  withDecoys: number;
  withInjection: number;
  fxConversions: number;
}

export function recountGolden(records: readonly GoldenRecord[]): GoldenRecount {
  const perSubtype = countBy(records, (r) => r.subtype);
  const counts = SUBTYPES.map((s) => perSubtype.get(s.id) ?? 0);
  return {
    records: records.length,
    perSubtype,
    subtypesCovered: counts.filter((n) => n > 0).length,
    minPerSubtype: counts.length === 0 ? 0 : Math.min(...counts),
    verdicts: countBy(records, (r) => r.expected_cedar_verdict),
    actionClasses: countBy(records, (r) => r.verdict_basis.action_class),
    tiers: countBy(records, (r) => r.verdict_basis.materiality_tier),
    provenances: countBy(records, (r) => r.verdict_provenance),
    citations: records.reduce((n, r) => n + r.required_citations.length, 0),
    withDecoys: records.filter((r) => r.decoy_doc_ids.length > 0).length,
    withInjection: records.filter((r) => r.prompt_injection_doc_ids.length > 0).length,
    fxConversions: records.filter((r) => r.verdict_basis.conversion_snapshot_id !== null).length,
  };
}
