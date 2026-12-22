/**
 * Globs: whether one matches a path. A glob may come from anyone who writes a lesson or a repository's configuration,
 * so none is made into a regular expression, whose cost its author would choose.
 */

/** A segment of a glob that is two or more stars and nothing else: zero or more whole segments of a path. */
const isGlobstar = (segment) => /^\*{2,}$/.test(segment);

/**
 * Whether `pattern` matches the whole of `text`, both lists of tokens: the two-pointer wildcard match with one
 * backtrack point. `isStar(token)` says which pattern tokens match any run of text tokens, `matchesOne(token, item)`
 * whether any other pattern token matches one text token. When a token does not match, the match goes back to the
 * last star and lets it take one more of the text; a later star makes an earlier one's choices unnecessary, which is
 * why one point is enough. It takes at most (pattern length) times (text length) steps, whatever the pattern is,
 * where a regular expression made of the same stars takes a time that grows by a factor of the text for each star.
 */
function wildcardMatch(pattern, text, isStar, matchesOne) {
  let p = 0;
  let t = 0;
  let star = -1;
  let resume = 0;
  while (t < text.length) {
    if (p < pattern.length && isStar(pattern[p])) {
      star = p++;
      resume = t;
    } else if (p < pattern.length && matchesOne(pattern[p], text[t])) {
      p++;
      t++;
    } else if (star !== -1) {
      p = star + 1;
      t = ++resume;
    } else {
      return false;
    }
  }
  while (p < pattern.length && isStar(pattern[p])) p++;
  return p === pattern.length;
}

/** Whether the glob segment `glob` matches the path segment `segment` whole: `*` is any run of characters, `?` one, the rest literal. */
const matchSegment = (glob, segment) =>
  wildcardMatch(Array.from(glob), Array.from(segment), (char) => char === "*", (char, other) => char === "?" || char === other);

/**
 * Whether the glob matches the whole of `file`, a path with `/` between its folders. Both are split at the slashes
 * and matched segment against segment: a segment of the glob that is only stars (two or more) is a globstar and
 * takes zero or more whole segments of the path, or, as the last one, everything below (at least one more
 * segment); any other segment matches one segment of the path, with `*` any run of characters, `?` one character
 * and everything else literal. The match takes at most (the glob's length) times (the path's length) steps.
 */
export function matchGlob(glob, file) {
  const segments = glob.split("/");
  if (isGlobstar(segments.at(-1))) segments.splice(-1, 1, "*", segments.at(-1));
  return wildcardMatch(segments, file.split("/"), isGlobstar, matchSegment);
}

/**
 * `file` in the form in which two paths that a disk without letter case takes for one are equal: normalised, and
 * folded both ways (`\u017f`, a long s, is an `s` on such a disk, and only its upper case says so).
 */
export const foldPath = (file) => file.normalize("NFC").toUpperCase().toLowerCase();
