import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { request } from "../api";
import { BookCovers, SeriesCovers } from "./PortableCovers";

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


it("keeps approved volumes accessible in the series panel", async () => {
  const choose = vi.fn();
  vi.mocked(request).mockResolvedValue({
    volumes: {
      "1": { verified: true, approved: true, width: 1066, height: 1600 },
      "2": { verified: false, retry: false },
    },
    options: { providers: [], minimum: [800, 1200], recommended: [1200, 1800], preferred: [1600, 2400] },
    edition: { english_title: "", publisher: "", kind: "standard" },
    history: [], running: false,
  });
  render(<SeriesCovers id="example" choose={choose} refresh={() => {}} />);
  // Opening details is simulated explicitly because jsdom does not lay out details.
  const details = screen.getByText("Official volume covers · English").closest("details")!;
  details.open = true;
  fireEvent(details, new Event("toggle"));
  await screen.findByText("Approved and verified covers (1)");
  fireEvent.click(screen.getByText(/Vol\. 1 · Manually approved/));
  expect(choose).toHaveBeenCalledWith("1");
  expect(screen.getByText(/Vol\. 2 · Not checked/)).toBeTruthy();
});

it("allows revoking an approval without selecting a new image", async () => {
  vi.mocked(request)
    .mockResolvedValueOnce({
      status: "Existing cover manually approved", isbn: "",
      first: { digest: "current", defects: [], width: 1066, height: 1600 },
      embedded: { digest: "current", approved: true },
    })
    .mockResolvedValueOnce({ status: "Manual review required" })
    .mockResolvedValueOnce({ status: "Manual review required", isbn: "" });
  render(<BookCovers id="example" volume="1" />);
  fireEvent.click(await screen.findByText("Revoke manual approval"));
  await screen.findByText("Manual review required");
  expect(vi.mocked(request)).toHaveBeenCalledWith(
    "/api/manga/example/covers",
    expect.objectContaining({ body: expect.stringContaining('"action":"unapprove"') }),
  );
});


it("hides excluded catalogue records by default and never offers them for selection", async () => {
  vi.mocked(request)
    .mockResolvedValueOnce({ status: "separate", isbn: "" })
    .mockResolvedValueOnce({
      errors: [],
      rows: [
        { title: "Naruto Vol. 2", relevant: true, provider: "Open Library", digest: "fixture", width: 333, height: 500, size: 50000, quality: "below minimum", defects: [], volume: "2" },
        { title: "Boruto Vol. 2", relevant: false, provider: "Open Library", digest: "", volume: "2", isbn: "9781421595849", image_error: "Excluded" },
      ],
    });
  render(<BookCovers id="example" volume="2" />);
  await screen.findByText("separate");
  fireEvent.click(screen.getByText("Search and choose cover"));
  await screen.findByText("Naruto Vol. 2");
  expect(screen.queryByText("Boruto Vol. 2")).toBeNull();
  fireEvent.click(screen.getByText("Show excluded catalogue records (1)"));
  expect(screen.getByText("Boruto Vol. 2")).toBeTruthy();
  expect(screen.getAllByText("Select")).toHaveLength(1);
  fireEvent.click(screen.getByText("Hide covers below minimum resolution"));
  expect(screen.queryByText("Naruto Vol. 2")).toBeNull();
});


