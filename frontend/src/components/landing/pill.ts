// The one main-action style on the landing page: an espresso pill with an ember icon tile.
// Gestalt similarity + Don Norman signifier: every main action looks the same, so a visitor
// learns once what "tappable" looks like. StartFree and DemoLinks both use these classes.
// landing-pill (landing.css): the colour change and the small press shrink (Don Norman: feedback).
export const PILL =
  "group inline-flex w-fit min-h-tap items-center gap-3 rounded-md py-1 pr-5 pl-1 text-sm font-semibold tracking-wide uppercase landing-pill";
export const PILL_SOLID = "bg-primary text-primary-foreground hover:bg-primary/90";
export const PILL_INVERTED = "bg-section-foreground text-section";
export const PILL_TILE = "grid size-9 place-items-center rounded-sm bg-ember text-ember-foreground";
