import { useEffect, useState } from "react";
import { request } from "../api";
import { serverUrl } from "../serverUrl";

type Candidate = {
  digest: string;
  saved_on_server?: boolean;
  image_error?: string;
  verification_error?: string;
  verification_warning?: string;
  title: string;
  provider: string;
  publisher: string;
  language: string;
  isbn: string;
  date: string;
  kind: string;
  volume: string;
  verified: boolean;
  relevant?: boolean;
  width: number;
  height: number;
  format: string;
  size: number;
  quality: string;
  defects: string[];
};
type Config = {
  automatic: boolean;
  assembly: boolean;
  embed: boolean;
  batch: boolean;
  retry: boolean;
  retry_hours: number;
  retry_limit: number;
  publisher: string;
  providers: string[];
  minimum: number[];
  recommended: number[];
  preferred: number[];
};
type CoverState = {
  ready?: boolean;
  edition_repair?: {isbn?: string; publisher?: string; original_publisher?: string};
  check?: {time?: number; errors?: string[]; comparison?: {
    status: string; reasons: string[]; replacement_available?: boolean;
    comparisons: {provider: string; aspect_difference_pct: number; hash_distance: number; rgb_rms: number; reference_width: number; reference_height: number; normalized_hash_distance?: number; normalized_gray_rms?: number; outcome?: string}[];
  }};
  first?: Candidate & { managed: boolean; front?: string[] };
  status: string;
  isbn: string;
  discovery?: { isbn?: string; sources?: string[]; publisher?: string };
  distributor?: { isbn?: string; publisher?: string; provider?: string; url?: string };
  embedded?: Partial<Candidate> & { approved?: boolean };
};
type Panel = {
  volumes: Record<string, { verified: boolean; approved?: boolean; width?: number; height?: number; last?: string; retry: boolean }>;
  options: Config;
  edition: { english_title: string; publisher: string; kind: string };
  history: { total: number; results: Record<string, string> }[];
  running: boolean;
};
async function call<T>(id: string, action: string, body: object = {}) {
  return request<T>(`/api/manga/${encodeURIComponent(id)}/covers`, {
    method: "POST",
    body: JSON.stringify({ action, ...body }),
  });
}

export const embedOriginal = (id: string, volume: string) => call(id, "embed", { volume });

