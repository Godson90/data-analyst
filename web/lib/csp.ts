/**
 * Sonner (toasts) inserts one constant <style> element at load and offers no nonce hook, so that exact
 * text is allowed by hash. csp.test.ts recomputes the hash from node_modules, so a sonner upgrade that
 * changes the stylesheet fails there instead of silently unstyling toasts.
 */
export const SONNER_STYLE_HASH = "sha256-StEaX+se6YS7pqjzrzMIA0KaX9zF/8zAhvQXZAe5epY=";
/** The hash of the empty string: sonner appends its <style> element empty and fills it afterwards. An empty stylesheet does nothing. */
export const EMPTY_STYLE_HASH = "sha256-47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU=";

/**
 * The page Content Security Policy. Scripts and styles run only with this request's nonce
 * ('strict-dynamic' lets those scripts load their own chunks). Dev adds 'unsafe-eval' (React's
 * debugging) and 'unsafe-inline' styles (Next's dev overlay), and drops upgrade-insecure-requests (dev is served over plain http).
 */
export function buildCsp(nonce: string, { dev }: { dev: boolean }): string {
  const directives = [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${dev ? " 'unsafe-eval'" : ""}`,
    // Dev: Next's own dev overlay injects many un-nonced <style> elements, so dev takes 'unsafe-inline'
    // (which a nonce would cancel). Production never does.
    dev
      ? "style-src 'self' 'unsafe-inline'"
      : `style-src 'self' 'nonce-${nonce}' '${SONNER_STYLE_HASH}' '${EMPTY_STYLE_HASH}'`,
    // The components set style="" attributes (sidebar width, progress bars, chart sizes). 'unsafe-inline'
    // inside style-src would be ignored beside the nonce, so it is granted for attributes only: an
    // attribute cannot run script, and <style> elements still need the nonce or the hash above.
    "style-src-attr 'unsafe-inline'",
    "img-src 'self' blob: data:",
    "font-src 'self'",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self' https://login.microsoftonline.com",
    "frame-ancestors 'none'",
  ];
  if (!dev) directives.push("upgrade-insecure-requests");
  return directives.join("; ");
}
