/**
 * What the screen says when a request fails: always the module's own translated
 * text. What the server answered goes to the console, for whoever looks into it.
 */
export function shownFailure(err: unknown, translated: string, what: string): string {
  console.warn(`[cue] ${what}`, err);
  return translated;
}
