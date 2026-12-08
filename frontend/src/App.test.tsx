import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { App } from "./App";

afterEach(cleanup);

function stubHealth(response: Promise<Response>) {
  vi.stubGlobal("fetch", vi.fn(() => response));
}

test("footer carries the required disclaimer, word for word", () => {
  stubHealth(new Promise(() => {}));

  render(<App />);

  expect(screen.getByRole("contentinfo").textContent).toBe(
    "Independent demo. All accounts and transactions are synthetic. Not affiliated with Deriv. Market prices from Deriv's public API.",
  );
});

test("shows the backend version once the health check answers", async () => {
  stubHealth(Promise.resolve(Response.json({ status: "ok", version: "9.9.9" })));

  render(<App />);

  expect((await screen.findByText(/Backend up/)).textContent).toContain("v9.9.9");
});

test("says so when the backend cannot be reached", async () => {
  stubHealth(Promise.reject(new Error("connection refused")));

  render(<App />);

  expect(await screen.findByText("Backend unreachable")).toBeTruthy();
});
