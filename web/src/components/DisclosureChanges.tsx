import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ExternalLink, Loader2 } from "lucide-react";
import clsx from "clsx";
import { api } from "../lib/api";
import { shortDate } from "../lib/format";
import { Badge, Card, ErrorNote, Tabs } from "./ui";

type Section = "risk_factors" | "mda";
type Form = "10-K" | "10-Q";
type Kind = "material" | "new" | "removed" | "modified" | "routine";

const KIND_LABEL: Record<string, string> = { new: "New", removed: "Removed", modified: "Changed", routine: "Figures only" };
const KIND_TONE: Record<string, "good" | "bad" | "accent" | "neutral"> = { new: "good", removed: "bad", modified: "accent", routine: "neutral" };

/** Word-level diff: insertions highlighted, deletions struck through. */
function Diff({ segments }: { segments: { op: string; text: string }[] }) {
  return (
    <p className="text-sm leading-relaxed text-ink-2">
      {segments.map((s, i) =>
        s.op === "equal" ? <span key={i}>{s.text} </span>
          : s.op === "insert" ? <ins key={i} className="rounded bg-good/20 px-0.5 text-[#b9f0b9] no-underline">{s.text} </ins>
            : <del key={i} className="rounded bg-bad/15 px-0.5 text-[#ffb0b0]">{s.text} </del>)}
    </p>
  );
}

