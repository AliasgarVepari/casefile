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

function healthWith(priceSource: "live" | "simulated" | null) {
  return Promise.resolve(
    Response.json({
      status: "ok",
      version: "9.9.9",
      world: { accounts: 200, events_stored: 10, ticks_stored: 5, price_source: priceSource, symbols: ["R_50"] },
    }),
  );
}

test("labels simulated prices as simulated", async () => {
  stubHealth(healthWith("simulated"));

  render(<App />);

  expect((await screen.findByTestId("price-source")).textContent).toBe("Simulated prices");
});

test("labels live prices as live", async () => {
  stubHealth(healthWith("live"));

  render(<App />);

  expect((await screen.findByTestId("price-source")).textContent).toBe("Live prices");
});

test("does not claim any price source before the first price arrives", async () => {
  stubHealth(healthWith(null));

  render(<App />);

  expect((await screen.findByTestId("price-source")).textContent).toBe("Waiting for prices");
});

test("shows no price label when the backend has no running world", async () => {
  stubHealth(Promise.resolve(Response.json({ status: "ok", version: "9.9.9", world: null })));

  render(<App />);

  await screen.findByText(/Backend up/);
  expect(screen.queryByTestId("price-source")).toBeNull();
});

test("says so when the backend cannot be reached", async () => {
  stubHealth(Promise.reject(new Error("connection refused")));

  render(<App />);

  expect(await screen.findByText("Backend unreachable")).toBeTruthy();
});
