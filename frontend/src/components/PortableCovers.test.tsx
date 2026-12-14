import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { request } from "../api";
import { BookCovers } from "./PortableCovers";

vi.mock("../api", () => ({ request: vi.fn() }));
afterEach(cleanup);

it("displays original dimensions and links to the full preview before selection", async () => {
  vi.mocked(request)
    .mockResolvedValueOnce({ status: "separate", isbn: "" })
    .mockResolvedValueOnce({
      errors: [],
      rows: [{
        title: "Example Vol. 1", provider: "Google Books", digest: "fixture",
        width: 1600, height: 2400, size: 450000, format: "JPEG",
        quality: "preferred", defects: [], volume: "1", verified: false,
      }],
    })
    .mockResolvedValueOnce({ status: "embedded" });
  render(<BookCovers id="example" volume="1" />);
  await screen.findByText("separate");
  fireEvent.click(screen.getByText("Search and choose cover"));
  await screen.findByText(/1600 × 2400/);
  expect(screen.getByRole("link").getAttribute("href")).toContain("/api/covers/preview/fixture");
  expect(screen.getByText(/Manual review/)).toBeTruthy();
  fireEvent.click(screen.getByText("Select"));
  await screen.findByText("embedded");
});

it("shows independent evidence and never offers a metadata-only result as an image", async () => {
  vi.mocked(request)
    .mockResolvedValueOnce({
      status: "embedded", isbn: "",
      discovery: { isbn: "9780306406157", publisher: "Example Press", sources: ["Google Books", "Open Library"] },
      embedded: { digest: "fixture", provider: "Google Books", verified: true, width: 800, height: 1200 },
    })
    .mockResolvedValueOnce({
      errors: [],
      rows: [{ title: "Example Vol. 1", provider: "Open Library", digest: "", isbn: "9780306406157", volume: "1" }],
    });
  render(<BookCovers id="example" volume="1" />);
  await screen.findByText(/Discovered ISBN 9780306406157.*Google Books.*Open Library/);
  expect(screen.getByText(/Embedded in CBZ.*800 × 1200/)).toBeTruthy();
  fireEvent.click(screen.getByText("Search and choose cover"));
  await screen.findByText(/Metadata only/);
  expect(screen.queryByText("Select")).toBeNull();
  fireEvent.click(screen.getByText("Copy ISBN to reference"));
  expect(screen.getByDisplayValue("9780306406157")).toBeTruthy();
});