export default function DisclosureChanges({ ticker }: { ticker: string }) {
  const [section, setSection] = useState<Section>("risk_factors");
  const [form, setForm] = useState<Form>("10-K");
  const [prior, setPrior] = useState<string>("");
  const [kind, setKind] = useState<Kind>("material");
  const [category, setCategory] = useState<string | null>(null);
  const [shown, setShown] = useState(12);

  const filings = useQuery({ queryKey: ["disc-filings", ticker, form], queryFn: () => api(`/disclosures/${ticker}/filings?form=${form}`) });
  const current = filings.data?.[0]?.accession_number;
  const q = useQuery({
    queryKey: ["disc", ticker, section, form, prior],
    queryFn: () => api(`/disclosures/${ticker}/compare?section=${section}&form=${form}${prior ? `&prior=${prior}` : ""}`),
    staleTime: Infinity,
    retry: false,
  });
  const d = q.data;

  const changes = useMemo(() => (d?.changes ?? []).filter((c: any) =>
    (kind === "material" ? c.kind !== "routine" : c.kind === kind) && (!category || c.categories.includes(category))), [d, kind, category]);
  const cats = useMemo(() => Object.entries(d?.by_category ?? {})
    .map(([k, v]: any) => ({ k, n: v.new + v.removed + v.modified }))
    .sort((a, b) => b.n - a.n), [d]);

  return (
    <Card>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="h-section">What changed in its filings</h2>
          <p className="mt-1 max-w-3xl text-sm text-ink-3">
            Paragraph-by-paragraph comparison of two filings: what's new, what was removed, and what was rewritten, with
            both passages. Changes to figures and dates alone are separated out. Measured accuracy is on the Track record page.
          </p>
        </div>
        <div className="flex flex-wrap gap-2 text-sm">
          <select aria-label="Section" value={section} onChange={(e) => { setSection(e.target.value as Section); setShown(12); }}
            className="rounded-lg border border-line bg-raised px-2 py-1.5 text-ink">
            <option value="risk_factors">Risk factors</option><option value="mda">Management's discussion (MD&A)</option>
          </select>
          <select aria-label="Filing type" value={form} onChange={(e) => { setForm(e.target.value as Form); setPrior(""); setShown(12); }}
            className="rounded-lg border border-line bg-raised px-2 py-1.5 text-ink">
            <option value="10-K">Annual (10-K)</option><option value="10-Q">Quarterly (10-Q)</option>
          </select>
          <select aria-label="Compare with" value={prior} onChange={(e) => { setPrior(e.target.value); setShown(12); }}
            className="rounded-lg border border-line bg-raised px-2 py-1.5 text-ink">
            <option value="">vs previous {form}</option>
            {(filings.data ?? []).slice(2).map((f: any) => (
              <option key={f.accession_number} value={f.accession_number}>vs {form} filed {shortDate(f.filing_date)}</option>))}
          </select>
        </div>
      </div>

      {q.isLoading ? (
        <div className="mt-5 flex items-center gap-2 text-sm text-ink-3"><Loader2 size={15} className="animate-spin" />Comparing filings (a few seconds the first time)…</div>
      ) : q.error ? (
        <div className="mt-5"><ErrorNote error={q.error} /></div>
      ) : d && (
        <>
          <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-ink-3">
            <a className="link inline-flex items-center gap-1" href={d.prior.url} target="_blank" rel="noreferrer">{form} filed {shortDate(d.prior.filing_date)} <ExternalLink size={12} /></a>
            <span>→</span>
            <a className="link inline-flex items-center gap-1" href={d.current.url} target="_blank" rel="noreferrer">{form} filed {shortDate(d.current.filing_date)} <ExternalLink size={12} /></a>
            {current && d.current.accession_number !== current && <Badge tone="warn">not the latest filing</Badge>}
          </div>
          <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-5">
            {[["New", d.counts.new], ["Removed", d.counts.removed], ["Changed", d.counts.modified],
              ["Figures only", d.counts.routine], ["Unchanged", d.counts.unchanged]].map(([l, n]) => (
              <div key={l as string} className="rounded-xl border border-line bg-raised/40 px-3 py-2.5">
                <div className="text-xs text-ink-3">{l}</div><div className="text-lg font-semibold tabular">{n as number}</div>
              </div>))}
          </div>

          <div className="mt-5">
            <Tabs<Kind> value={kind} onChange={(k) => { setKind(k); setShown(12); }} tabs={[
              { id: "material", label: "All real changes", count: d.counts.new + d.counts.removed + d.counts.modified },
              { id: "new", label: "New", count: d.counts.new }, { id: "removed", label: "Removed", count: d.counts.removed },
              { id: "modified", label: "Changed", count: d.counts.modified }, { id: "routine", label: "Figures only", count: d.counts.routine }]} />
          </div>
          {cats.length > 0 && (
            <div className="-mt-2 mb-4 flex flex-wrap gap-1.5">
              <button onClick={() => setCategory(null)} className={clsx("pill border", !category ? "border-accent/40 bg-accent-soft text-ink" : "border-line text-ink-3 hover:text-ink")}>All topics</button>
              {cats.map(({ k, n }) => (
                <button key={k} onClick={() => setCategory(category === k ? null : k)}
                  className={clsx("pill border", category === k ? "border-accent/40 bg-accent-soft text-ink" : "border-line text-ink-3 hover:text-ink")}>
                  {k} <span className="tabular">{n}</span>
                </button>))}
            </div>
          )}

          <div className="space-y-3">
            {changes.slice(0, shown).map((c: any, i: number) => (
              <div key={i} className="rounded-xl border border-line p-4">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={KIND_TONE[c.kind]}>{KIND_LABEL[c.kind]}</Badge>
                  {c.kind === "modified" && <span className="text-xs text-ink-3">{Math.round(c.changed_share * 100)}% of words changed</span>}
                  {c.categories.slice(0, 4).map((k: string) => <span key={k} className="text-xs text-ink-3">· {k}</span>)}
                </div>
                {c.heading && <div className="mt-2 text-sm font-medium text-ink">{c.heading}</div>}
                <div className="mt-2">
                  {c.kind === "modified" || c.kind === "routine" ? <Diff segments={c.segments} />
                    : <p className={clsx("text-sm leading-relaxed", c.kind === "removed" ? "text-ink-3 line-through decoration-bad/50" : "text-ink-2")}>{c.new ?? c.old}</p>}
                </div>
                {(c.kind === "modified" || c.kind === "routine") && (
                  <details className="mt-2 text-xs text-ink-3"><summary className="cursor-pointer">Show both versions in full</summary>
                    <div className="mt-2 grid gap-3 md:grid-cols-2">
                      <div><div className="eyebrow mb-1">Before ({shortDate(d.prior.filing_date)})</div><p className="leading-relaxed text-ink-2">{c.old}</p></div>
                      <div><div className="eyebrow mb-1">After ({shortDate(d.current.filing_date)})</div><p className="leading-relaxed text-ink-2">{c.new}</p></div>
                    </div>
                  </details>)}
              </div>))}
            {!changes.length && <p className="text-sm text-ink-3">No changes of this kind.</p>}
            {changes.length > shown && <button className="btn-ghost" onClick={() => setShown(shown + 20)}>Show more ({changes.length - shown} left)</button>}
          </div>
        </>
      )}
    </Card>
  );
}
