import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api";
import { Modal, Spinner, StatusPill } from "../components";
import type { ChapterMapBoundary, ChapterMapPreview, ChapterMapState } from "../types";
import { t, tn } from "../i18n";

const MAX_BOUNDARIES = 500;

// Keep decimal identifiers exact, including values beyond Number's precision.
function decimal(value: string): string | null {
  const trimmed = value.trim();
  if (!/^\d+(?:\.\d+)?$/.test(trimmed)) return null;
  const [whole, fraction = ""] = trimmed.split(".");
  const integer = whole.replace(/^0+(?=\d)/, "");
  const tail = fraction.replace(/0+$/, "");
  return tail ? `${integer}.${tail}` : integer;
}

function compareDecimal(left: string, right: string) {
  const [leftWhole, leftTail = ""] = left.split(".");
  const [rightWhole, rightTail = ""] = right.split(".");
  if (leftWhole.length !== rightWhole.length) return leftWhole.length - rightWhole.length;
  if (leftWhole !== rightWhole) return leftWhole < rightWhole ? -1 : 1;
  const length = Math.max(leftTail.length, rightTail.length);
  const a = leftTail.padEnd(length, "0");
  const b = rightTail.padEnd(length, "0");
  return a === b ? 0 : a < b ? -1 : 1;
}

function validatedRows(rows: ChapterMapBoundary[]): ChapterMapBoundary[] {
  if (!rows.length) throw new Error("Add at least one book boundary before previewing.");
  if (rows.length > MAX_BOUNDARIES) throw new Error(`Use at most ${MAX_BOUNDARIES} book boundaries.`);
  const result: ChapterMapBoundary[] = [];
  for (const [index, row] of rows.entries()) {
    const volume = decimal(row.volume);
    const chapter = decimal(row.first_chapter);
    if (volume === null || compareDecimal(volume, "1") < 0) throw new Error(`Row ${index + 1}: enter a book number of at least 1, using digits and an optional decimal point.`);
    if (chapter === null) throw new Error(`Row ${index + 1}: enter a first chapter of 0 or greater, using digits and an optional decimal point.`);
    const previous = result.at(-1);
    if (previous && compareDecimal(previous.volume, volume) >= 0) throw new Error(`Row ${index + 1}: book numbers must increase without duplicates.`);
    if (previous && compareDecimal(previous.first_chapter, chapter) >= 0) throw new Error(`Row ${index + 1}: first chapters must increase without duplicates.`);
    result.push({ volume, first_chapter: chapter });
  }
  return result;
}

type ExactBook = { volume: string; chapters: string[] };

function exactBooks(data: unknown): ExactBook[] {
  if (!Array.isArray(data) || !data.length || data.length > MAX_BOUNDARIES) throw new Error("Expected a non-empty books array");
  const seenVolumes = new Set<string>(), seenChapters = new Set<string>();
  return data.map(book => {
    if (!book || typeof book !== "object" || !Array.isArray(book.chapters) || !book.chapters.length) throw new Error("Each book needs a volume and chapters array");
    const volume = decimal(String(book.volume));
    if (!volume || compareDecimal(volume, "1") < 0 || seenVolumes.has(volume)) throw new Error("Invalid or duplicate book number");
    seenVolumes.add(volume);
    const chapters = book.chapters.map((value: unknown) => {
      const raw = String(value).trim();
      const normalized = /^prologue:[1-9]\d{0,3}$/i.test(raw) ? raw.toLowerCase() : decimal(raw.replace(/^-/, ""));
      if (normalized === null || raw.length > 32) throw new Error("Use numeric chapter labels or prologue:N.");
      const label = raw.startsWith("-") && normalized !== "0" ? "-" + normalized : normalized;
      if (seenChapters.has(label)) throw new Error("Duplicate chapter " + label);
      seenChapters.add(label);
      if (seenChapters.size > 10000) throw new Error("At most 10000 chapters");
      return label;
    });
    return {volume, chapters};
  }).sort((a, b) => compareDecimal(a.volume, b.volume));
}

type Preview = { kind: "save" | "remove"; result: ChapterMapPreview; boundaries: ChapterMapBoundary[]; lastChapter?: string; books?: ExactBook[] };