it("prioritizes image results and expands metadata-only notices", async () => {
  vi.mocked(request)
    .mockResolvedValueOnce({ status: "separate", isbn: "" })
    .mockResolvedValueOnce({
      errors: [],
      rows: [
        { title: "Metadata record", provider: "Google Books", digest: "", verified: true, relevant: true, volume: "1" },
        { title: "Image record", provider: "Open Library", digest: "fixture", relevant: true, width: 333, height: 500, size: 50000, quality: "below minimum", defects: [], volume: "1" },
      ],
    });
  render(<BookCovers id="example" volume="1" />);
  await screen.findByText("separate");
  fireEvent.click(screen.getByText("Search and choose cover"));
  const metadata = await screen.findByText("Metadata record");
  const image = screen.getByText("Image record");
  expect(metadata.closest(".cover-result-text-only")).not.toBeNull();
  expect(image.compareDocumentPosition(metadata) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  fireEvent.click(screen.getByText("Show results with cover images only"));
  expect(screen.queryByText("Metadata record")).toBeNull();
  expect(screen.getByText("Image record")).toBeTruthy();
});


it("shows an advisory date discrepancy without removing verified status", async () => {
  vi.mocked(request)
    .mockResolvedValueOnce({ status: "separate", isbn: "" })
    .mockResolvedValueOnce({
      errors: [],
      rows: [{ title: "Naruto Vol. 1", provider: "Google Books", digest: "",
        verified: true, relevant: true, volume: "1",
        verification_warning: "Minor publication date discrepancy" }],
    });
  render(<BookCovers id="example" volume="1" />);
  await screen.findByText("separate");
  fireEvent.click(screen.getByText("Search and choose cover"));
  expect(await screen.findByText("Minor publication date discrepancy")).toBeTruthy();
  expect(screen.queryByText("Select")).toBeNull();
});


it("explains an advisory existing-cover match without displaying verified evidence", async () => {
  vi.mocked(request).mockResolvedValueOnce({
    status: "Existing cover likely correct", isbn: "",
    check: { comparison: {
      status: "Existing cover likely correct",
      replacement_available: false,
      reasons: ["CBZ ISBN missing"],
      comparisons: [{provider: "Open Library", aspect_difference_pct: 0.3,
        hash_distance: 5, rgb_rms: 6, reference_width: 343, reference_height: 500}],
    }},
  });
  render(<BookCovers id="example" volume="1" />);
  expect(await screen.findByText("CBZ ISBN missing")).toBeTruthy();
  expect(screen.getByText(/No replacement-quality cover found/)).toBeTruthy();
  expect(screen.getByText(/hash distance 5\/192/)).toBeTruthy();
  expect(screen.getByText(/Advisory only/)).toBeTruthy();
  expect(screen.queryByText(/Embedded in CBZ/)).toBeNull();
});


it("searches for upgrades without revoking a manual approval", async () => {
  vi.mocked(request)
    .mockResolvedValueOnce({
      status: "Existing cover manually approved", isbn: "",
      first: { digest: "current", defects: [], width: 1066, height: 1600 },
      embedded: { digest: "current", approved: true },
    })
    .mockResolvedValueOnce({ errors: [], rows: [] });
  render(<BookCovers id="example" volume="1" />);
  fireEvent.click(await screen.findByText("Search for a higher-resolution cover"));
  await screen.findByText("No covers");
  expect(screen.getByText(/Embedded in CBZ.*Manually approved/)).toBeTruthy();
  expect(screen.getByText("Revoke manual approval")).toBeTruthy();
  const calls = vi.mocked(request).mock.calls;
  expect(JSON.parse(String(calls[calls.length - 1][1]?.body)).action).toBe("search");
});


it("offers a VIZ browser download without fetching it or revoking approval", async () => {
  vi.mocked(request).mockResolvedValueOnce({
    status: "approved", isbn: "",
    distributor: {isbn: "9781569319000", publisher: "VIZ Media", provider: "Simon & Schuster",
      url: "https://d28hgpri8am2if.cloudfront.net/book_images/cvr9781569319000_9781569319000_hr.jpg"},
    embedded: { digest: "current", approved: true },
  });
  render(<BookCovers id="example" volume="1" />);
  const link = await screen.findByRole("link", {name: "Try Simon & Schuster high-resolution JPEG"});
  expect(link.getAttribute("target")).toBe("_blank");
  expect(screen.queryByText("Download high-resolution cover to server")).toBeNull();
  expect(screen.getByText("Download JPEG to server")).toBeTruthy();
  expect(screen.getByText("Revoke manual approval")).toBeTruthy();
});

it("fetches a PRH preview only upon explicit user action", async () => {
  vi.mocked(request)
    .mockResolvedValueOnce({
      status: "separate", isbn: "",
      distributor: {isbn: "9781593070205", publisher: "Dark Horse Comics", provider: "PRH public image",
        url: "https://prhcomics.com/book/?isbn=9781593070205"},
    })
    .mockResolvedValueOnce({rows: [], errors: [], diagnostics: []});
  render(<BookCovers id="example" volume="1" />);
  fireEvent.click(await screen.findByText("Download high-resolution cover to server"));
  await screen.findByText("No covers");
  expect(vi.mocked(request)).toHaveBeenCalledWith(
    "/api/manga/example/covers",
    expect.objectContaining({body: expect.stringContaining('"action":"public_image"')}),
  );
});


it("shows a distributor link immediately after ISBN discovery", async () => {
  vi.mocked(request)
    .mockResolvedValueOnce({status: "separate", isbn: ""})
    .mockResolvedValueOnce({rows: [], errors: [], distributor: {
      isbn: "9781569319000", publisher: "VIZ Media", provider: "Simon & Schuster",
      url: "https://d28hgpri8am2if.cloudfront.net/book_images/cvr9781569319000_9781569319000_hr.jpg",
    }});
  render(<BookCovers id="example" volume="1" />);
  await screen.findByText("separate");
  fireEvent.click(screen.getByText("Search and choose cover"));
  expect(await screen.findByRole("link", {name: "Try Simon & Schuster high-resolution JPEG"})).toBeTruthy();
});
