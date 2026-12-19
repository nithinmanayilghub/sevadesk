// Reads a form's text fields from the page itself, at submit time (issue #123).
// The sign-up and log-in forms are in the server HTML, so a person can type before React takes
// over the page (hydration). If React held each value in state, it would draw its own empty value
// back over that text. So those forms leave the values in the browser's boxes and read them here.
export function formValues<F extends string>(form: HTMLFormElement, fields: readonly F[]): Record<F, string> {
  // FormData: the browser's own list of every named field in the form and its current value.
  const data = new FormData(form);
  return Object.fromEntries(fields.map((name) => [name, String(data.get(name) ?? "")])) as Record<F, string>;
}