export function BookCovers({
  id,
  volume,
  refresh,
}: {
  id: string;
  volume: string;
  refresh?: () => void;
}) {
  const [rows, setRows] = useState<Candidate[]>([]);
  const [showExcluded, setShowExcluded] = useState(false);
  const [betterOnly, setBetterOnly] = useState(false);
  const [minimumOnly, setMinimumOnly] = useState(false);
  const [imagesOnly, setImagesOnly] = useState(false);
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [isbn, setIsbn] = useState("");
  const [state, setState] = useState<CoverState>();
  const proof = state?.discovery;
  const image = state?.embedded;
  const excludedCount = rows.filter((r) => r.relevant === false).length;
  const first = state?.first;
  const visible = rows.filter((r) => {
    if (imagesOnly && !r.digest) return false;
    if (r.relevant === false) return showExcluded;
    if (minimumOnly && (!r.digest || r.quality === "below minimum")) return false;
    if (betterOnly && first && (!r.digest || r.width < first.width || r.height < first.height || (r.width === first.width && r.height === first.height))) return false;
    return true;
  }).sort((a, b) => Number(b.relevant !== false) - Number(a.relevant !== false) || Number(!!b.digest) - Number(!!a.digest));
  useEffect(() => {
    let active = true;
    void call<CoverState>(id, "state", { volume })
      .then((r) => {
        if (!active) return;
        setState(r);
        setStatus(r.status);
        setIsbn(r.isbn);
      })
      .catch((error) => active && setStatus(String(error)));
    return () => { active = false; };
  }, [id, volume]);
  async function run(action: string, digest?: string, replaceDigest?: string) {
    setBusy(true);
    try {
      const result = await call<{
        status: string;
        rows: Candidate[];
        errors: string[];
        diagnostics?: string[];
        distributor?: CoverState["distributor"];
      }>(id, action, { volume, digest, isbn, replace_digest: replaceDigest });
      if (action === "search" || action === "public_image") {
        setRows(result.rows);
        if (result.distributor !== undefined) {
          setState((previous) => previous ? {...previous, distributor: result.distributor} : previous);
        }
        setStatus(
          [
            result.rows.length
              ? "Check edition, watermarks and image quality before selecting."
              : "No covers",
            ...(result.diagnostics ?? result.errors.map((p) => p + " unavailable")),
          ].join(" · "),
        );
      } else {
        setStatus([result.status, ...(result.diagnostics ?? [])].join(" · "));
        if (action === "isbn") setRows([]);
        refresh?.();
        void call<CoverState>(id, "state", { volume }).then(setState).catch(() => setState(undefined));
      }
    } catch (e) {
      if (action === "select_embed" && digest) {
        try {
          const current = await call<CoverState>(id, "state", { volume });
          setState(current);
          if (current.first?.digest === digest && current.embedded?.digest === digest) {
            setStatus(`Cover embedded and confirmed — ${current.first.width} × ${current.first.height}`);
            refresh?.();
          } else {
            setStatus("Integration not confirmed. Original saved on server; check status before retrying. " + String(e));
          }
        } catch {
          setStatus("Connection lost; integration not confirmed. Original saved on server. Reopen this volume to check before retrying.");
        }
      } else setStatus(String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <fieldset disabled={busy} className="portable-covers">
      <legend>English volume cover</legend>
      {state?.first?.digest && <div className="artwork-upload-row">
        <img src={serverUrl("/api/manga/"+encodeURIComponent(id)+"/covers/"+encodeURIComponent(volume)+"/first/"+state.first.digest)} alt="Existing first CBZ page" width="90" />
        <p>First page · {state.first.width} × {state.first.height} · {state.first.quality} · {state.first.defects.join(", ")}
        {state.first.front?.length ? " · FrontCover index " + state.first.front.join(", ") : ""}
      </p></div>}
      {state?.check?.time && <small>Last search {new Date(state.check.time * 1000).toLocaleString()} · {state.check.errors?.join(" · ")}</small>}
      {image?.digest && (
        <p>Embedded in CBZ · {image.provider} · {image.width} × {image.height}
          {image.isbn && ` · ISBN ${image.isbn}`} · {image.approved ? "Manually approved" : image.verified ? "Edition verified" : "Manual choice"}
        </p>
      )}
      {proof?.isbn && <p>Discovered ISBN {proof.isbn} · {proof.publisher} · {proof.sources?.join(" + ")}</p>}
      <p className="muted small">Leave the reference blank for automatic discovery. A cover does not certify the translation.</p>
      <label>
        Optional ISBN-13 override
        <input
          value={isbn}
          placeholder="Use catalogue ISBN"
          maxLength={20}
          onChange={(e) => setIsbn(e.target.value)}
        />
        <button className="btn" type="button" onClick={() => void run("isbn")}>
          Save reference
        </button>
      </label>
      <div className="chip-row">
        {Object.entries({
          auto: "Find official cover automatically",
          search: "Search and choose cover",
          embed: "Embed cover in CBZ",
          approve: "Keep and approve existing cover",
          ...(image?.approved ? { unapprove: "Revoke manual approval" } : {}),
          restore: "Restore original cover",
        }).map(([key, label]) => (
          <button
            key={key}
            type="button"
            className="btn"
            disabled={(key === "embed" && !state?.ready) || (key === "approve" && !state?.first?.digest) || (key === "restore" && !state?.first?.managed)}
            onClick={() => void run(key, key === "approve" || key === "unapprove" ? state?.first?.digest : undefined)}
          >
            {label}
          </button>
        ))}
      </div>
      {state?.distributor?.isbn && state.distributor.url && <div className="portable-covers">
        <strong>Distributor artwork · no extra API key</strong>
        <p className="muted small">ISBN {state.distributor.isbn} · {state.distributor.publisher}. Check the image and edition before selecting or uploading. Existing artwork is not changed by a lookup.</p>
        {state.distributor.provider === "PRH public image" ? <>
          <button type="button" className="btn" onClick={() => {
            setBetterOnly(false);
            setMinimumOnly(false);
            setImagesOnly(false);
            void run("public_image");
          }}>Download high-resolution cover to server</button>
          <a href={state.distributor.url} target="_blank" rel="noopener noreferrer">Open PRH catalogue (high-resolution download)</a>
          <small>Native TIFF preferred, converted without resizing; JPEG fallback if unavailable. On demand only, no batch or retry after a block.</small>
        </> : <>
          <a href={state.distributor.url} target="_blank" rel="noopener noreferrer">Try Simon &amp; Schuster high-resolution JPEG</a>
          <button type="button" className="btn" onClick={() => {
            if (!window.confirm("Download this one public image to your private library? Only proceed if your use is permitted. No bulk search or access bypass.")) return;
            setBetterOnly(false);
            setMinimumOnly(false);
            setImagesOnly(false);
            void run("public_image");
          }}>Download JPEG to server</button>
          <small>One explicit file request, not a catalogue scraper. The original stays on the server. Browser download remains available.</small>
        </>}
      </div>}
      {(image?.approved || image?.verified) && <div className="portable-covers">
        <p className="muted small">Your approved or verified cover stays protected while searching. Nothing is replaced unless you explicitly choose new artwork.</p>
        <button type="button" className="btn" onClick={() => {
          setBetterOnly(true);
          setImagesOnly(true);
          void run("search");
        }}>Search for a higher-resolution cover</button>
      </div>}
      {state?.edition_repair?.isbn && <div className="portable-covers">
        <p>CBZ publisher: {state.edition_repair.original_publisher} · Reference edition: {state.edition_repair.publisher} · ISBN {state.edition_repair.isbn}</p>
        <p className="muted small">Only confirm if you have independently checked that the actual book contents correspond to this English edition. A matching cover alone is not proof.</p>
        <button type="button" className="btn" onClick={() => {
          if (window.confirm("I confirm the actual book contents correspond to this English edition. Update publisher and ISBN only, preserving all pages?")) {
            void run("repair_edition", state.first?.digest);
          }
        }}>Confirm English content edition and correct CBZ metadata</button>
      </div>}
      <small>
        {!state?.ready && "Select or upload an original before embedding. "}
        Restore recovers the original pages and keeps the separate poster.
      </small>
      <p role="status">{busy ? "Working…" : status}</p>
      {!busy && state?.check?.comparison && <div className="portable-covers">
        <strong>Existing cover comparison</strong>
        <p className="muted small">{state.check.comparison.status}</p>
        {state.check.comparison.replacement_available === false && <p className="muted small">No replacement-quality cover found. Existing image retained.</p>}
        {state.check.comparison.reasons.map((reason, i) => <p className="muted small" key={i}>{reason}</p>)}
        {state.check.comparison.comparisons.map((c, i) => <p className="muted small" key={i}>
          {c.provider}{c.outcome ? " · " + c.outcome : ""} · {c.reference_width} × {c.reference_height} · aspect difference {c.aspect_difference_pct}% · hash distance {c.hash_distance}/192 · RGB difference {c.rgb_rms}
          {c.normalized_hash_distance !== undefined && <> · aligned grayscale hash {c.normalized_hash_distance}/192 · grayscale difference {c.normalized_gray_rms}</>}
        </p>)}
        {state.check.comparison.status === "Existing cover likely correct" && <p className="muted small">Advisory only. The CBZ is unchanged; review and approve the existing cover manually if correct.</p>}
      </div>}
      {rows.length > 0 && <div className="portable-covers">
        <p>{visible.length} of {rows.length} catalogue results shown.</p>
        <label><input type="checkbox" checked={imagesOnly} onChange={(e) => setImagesOnly(e.target.checked)} /> Show results with cover images only</label>
        <label><input type="checkbox" checked={minimumOnly} onChange={(e) => setMinimumOnly(e.target.checked)} /> Hide covers below minimum resolution</label>
        {first && <label><input type="checkbox" checked={betterOnly} onChange={(e) => setBetterOnly(e.target.checked)} /> Higher resolution than existing cover only</label>}
        {excludedCount > 0 && <label><input type="checkbox" checked={showExcluded} onChange={(e) => setShowExcluded(e.target.checked)} /> Show excluded catalogue records ({excludedCount})</label>}
        {!visible.length && <p className="muted small">No matching results with these filters.</p>}
      </div>}
      {visible.map((r, i) => {
        const src = serverUrl("/api/covers/preview/" + r.digest);
        return (
          <div className={`artwork-upload-row cover-result${r.digest ? "" : " cover-result-text-only"}`} key={`${r.provider}:${r.isbn}:${r.title}:${r.digest}:${i}`}>
            {r.digest && <a href={src} target="_blank" rel="noreferrer">
              <img loading="lazy" width="90" src={src} alt="Full resolution preview" />
            </a>}
            <div>
              <strong>{r.title}</strong>
              <br />
              {[
                r.provider,
                r.publisher,
                r.language,
                "Vol. " + r.volume,
                r.isbn,
                r.date,
                r.kind,
                r.relevant === false ? "Excluded — identity mismatch" : r.verified ? "ISBN match" : "Manual review",
              ]
                .filter(Boolean)
                .join(" · ")}
              <br />
              {r.digest ? <>{r.width} × {r.height} · {r.format} · {r.size.toLocaleString()} B
                · {r.quality} {r.defects.join(", ")}</> : r.image_error ?? "Metadata only"}
              {r.saved_on_server && <p className="muted small">Original saved on server</p>}
              {r.relevant !== false && r.verification_error && <p className="muted small">{r.verification_error}</p>}
              {r.relevant !== false && r.verification_warning && <p className="muted small">{r.verification_warning}</p>}
              {r.relevant !== false && !r.verified && r.isbn && (
                <button className="btn" type="button" onClick={() => setIsbn(r.isbn)}>
                  Copy ISBN to reference
                </button>
              )}
            </div>
            {r.relevant !== false && r.digest && <button
              className="btn"
              type="button"
              onClick={() => {
                if (r.saved_on_server) {
                  if (!window.confirm("Use this cover and integrate it into the CBZ? Verify the illustration and volume first.")) return;
                  if (first?.digest && !first.managed && !window.confirm(
                    "Confirm the current first page is a cover and may be replaced. The original remains restorable. Cancel stops the operation."
                  )) return;
                  void run("select_embed", r.digest, first?.digest);
                } else if (r.provider !== "PRH public image" || window.confirm(
                  "I checked this image against the requested English volume and want to select it manually. The image is not proof of the book's edition."
                )) void run("select", r.digest);
              }}
            >
              {r.saved_on_server ? "Use and embed cover" : "Select"}
            </button>}
          </div>
        );
      })}
    </fieldset>
  );
}

export function SeriesCovers({ id, choose, refresh, dialogOpen = false }: {
  id: string;
  choose: (volume: string) => void;
  refresh: () => void;
  dialogOpen?: boolean;
}) {
  const [dirty, setDirty] = useState(false);
  const [panel, setPanel] = useState<Panel>();
  const [message, setMessage] = useState("");
  async function run(action: string) {
    try {
      const result = await call<Panel>(
        id,
        action,
        action === "save"
          ? { options: panel?.options, edition: panel?.edition }
          : {},
      );
      if (panel?.running && !result.running) refresh();
      setPanel(result);
      if (action === "save") setDirty(false);
      setMessage(action === "save" ? "Saved" : "");
    } catch (e) {
      setMessage(String(e));
    }
  }
  const running = panel?.running;
  useEffect(() => {
    if (!running) return;
    const timer = setTimeout(() => void run("status"), 3000);
    return () => clearTimeout(timer);
  }, [panel, id, running]);
  useEffect(() => {
    if (!dialogOpen && panel && !dirty) void run("status");
  }, [dialogOpen, id]);
  const o = panel?.options;
  const volumes = Object.entries(panel?.volumes ?? {}).sort(([a], [b]) => Number(a) - Number(b));
  const missing = volumes.filter(([, info]) => !info.verified);
  const approved = volumes.filter(([, info]) => info.verified);
  function change(values: Partial<Config>) {
    if (panel) setPanel({ ...panel, options: { ...panel.options, ...values } });
  }
  return (
    <details
      className="portable-covers"
      onToggle={(event) => {
        if (event.target === event.currentTarget && event.currentTarget.open && !dirty)
          void run("status");
      }}
    >
      <summary>Official volume covers · English</summary>
      {panel && o && (
        <>
          <details>
            <summary>Without a verified embedded cover ({missing.length})</summary>
            <div className="chip-row">
              {missing.map(([vol, info]) => (
                <button type="button" className="btn btn-small" key={vol} onClick={() => choose(vol)}>
                  Vol. {vol} · {info.last ?? "Not checked"}{info.retry ? " · Retry scheduled" : ""}
                </button>
              ))}
            </div>
          </details>
          <details>
            <summary>Approved and verified covers ({approved.length})</summary>
            <div className="chip-row">
              {approved.map(([vol, info]) => (
                <button type="button" className="btn btn-small" key={vol} onClick={() => choose(vol)}>
                  Vol. {vol} · {info.approved ? "Manually approved" : "Verified"}
                  {info.width && info.height ? ` · ${info.width} × ${info.height}` : ""}
                </button>
              ))}
              {!approved.length && <p className="muted small">No approved or verified covers yet.</p>}
            </div>
          </details>
          <button type="button" className="btn btn-small" disabled={dirty || running} onClick={() => void run("status")}>Refresh cover status</button>
          <fieldset disabled={running} onChange={() => setDirty(true)}>
          <legend>Reference edition for this series</legend>
          <p className="muted small">Use both catalogues for cross-checks. For single-catalogue discovery, specify the English publisher.</p>
          <div className="chip-row">
            {(["english_title", "publisher"] as const).map((key) => (
              <label key={key}>
                {key === "publisher" ? "Publisher" : "English title"}
                <input className="input"
                  value={panel.edition[key]}
                  onChange={(e) =>
                    setPanel({
                      ...panel,
                      edition: { ...panel.edition, [key]: e.target.value },
                    })
                  }
                />
              </label>
            ))}
            <select className="input"
              aria-label="Edition"
              value={panel.edition.kind}
              onChange={(e) =>
                setPanel({
                  ...panel,
                  edition: { ...panel.edition, kind: e.target.value },
                })
              }
            >
              {["standard", "omnibus", "collector", "special", "deluxe"].map((k) => (
                <option key={k}>{k}</option>
              ))}
            </select>
          </div>
          <strong>Global cover settings</strong>
          <p>Manual choices are protected. Uncertain matches require review.</p>
          {(["automatic", "assembly", "embed", "batch", "retry"] as const).map(
            (k, i) => (
              <label key={k}>
                <input
                  type="checkbox"
                  checked={o[k]}
                  onChange={(e) => change({ [k]: e.target.checked })}
                />
                {
                  [
                    "Automatically find official volume covers",
                    "Apply during assembly",
                    "Embed covers directly in CBZ",
                    "Enable batch processing",
                    "Retry missing covers after assembly or batch processing",
                  ][i]
                }
              </label>
            ),
          )}
          {o.retry && <>
            <label>Hours between retries
              <input type="number" min="1" max="720" value={o.retry_hours}
                onChange={e => change({ retry_hours: Number(e.target.value) })} />
            </label>
            <label>Maximum retries
              <input type="number" min="1" max="20" value={o.retry_limit}
                onChange={e => change({ retry_limit: Number(e.target.value) })} />
            </label>
          </>}
          <label>
            Preferred publisher
            <input
              value={o.publisher}
              onChange={(e) => change({ publisher: e.target.value })}
            />
          </label>
          <label>
            Provider priority
            <select className="input"
              value={o.providers.join(",")}
              onChange={(e) =>
                change({ providers: e.target.value.split(",").filter(Boolean) })
              }
            >
              {[
                "Google Books,Open Library",
                "Open Library,Google Books",
                "Open Library,Penguin Random House,Google Books",
                "Penguin Random House,Open Library,Google Books",
                "Open Library,Penguin Random House",
                "Google Books,Penguin Random House",
                "Penguin Random House",
                "Google Books",
                "Open Library",
                "",
              ].map((p) => (
                <option key={p} value={p}>
                  {p || "Disabled"}
                </option>
              ))}
            </select>
          </label>
          <p className="muted small">Penguin Random House is optional and uses an exact ISBN. Configure TANKARR_PRH_API_KEY on the server before enabling it. No key is entered here.</p>
          {(["minimum", "recommended", "preferred"] as const).map((k) => (
            <div key={k} className="cover-resolution">
              {k} (px)
              {o[k].map((n, i) => (
                <input
                  aria-label={k + (i ? " height" : " width")}
                  key={i}
                  type="number"
                  min="1"
                  max="20000"
                  value={n}
                  onChange={(e) =>
                    change({
                      [k]: o[k].map((v, j) =>
                        j === i ? Number(e.target.value) : v,
                      ),
                    })
                  }
                />
              ))}
            </div>
          ))}
          <div className="chip-row">
            <button
              className="btn"
              disabled={running}
              onClick={() => void run("save")}
            >
              Save settings
            </button>
            <button
              className="btn"
              disabled={dirty || running || !o.batch}
              onClick={() => void run("batch")}
            >
              Find all official volume covers
            </button>
            <button
              className="btn"
              disabled={dirty || running || !o.batch}
              onClick={() => void run("retry")}
            >
              Retry failed volumes
            </button>
          </div>
          {dirty && <p>Save changes before starting a batch.</p>}
          </fieldset>
          {running && <p>Processing…</p>}
          {panel.history.map((h, i) => (
            <details key={i} open={i === 0}>
              <summary>
                {Object.keys(h.results).length} / {h.total} volumes
              </summary>
              {Object.entries(h.results).map(([v, s]) => (
                <div key={v}>
                  Vol. {v} · {s}
                </div>
              ))}
            </details>
          ))}
        </>
      )}
      <span role="status">{message}</span>
    </details>
  );
}
