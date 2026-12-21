/**
 * FNV-1a, 32 bits, over the UTF-16 code units of a text. It is no defence against someone who means to forge a
 * result: it tells a result that was changed by accident (a model that "fixed" a field after the workflow produced
 * it) and a spec that was edited from the one that was queued. P3's workflows inline this same function, so it stays
 * this small, with the constants of the standard.
 */

const OFFSET_BASIS = 0x811c9dc5;
const PRIME = 0x01000193;

/** The hash of `text` as eight lowercase hexadecimal digits. */
export function fnv1a32(text) {
  let hash = OFFSET_BASIS;
  for (let i = 0; i < text.length; i++) {
    hash = Math.imul(hash ^ text.charCodeAt(i), PRIME);
  }
  return (hash >>> 0).toString(16).padStart(8, "0");
}
