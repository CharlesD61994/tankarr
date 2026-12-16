import { useState } from "react";
import { api, request } from "../api";
import { Modal } from "../components";
import type { BooksAssemblyPreview } from "../types";

type Options = { management?: string; publication?: string; scan?: boolean };
type Panel = { active: boolean; configured: boolean; options: Options; effective: Options; status: string; published: string[] };
type Plan = { write: string[]; retire: string[]; staged: string[]; snapshot: string };

export function PublicationControls({ id, refresh, ended }: {id?: string; refresh?: () => void; ended?: boolean}) {
  const [panel, setPanel] = useState<Panel>();
  const [plan, setPlan] = useState<Plan>();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [dirty, setDirty] = useState(false);
  async function run(action: string) {
    setBusy(true);
    setMessage("");
    try {
      const init = {method:"POST",body:JSON.stringify({action,manga_id:id,options:panel?.options,snapshot:plan?.snapshot})};
      if (action === "preview") {
        setPlan(await request<Plan>("/api/library/publication",init));
      } else {
        setPanel(await request<Panel>("/api/library/publication",init));
        setPlan(undefined);
        setDirty(false);
        if (action !== "status") {
          setMessage(action === "save" ? "Settings saved" : "Published to library");
          refresh?.();
        }
      }
    } catch (error) {
      setMessage(String(error));
    } finally {
      setBusy(false);
    }
  }
  function edit(key: keyof Options, value: string | boolean) {
    if (!panel) return;
    const options = {...panel.options, [key]:value};
    if (value === "") delete options[key];
    setPanel({...panel,options});
    setDirty(true);
    setPlan(undefined);
  }
  return <details className="portable-covers" onToggle={event => {
    if (event.currentTarget === event.target && event.currentTarget.open && !dirty) void run("status");
  }}>
    <summary>Book management and library publication</summary>
    {panel && <fieldset disabled={busy}>
      <legend>{id ? "Series overrides" : "Global defaults"}</legend>
      <label>Management
        <select className="input" value={panel.options.management ?? (id ? "" : "automatic")} onChange={e => edit("management",e.target.value)}>
          {id && <option value="">Inherit global setting</option>}
          <option value="automatic">Automatic</option>
          <option value="volumes">Volumes</option>
          <option value="chapters">Chapters</option>
          <option value="hybrid">Volumes + latest chapters</option>
        </select>
      </label>
      <label>Reader library
        <select className="input" value={panel.options.publication ?? (id ? "" : "legacy")} onChange={e => edit("publication",e.target.value)}>
          {id && <option value="">Inherit global setting</option>}
          <option value="volumes">Volumes only</option>
          <option value="hybrid">Volumes + latest chapters</option>
          <option value="chapters">Chapters only</option>
          <option value="legacy">Legacy / mixed</option>
        </select>
      </label>
      {ended && <p>Volumes only is recommended for a finished series collected in books.</p>}
      {!id && <label><input type="checkbox" checked={!!panel.options.scan} onChange={e => edit("scan",e.target.checked)} /> Request a grouped Komga scan after publication</label>}
      <p>Acquisition settings stay independent. Hybrid publication requires a confirmed end marked latest_after.</p>
      <p>{panel.active ? "Separate reader library active" : panel.configured ? "Reader library awaiting activation in General settings" : "Single library. Mount a dedicated reader directory to separate chapters."}</p>
      {id && <p>Effective settings · {panel.effective.management} · {panel.effective.publication} · {panel.published.length} volumes published {panel.published.join(", ")}</p>}
      <button className="btn" type="button" disabled={!dirty} onClick={() => void run("save")}>Save library settings</button>
      {!id && panel.configured && <button className="btn" type="button" disabled={dirty} onClick={() => void run("preview")}>Preview reader library</button>}
      {plan && <>
        <p>Source paths stay unchanged. Existing reader copies to retire are quarantined.</p>
        {(["write","staged","retire"] as const).map(k => <details key={k}><summary>{k} ({plan[k].length})</summary><ul>{plan[k].map(n => <li key={n}>{n}</li>)}</ul></details>)}
        <button className="btn btn-primary" type="button" onClick={() => void run("activate")}>Confirm reader publication</button>
      </>}
      <p>{panel.status}</p>
    </fieldset>}
    <p role="status">{busy ? "Working…" : message}</p>
  </details>;
}

export function AssemblyReview({id,volume,close,refresh}:{id:string;volume:string;close:()=>void;refresh:()=>void}) {
  const [plan,setPlan] = useState<BooksAssemblyPreview>();
  const [busy,setBusy] = useState(false);
  const [message,setMessage] = useState("");
  async function review() {
    setBusy(true);
    try {
      if (!plan) {
        if (volume) {
          const book = await api.previewBookAssembly(id,volume);
          setPlan({books:[book],errors:[],confirmation_snapshot:book.confirmation_snapshot});
        } else setPlan(await api.previewBooksAssembly(id));
        setMessage("");
      } else {
        if (volume) await api.assembleBook(id,volume,plan.confirmation_snapshot);
        else {
          const result = await api.assembleBooks(id,plan.confirmation_snapshot);
          if (result.errors.length) {
            refresh();
            throw new Error(result.errors.map(e => e.volume+" · "+e.message).join("\n"));
          }
        }
        refresh();
        close();
      }
    } catch (error) {
      setMessage(String(error));
      setPlan(undefined);
    } finally { setBusy(false); }
  }
  return <Modal title={volume ? "Assemble book "+volume : "Assemble all covered books"} onClose={close} footer={<button className="btn btn-primary" disabled={busy} onClick={() => void review()}>{plan ? "Confirm assembly" : "Preview assembly"}</button>}>
    <p>Review the source chapters. Tankarr validates the new CBZ before recycling the covered files.</p>
    {plan?.books.map(b => <p key={b.volume}>{b.filename} · {b.pages} pages · {b.chapters.map(c => c.chapter).join(", ")}</p>)}
    {plan?.errors.map(e => <p key={e.volume}>{e.volume} · {e.message}</p>)}
    <p role="status">{busy ? (plan ? "Assembling…" : "Checking chapters…") : message}</p>
  </Modal>;
}
