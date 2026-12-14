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
