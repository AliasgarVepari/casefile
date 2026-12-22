import { App } from "./App";
import { Console } from "./console/Console";

// Two pages, one bundle: the console at /console, the live view everywhere else.
export function isConsole(pathname: string): boolean {
  return pathname === "/console" || pathname.startsWith("/console/");
}

export function Root({ pathname = window.location.pathname }: { pathname?: string }) {
  return isConsole(pathname) ? <Console /> : <App />;
}
