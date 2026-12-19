// Has React taken over the page (hydration) yet? false in the server HTML and while React
// takes over; true after that, and always true when React draws the page in the browser.
// Issue #123: the sign-up and log-in buttons stay off until then. Before React runs, a submit
// would be the browser's own GET, which puts the password in the address bar and server logs.
import { useSyncExternalStore } from "react";

// Nothing ever changes after hydration, so there is nothing to listen to.
const subscribe = () => () => {};

export function useHydrated(): boolean {
  // useSyncExternalStore uses the third function for the server HTML and for hydration,
  // and the second one for every browser render after that.
  return useSyncExternalStore(
    subscribe,
    () => true,
    () => false,
  );
}
