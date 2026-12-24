// Relays App Router navigation starts to the page as a window event, so pending
// case actions (components/case/pending-provider.tsx) are sent before the page changes.
export function onRouterTransitionStart() {
  window.dispatchEvent(new Event("app:navigation-start"));
}