export default function ChapterMapEditor({ mangaId, title, onClose, onSaved }: {
  mangaId: string;
  title: string;
  onClose: () => void;
  onSaved: (result: ChapterMapPreview) => Promise<void> | void;
}) {
  const [saved, setSaved] = useState<ChapterMapState | null>(null);
  const [rows, setRows] = useState<ChapterMapBoundary[]>([]);
  const [lastChapter, setLastChapter] = useState("");
  const [exactDraft, setExactDraft] = useState<string | null>(null);
  const [wikiResult, setWikiResult] = useState<import("../types").WikipediaBookMap | null>(null);
  const [wikiArticle, setWikiArticle] = useState("");
  const [wikiLanguage, setWikiLanguage] = useState("en");
  const [wikiBusy, setWikiBusy] = useState(false);
  const [fromSuggestions, setFromSuggestions] = useState(false);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState<"load" | "preview" | "save" | null>("load");
  const [error, setError] = useState<string | null>(null);
  const version = useRef(0);
  const request = useRef<AbortController | null>(null);

  const invalidate = useCallback(() => {
    version.current += 1;
    request.current?.abort();
    request.current = null;
    return version.current;
  }, []);

  const load = useCallback(async () => {
    const current = invalidate();
    const controller = new AbortController();
    request.current = controller;
    setBusy("load");
    setError(null);
    setSaved(null);
    setPreview(null);
    try {
      const result = await api.chapterMap(mangaId, controller.signal);
      if (current !== version.current) return;
      setSaved(result);
      setWikiResult(null);
      setWikiBusy(false);
      setLastChapter("");
      setExactDraft(result.requires_exact_map && result.books ? JSON.stringify({books: result.books}, null, 2) : null);
      setRows(result.boundaries.length ? result.boundaries : result.suggestions);
      setFromSuggestions(!result.boundaries.length && result.suggestions.length > 0);
    } catch (caught) {
      if (current === version.current) setError(caught instanceof Error ? caught.message : String(caught));
    } finally { if (current === version.current) setBusy(null); }
  }, [mangaId, invalidate]);

  useEffect(() => {
    void load();
    return () => { invalidate(); };
  }, [load, invalidate]);

  const edit = (next: ChapterMapBoundary[]) => {
    invalidate();
    setRows(next);
    setWikiBusy(false);
    setPreview(null);
    setError(null);
    setBusy(null);
  };

  const findBookStructure = async () => {
    const current = invalidate();
    const controller = new AbortController();
    request.current = controller;
    setError(null);
    setWikiResult(null);
    setWikiBusy(true);
    try {
      const result = await api.findWikipediaBookMap(mangaId, wikiArticle.trim() || undefined, wikiLanguage, controller.signal);
      if (current === version.current) setWikiResult(result);
    } catch (caught) {
      if (current === version.current) setError(String(caught));
    } finally {
      if (current === version.current) setWikiBusy(false);
    }
  };

  const previewChanges = async (kind: Preview["kind"]) => {
    const current = invalidate();
    const controller = new AbortController();
    request.current = controller;
    setError(null);
    setPreview(null);
    setBusy("preview");
    try {
      const books = kind === "save" && exactDraft !== null ? exactBooks(JSON.parse(exactDraft).books) : undefined;
      const boundaries = kind === "save" && !books ? validatedRows(rows) : [];
      const end = kind === "save" && !books && lastChapter.trim() ? decimal(lastChapter) : undefined;
      if (end === null) throw new Error("Enter a valid last chapter.");
      if (end && compareDecimal(end, boundaries.at(-1)!.first_chapter) < 0) throw new Error("The last chapter must not precede the last book.");
      const result = kind === "save"
        ? (books ? await api.previewExactBookMap(mangaId, books, controller.signal) : end ? await api.previewChapterMap(mangaId, boundaries, controller.signal, end) : await api.previewChapterMap(mangaId, boundaries, controller.signal))
        : await api.previewChapterMapRemoval(mangaId, controller.signal);
      if (current === version.current) setPreview({ kind, result, boundaries, lastChapter: end, books });
    } catch (caught) {
      if (current === version.current) setError(caught instanceof Error ? caught.message : String(caught));
    } finally { if (current === version.current) setBusy(null); }
  };

  const confirm = async () => {
    if (!preview?.result.confirmation_snapshot) return;
    const current = invalidate();
    const controller = new AbortController();
    request.current = controller;
    setBusy("save");
    setError(null);
    try {
      const result = preview.kind === "save"
        ? (preview.books ? await api.saveExactBookMap(mangaId, preview.books, preview.result.confirmation_snapshot, controller.signal) : preview.lastChapter ? await api.saveChapterMap(mangaId, preview.boundaries, preview.result.confirmation_snapshot, controller.signal, preview.lastChapter) : await api.saveChapterMap(mangaId, preview.boundaries, preview.result.confirmation_snapshot, controller.signal))
        : await api.removeChapterMap(mangaId, preview.result.confirmation_snapshot, controller.signal);
      if (current !== version.current) return;
      const persisted = await api.chapterMap(mangaId, controller.signal);
      if (current !== version.current) return;
      const expected = preview.kind === "save" ? preview.boundaries : [];
      const matches = (actual: ChapterMapBoundary[]) =>
        actual.length === expected.length && actual.every((row, index) =>
          decimal(row.volume) === expected[index].volume &&
          decimal(row.first_chapter) === expected[index].first_chapter);
      const endMatches = !preview.lastChapter || decimal(persisted.saved_last_chapter ?? "") === preview.lastChapter;
      const bookMatches = preview.books ? JSON.stringify(persisted.books) === JSON.stringify(preview.books) && JSON.stringify(result.books) === JSON.stringify(preview.books) : matches(result.boundaries) && matches(persisted.boundaries);
      if (!bookMatches || !endMatches) {
        setPreview(null);
        setError(t("The saved book boundaries could not be verified. Your draft has been kept. Preview and save again."));
        return;
      }
      await onSaved(result);
    } catch (caught) {
      if (current !== version.current) return;
      if (caught instanceof ApiError && caught.status === 409) {
        setPreview(null);
        setError(t("The saved map or chapter list changed. Preview again before confirming. {error}", { error: caught.message }));
      } else setError(caught instanceof Error ? caught.message : String(caught));
    } finally { if (current === version.current) setBusy(null); }
  };

  const close = () => { if (busy !== "save") { invalidate(); onClose(); } };
  const warnings = [...new Set(preview ? preview.result.warnings : saved?.warnings ?? [])];
  const finalInterval = preview?.result.intervals.at(-1);

  return <Modal title={t("Set book boundaries")} onClose={close} wide footer={<>
    <button type="button" className="btn" disabled={busy === "save"} onClick={close}>{t("Cancel")}</button>
    {preview ? <>
      <button type="button" className="btn" disabled={busy === "save"} onClick={() => { invalidate(); setPreview(null); setError(null); }}>{t("Edit boundaries")}</button>
      <button type="button" className={`btn ${preview.kind === "remove" ? "btn-danger" : "btn-primary"}`} disabled={busy === "save" || !preview.result.confirmation_snapshot} onClick={() => void confirm()}>{busy === "save" ? t("Saving…") : preview.kind === "remove" ? t("Confirm removal") : t("Confirm and save boundaries")}</button>
    </> : saved ? <button type="button" className="btn btn-primary" disabled={busy !== null || wikiBusy} onClick={() => void previewChanges("save")}>{busy === "preview" ? t("Previewing…") : t("Preview changes")}</button> : null}
  </>}>
    <p><strong>{title}</strong></p>
    <p>{t("Enter the first chapter in each book. A book ends before the next book starts; the last book ends at the last known canonical chapter. Decimal chapters such as 55.5 are preserved.")}</p>
    <p className="muted small">{t("Without confirmed boundaries, chapters are divided evenly and estimates update with new releases. Saving boundaries updates chapter assignments and Missing. It never queues downloads or retires files. Saved boundaries remain fixed when the catalogue changes.")}</p>
    {error ? <p className="banner banner-danger" role="alert">{error}</p> : null}
    {!saved && busy === "load" ? <Spinner /> : null}
    {!saved && error ? <button type="button" className="btn" onClick={() => void load()}>{t("Retry loading boundaries")}</button> : null}
    {saved ? <>
      {!preview ? saved.last_known_chapter !== null ? <p>{t("Default map endpoint (not verified):")} <strong>{saved.last_known_chapter}</strong></p> : <p className="banner banner-warn">{t("The last canonical chapter is not known. Enter the verified final chapter to confirm a complete map.")}</p> : null}
      {warnings.map((warning) => <p key={warning} className="banner banner-warn">{warning}</p>)}
      {!preview ? <>
        {saved.diagnostics ? <section className="banner banner-info" style={{ display: "block", overflowWrap: "anywhere", minWidth: 0 }}>
          <div><strong>{t("Catalogue chapter count")}: {saved.diagnostics.catalogue_count ?? "—"}</strong></div>
          <div className="small">{saved.diagnostics.catalogue_count_source ?? t("Unknown source")}</div>
          <div style={{ marginTop: "0.65rem" }}>{t("Observed source endpoint")}: <strong>{saved.diagnostics.observed_last_chapter ?? "—"}</strong></div>
          <div>{t("Distinct mapped chapter labels")}: {saved.diagnostics.observed_distinct_chapters}</div>
          <div style={{ marginTop: "0.65rem" }}>{t("Provider endpoint")}: {saved.diagnostics.provider_last_chapter ?? "—"}</div>
        </section> : null}
        {exactDraft !== null ? <><p>{t("Exact book map — explicit chapter order")}</p><textarea className="input" rows={12} aria-label="Exact book map JSON" value={exactDraft} onChange={event => { edit(rows); setExactDraft(event.target.value); }} /></> : <>
        <label>{t("Last chapter (optional override)")}
          <input className="input" type="number" min="0" step="any" value={lastChapter} onChange={(event) => { edit(rows); setLastChapter(event.target.value); }} placeholder={saved.saved_last_chapter ?? saved.last_known_chapter ?? ""} />
        </label>
        <p className="muted small">{t("Enter the verified final chapter if the catalogue is incomplete. Leave blank to keep the saved or known final chapter.")}</p>
        <p><StatusPill kind={fromSuggestions ? "warn" : saved.boundaries.length ? "info" : "muted"}>{fromSuggestions ? t("Catalogue suggestions — not verified") : saved.boundaries.length ? t("Operator boundaries") : t("No book boundaries yet")}</StatusPill></p>
        <div className="data-table-frame"><table className="table responsive-list-table"><thead><tr><th>{t("Book")}</th><th>{t("First chapter")}</th><th>{t("Actions")}</th></tr></thead><tbody>
          {rows.map((row, index) => <tr key={index}>
            <td data-label={t("Book")}><input className="input" aria-label={t("Book number in row {row}", { row: index + 1 })} inputMode="decimal" maxLength={64} value={row.volume} onChange={(event) => edit(rows.map((item, position) => position === index ? { ...item, volume: event.target.value } : item))} /></td>
            <td data-label={t("First chapter")}><input className="input" aria-label={t("First chapter in row {row}", { row: index + 1 })} inputMode="decimal" maxLength={64} value={row.first_chapter} onChange={(event) => edit(rows.map((item, position) => position === index ? { ...item, first_chapter: event.target.value } : item))} /></td>
            <td data-label={t("Actions")}><button type="button" className="btn btn-ghost" aria-label={t("Remove boundary row {row}", { row: index + 1 })} onClick={() => edit(rows.filter((_, position) => position !== index))}>{t("Remove")}</button></td>
          </tr>)}
        </tbody></table></div>
        {!rows.length ? <p className="muted">{t("No boundaries in this draft. Add the books you can verify.")}</p> : null}
        </>}
        <section style={{display: "grid", gap: "0.65rem", marginTop: "1rem"}}>
          <button type="button" className="btn" disabled={busy !== null || wikiBusy} onClick={() => void findBookStructure()}>{wikiBusy ? t("Searching Wikipedia…") : t("Find book structure on Wikipedia")}</button>
          <details>
            <summary>{t("Use a specific Wikipedia article (optional)")}</summary>
            <label>{t("Article title")}<input className="input" value={wikiArticle} onChange={event => setWikiArticle(event.target.value)} maxLength={240} placeholder="List of manga chapters" /></label>
            <label>{t("Wikipedia language")}<select className="input" value={wikiLanguage} onChange={event => setWikiLanguage(event.target.value)}><option value="en">English</option><option value="fr">Français</option></select></label>
          </details>
          {wikiResult ? <div className="banner banner-info" style={{display: "block", overflowWrap: "anywhere"}}>
            <p><strong>{t("Wikipedia book structure")}</strong> · {wikiResult.books.length} {t("books")}</p>
            <p><a href={wikiResult.url} target="_blank" rel="noreferrer">{wikiResult.article}</a> ({wikiResult.language})</p>
            {wikiResult.warnings.map((warning, i) => <p key={i}>{warning}</p>)}
            <details><summary>{t("Review extracted chapters")}</summary>
              {wikiResult.books.map(book => <p key={book.volume}><strong>{t("Book")} {book.volume}:</strong> {book.chapters.join(", ")}</p>)}
            </details>
            {wikiResult.resolved_duplicates?.length ? <details open><summary>{t("Source title matches")}</summary>{wikiResult.resolved_duplicates.map((entry, i) => <p key={i}>{t("Book")} {entry.volume}: {entry.description} → {entry.matched_label}</p>)}</details> : null}
            {wikiResult.duplicate_entries?.length ? <details open><summary>{t("Conflicting chapter entries")}</summary>{wikiResult.duplicate_entries.map((entry, i) => <p key={i}>{t("Book")} {entry.volume}: {entry.description}</p>)}</details> : null}
            {wikiResult.unresolved.length ? <details><summary>{t("Unrecognized entries")} ({wikiResult.unresolved_count})</summary>
              {wikiResult.unresolved.map((item, i) => <p key={i}>{t("Book")} {item.volume}: {item.description}</p>)}
            </details> : null}
            <button type="button" className="btn btn-primary" disabled={!wikiResult.can_import || busy !== null || wikiBusy} onClick={() => {
              try {
                const books = exactBooks(wikiResult.books);
                edit([]); setExactDraft(JSON.stringify({books}, null, 2)); setLastChapter(""); setFromSuggestions(false);
              } catch (caught) {setError(String(caught));}
            }}>{t("Use as exact book map draft")}</button>
            {!wikiResult.can_import ? <>
              <p>{t("This result is incomplete or conflicts with the selected edition. No map has been imported.")}</p>
              <button type="button" className="btn" disabled={busy !== null || wikiBusy} onClick={() => {
                edit([]); setExactDraft(JSON.stringify({books: wikiResult.books}, null, 2)); setLastChapter(""); setFromSuggestions(false);
              }}>{t("Open draft to resolve conflicts manually")}</button>
              <p className="small">{t("Duplicate labels must still be resolved before preview or save. Do not invent labels or remove chapters just to bypass validation.")}</p>
            </> : null}
          </div> : null}
        </section>
        <div className="toolbar-group">
          <label className="btn">{t("Import map JSON")}
            <input type="file" accept="application/json,.json" hidden onChange={async event => {
              const file = event.target.files?.[0];
              event.target.value = "";
              if (!file) return;
              const current = version.current;
              try {
                if (file.size > 256 * 1024) throw new Error("Map JSON must be smaller than 256 KiB");
                const parsed: unknown = JSON.parse(await file.text());
                if (current !== version.current) return;
                if (parsed && typeof parsed === "object" && "books" in parsed) {
                  const books = exactBooks(parsed.books);
                  edit([]); setExactDraft(JSON.stringify({books}, null, 2)); setLastChapter(""); setFromSuggestions(false); return;
                }
                const data = Array.isArray(parsed) ? parsed : (parsed && typeof parsed === "object" && "boundaries" in parsed ? parsed.boundaries : null);
                if (!Array.isArray(data)) throw new Error("Expected a boundaries array");
                const imported = data.map(row => {
                  if (!row || typeof row !== "object" || typeof row.volume !== "string" || typeof row.first_chapter !== "string") throw new Error("Boundary numbers must be strings");
                  return { volume: row.volume, first_chapter: row.first_chapter };
                });
                const endValue = parsed && typeof parsed === "object" && "last_chapter" in parsed ? parsed.last_chapter : undefined;
                const importedEnd = endValue === undefined ? "" : decimal(String(endValue));
                if (importedEnd === null) throw new Error("Invalid last_chapter in map JSON");
                if (imported.some(row => row.first_chapter.trim().startsWith("-"))) {
                  throw new Error("This boundary map contains negative chapters. Import an Exact Book Map with a books array and an explicit ordered chapters array for each volume. Export source chapters to prepare the exact map.");
                }
                edit(validatedRows(imported));
                setExactDraft(null);
                setLastChapter(importedEnd);
                setFromSuggestions(false);
              } catch (caught) { if (current === version.current) setError(String(caught)); }
            }} />
          </label>
          <button type="button" className="btn" disabled={busy !== null} onClick={async () => {
            try {
              const data = await api.exportSourceChapters(mangaId);
              const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], {type: "application/json"}));
              const link = document.createElement("a"); link.href = url; link.download = "tankarr-source-chapters.json"; document.body.appendChild(link); link.click(); link.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 1000);
            } catch (caught) { setError(String(caught)); }
          }}>{t("Export source chapters")}</button>
          {exactDraft === null ? <button type="button" className="btn" disabled={busy !== null} onClick={() => { edit(rows); setExactDraft(JSON.stringify({books: saved.books?.length ? saved.books : []}, null, 2)); }}>{t("Edit exact book map")}</button> : null}
          <button type="button" className="btn" disabled={exactDraft !== null || rows.length >= MAX_BOUNDARIES} onClick={() => edit([...rows, { volume: "", first_chapter: "" }])}>{t("Add book boundary")}</button>
          {saved.boundaries.length > 0 && saved.suggestions.length > 0 ? <button type="button" className="btn" onClick={() => { edit(saved.suggestions); setExactDraft(null); setFromSuggestions(true); }}>{t("Use catalogue suggestions")}</button> : null}
          {saved.boundaries.length > 0 ? <button type="button" className="btn btn-danger" disabled={busy !== null} onClick={() => void previewChanges("remove")}>{t("Preview removing operator map")}</button> : null}
        </div>
      </> : <section aria-label={t("Boundary change preview")}>
        <h3>{preview.kind === "remove" ? t("Remove operator boundaries") : t("Review book assignments")}</h3>
        {preview.kind === "remove" ? <p>{t("The operator map will be removed. Books without explicit readings return to an even estimate; catalogue suggestions remain unconfirmed.")}</p> : <p>{t("These assignments will replace the current operator map and take priority over catalogue suggestions.")}</p>}
        {preview.result.intervals.length ? <ul>{preview.result.intervals.map((interval) => <li key={interval.volume}>
          <strong>{t("Book {volume}: chapters {first}–{last}", { volume: interval.volume, first: interval.first_chapter, last: interval.last_chapter })}</strong>
          <details><summary>{tn(interval.chapters.length, "{count} canonical chapter", "{count} canonical chapters")}</summary><p>{interval.chapters.join(", ")}</p></details>
        </li>)}</ul> : <p>{t("No operator book assignments remain in this preview.")}</p>}
        {preview.kind === "save" && finalInterval ? <p className="banner banner-info">{t("Book {volume} ends at chapter {chapter}, the last canonical chapter known for this preview. Future chapters will not extend this map automatically.", { volume: finalInterval.volume, chapter: finalInterval.last_chapter })}</p> : null}
        <p>{preview.result.chapter_index.unit === "volume" ? tn(preview.result.chapter_index.mapped_missing_count, "{count} missing book after this change.", "{count} missing books after this change.") : tn(preview.result.chapter_index.mapped_missing_count, "{count} missing chapter after this change.", "{count} missing chapters after this change.")}</p>
      </section>}
    </> : null}
  </Modal>;
}
