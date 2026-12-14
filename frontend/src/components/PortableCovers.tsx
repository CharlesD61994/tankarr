import { useEffect, useState } from "react";
import { request } from "../api";
import { serverUrl } from "../serverUrl";

type Candidate = {
  digest: string;
  title: string;
  provider: string;
  publisher: string;
  language: string;
  isbn: string;
  date: string;
  kind: string;
  volume: string;
  verified: boolean;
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
  publisher: string;
  providers: string[];
  minimum: number[];
  recommended: number[];
  preferred: number[];
};
type Panel = {
  options: Config;
  edition: { english_title: string; publisher: string; kind: string };
  history: { total: number; results: Record<string, string> }[];
  running: boolean;
};
function call<T>(id: string, action: string, body: object = {}) {
  return request<T>(`/api/manga/${encodeURIComponent(id)}/covers`, {
    method: "POST",
    body: JSON.stringify({ action, ...body }),
  });
}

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
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [isbn, setIsbn] = useState("");
  useEffect(() => {
    void call<{ status: string; isbn: string }>(id, "state", { volume })
      .then((r) => {
        setStatus(r.status);
        setIsbn(r.isbn);
      })
      .catch(() => setStatus("No unique managed CBZ"));
  }, [id, volume]);
  async function run(action: string, digest?: string) {
    setBusy(true);
    try {
      const result = await call<{
        status: string;
        rows: Candidate[];
        errors: string[];
      }>(id, action, { volume, digest, isbn });
      if (action === "search") {
        setRows(result.rows);
        setStatus(
          [
            result.rows.length
              ? "Check edition, watermarks and image quality before selecting."
              : "No covers",
            ...result.errors.map((p) => p + " unavailable"),
          ].join(" · "),
        );
      } else {
        setStatus(result.status);
        refresh?.();
      }
    } catch (e) {
      setStatus(String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <fieldset disabled={busy} className="portable-covers">
      <legend>English volume cover</legend>
      <label>
        Verified edition ISBN-13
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
          restore: "Restore original cover",
        }).map(([key, label]) => (
          <button
            key={key}
            type="button"
            className="btn"
            onClick={() => void run(key)}
          >
            {label}
          </button>
        ))}
      </div>
      <small>
        Restore removes the added CBZ page and keeps the separate poster.
      </small>
      <p role="status">{busy ? "Working…" : status}</p>
      {rows.map((r, i) => {
        const src = serverUrl("/api/covers/preview/" + r.digest);
        return (
          <div className="artwork-upload-row" key={i}>
            <a href={src} target="_blank" rel="noreferrer">
              <img width="90" src={src} alt="Full resolution preview" />
            </a>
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
                r.verified ? "ISBN match" : "Manual review",
              ]
                .filter(Boolean)
                .join(" · ")}
              <br />
              {r.width} × {r.height} · {r.format} · {r.size.toLocaleString()} B
              · {r.quality} {r.defects.join(", ")}
            </div>
            <button
              className="btn"
              type="button"
              onClick={() => void run("select", r.digest)}
            >
              Select
            </button>
          </div>
        );
      })}
    </fieldset>
  );
}

export function SeriesCovers({ id }: { id: string }) {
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
      setPanel(result);
      setMessage(action === "save" ? "Saved" : "");
    } catch (e) {
      setMessage(String(e));
    }
  }
  const running = panel?.running;
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => void run("status"), 3000);
    return () => clearInterval(timer);
  }, [running, id]);
  const o = panel?.options;
  function change(values: Partial<Config>) {
    if (panel) setPanel({ ...panel, options: { ...panel.options, ...values } });
  }
  return (
    <details
      className="portable-covers"
      onToggle={(event) => {
        if (event.target === event.currentTarget && event.currentTarget.open)
          void run("status");
      }}
    >
      <summary>Official volume covers · English</summary>
      {panel && o && (
        <>
          <strong>Reference edition for this series</strong>
          <div className="chip-row">
            {(["english_title", "publisher"] as const).map((key) => (
              <label key={key}>
                {key === "publisher" ? "Publisher" : "English title"}
                <input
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
            <select
              aria-label="Edition"
              value={panel.edition.kind}
              onChange={(e) =>
                setPanel({
                  ...panel,
                  edition: { ...panel.edition, kind: e.target.value },
                })
              }
            >
              {["standard", "omnibus", "collector", "special"].map((k) => (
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
                    "Retry missing covers once per batch",
                  ][i]
                }
              </label>
            ),
          )}
          <label>
            Preferred publisher
            <input
              value={o.publisher}
              onChange={(e) => change({ publisher: e.target.value })}
            />
          </label>
          <label>
            Provider priority
            <select
              value={o.providers.join(",")}
              onChange={(e) =>
                change({ providers: e.target.value.split(",").filter(Boolean) })
              }
            >
              {[
                "Google Books,Open Library",
                "Open Library,Google Books",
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
          {(["minimum", "recommended", "preferred"] as const).map((k) => (
            <div key={k} className="chip-row">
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
              disabled={running || !o.batch}
              onClick={() => void run("batch")}
            >
              Find all official volume covers
            </button>
            <button
              className="btn"
              disabled={running || !o.batch}
              onClick={() => void run("retry")}
            >
              Retry failed volumes
            </button>
          </div>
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
