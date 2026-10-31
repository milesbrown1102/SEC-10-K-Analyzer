import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, Building2, ExternalLink, Landmark, Loader2, Plus, User, X } from "lucide-react";
import clsx from "clsx";
import { api, post } from "../lib/api";
import { ago, pct, price, titleCase } from "../lib/format";
import { Badge, Card, Delta, Empty, PageHeader, Skeleton, Tabs } from "../components/ui";

type Filter = "important" | "all";
const TONE: Record<string, "good" | "warn" | "bad" | "neutral"> = { good: "good", warn: "warn", bad: "bad", neutral: "neutral" };

const formLabel = (f: string) => (/^\d/.test(f) && f.length <= 3 ? `Form ${f}` : f);

/** When the SEC published it — not when Milestone noticed, which can be much later after downtime. */
function filedWhen(a: any): string {
  if (!a.filed_at) return "Filed date unknown";
  const d = new Date(a.filed_at);
  const s = (Date.now() - d.getTime()) / 1000;
  if (s < 86400) return `Filed ${ago(d.getTime() / 1000)}`;
  return `Filed ${d.toLocaleDateString(undefined, { month: "short", day: "numeric" })}, ${d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })}`;
}

function latency(a: any): string | null {
  if (!a.filed_at || a.filed_at.length <= 10) return null;
  const s = a.detected_at - new Date(a.filed_at).getTime() / 1000;
  if (s < 0 || s > 6 * 3600) return null;
  return s < 90 ? `caught ${Math.max(1, Math.round(s))}s after publication` : `caught ${Math.round(s / 60)} min after publication`;
}

export default function Alerts() {
  const { id } = useParams();
  const nav = useNavigate();
  const qc = useQueryClient();
  const [filter, setFilter] = useState<Filter>("important");
  const list = useQuery({ queryKey: ["alerts"], queryFn: () => api("/alerts?limit=150"), refetchInterval: 30_000 });
  const status = useQuery({ queryKey: ["alert-status"], queryFn: () => api("/alerts/status"), refetchInterval: 30_000 });
  const read = useMutation({
    mutationFn: (alertId?: number) => post("/alerts/read", { id: alertId ?? null }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["alerts"] }); qc.invalidateQueries({ queryKey: ["unread"] }); },
  });

  const all = list.data ?? [];
  const rows = all.filter((a: any) => filter === "all" || a.importance === "high" || a.importance === "medium" || a.status === "analyzing");
  const selected = id ? all.find((a: any) => String(a.id) === id) : rows[0];
  useEffect(() => { if (id && selected && !selected.is_read) read.mutate(selected.id); /* eslint-disable-next-line */ }, [id, selected?.id]);

  const s = status.data;
  return (
    <div>
      <PageHeader eyebrow="Alerts" title="When they file, you know"
        subtitle="Milestone checks SEC filings all day for everyone you follow, and reads every company's 8-Ks for deals naming them. Each match gets an instant brief."
        right={s && (
          <div className="flex items-center gap-2 text-sm text-ink-3">
            <span className={clsx("h-2 w-2 rounded-full", s.running && !s.last_error ? "bg-good" : "bg-bad")} />
            {s.running && !s.last_error ? <>Live · checked {ago(s.last_poll)} · following {s.follows}</> : "Monitor problem: " + (s.last_error ?? "not running")}
          </div>)} />

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)]">
        <div>
          <div className="flex items-center justify-between gap-3">
            <Tabs<Filter> value={filter} onChange={setFilter} tabs={[{ id: "important", label: "Important" }, { id: "all", label: "Everything" }]} />
            <button className="link mb-5 text-sm" onClick={() => read.mutate(undefined)}>Mark all read</button>
          </div>
          {list.isLoading ? <Skeleton className="h-64" /> : rows.length === 0 ? (
            <Empty title="Nothing yet">New filings appear here as they're published. SEC accepts filings on weekdays, mostly 6am to 10pm Eastern.</Empty>
          ) : (
            <Card pad={false} className="max-h-[76vh] overflow-y-auto">
              {rows.map((a: any) => (
                <Link key={a.id} to={`/alerts/${a.id}`}
                  className={clsx("block border-b border-line px-4 py-3.5 transition-colors", selected?.id === a.id ? "bg-raised" : "hover:bg-raised/50")}>
                  <div className="flex items-start gap-2.5">
                    <span className={clsx("mt-1.5 h-2 w-2 shrink-0 rounded-full", a.is_read ? "bg-transparent" : "bg-accent")} aria-label={a.is_read ? undefined : "unread"} />
                    <div className="min-w-0 flex-1">
                      <div className="text-sm font-medium leading-snug text-ink">{a.headline ?? `${a.follow_name} filed a ${a.form}`}</div>
                      <div className="mt-1.5 flex flex-wrap items-center gap-2 text-xs text-ink-3">
                        {a.status === "analyzing" ? <span className="inline-flex items-center gap-1"><Loader2 size={12} className="animate-spin" />Reading the filing…</span>
                          : a.brief?.verdict && <Badge tone={TONE[a.brief.verdict.tone]}>{a.brief.verdict.label}</Badge>}
                        <span>{formLabel(a.form)}</span><span>{filedWhen(a)}</span>
                      </div>
                    </div>
                  </div>
                </Link>
              ))}
            </Card>
          )}
        </div>

        <div className="space-y-6">
          {selected ? <Brief a={selected} /> : !list.isLoading && <Empty title="Select an alert">Its brief appears here.</Empty>}
          <Following onNavigate={() => nav("/alerts")} />
        </div>
      </div>
    </div>
  );
}

function Brief({ a }: { a: any }) {
  if (a.status === "analyzing" || !a.brief) return <Card><div className="flex items-center gap-2 text-sm text-ink-3"><Loader2 size={15} className="animate-spin" />Reading {a.follow_name}'s {a.form}…</div></Card>;
  const b = a.brief, v = b.verdict, lat = latency(a);
  return (
    <Card>
      <div className="flex flex-wrap items-center gap-2">
        {v && <Badge tone={TONE[v.tone]}>{v.label}</Badge>}
        <Badge>{formLabel(a.form)}</Badge>
        {a.match_type === "named_in_8k" && <Badge tone="accent">Found in {a.filer_name}'s filing</Badge>}
        <span className="text-xs text-ink-3">{filedWhen(a)} · {lat ?? `found by Milestone ${ago(a.detected_at)}`}</span>
      </div>
      <h2 className="mt-3 text-xl font-semibold leading-snug">{b.headline}</h2>
      {v?.why && <p className="mt-2 text-sm text-ink-3">{v.why}</p>}
      {b.takeaway && (
        <div className="mt-4 rounded-xl border border-accent/25 bg-accent-soft p-4 text-sm leading-relaxed">
          <div className="font-medium text-ink">What this means</div>
          <p className="mt-1 text-ink-2">{b.takeaway.meaning}</p>
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            <div><div className="eyebrow mb-1">If you own it</div><p className="text-ink-2">{b.takeaway.if_you_own}</p></div>
            <div><div className="eyebrow mb-1">If you're watching it</div><p className="text-ink-2">{b.takeaway.if_watching}</p></div>
          </div>
        </div>
      )}
      <ul className="mt-4 space-y-2">
        {b.points.map((p: string, i: number) => <li key={i} className="flex gap-2.5 text-sm leading-relaxed text-ink-2"><span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-accent" />{p}</li>)}
      </ul>
      {a.filing_url && <a href={a.filing_url} target="_blank" rel="noreferrer" className="link mt-4 inline-flex items-center gap-1 text-sm">Read the filing <ExternalLink size={13} /></a>}

      {b.research?.map((r: any) => (
        <div key={r.ticker} className="mt-5 rounded-xl border border-line bg-raised/40 p-4">
          <div className="flex flex-wrap items-center gap-3">
            <Link to={`/company/${r.ticker}`} className="text-lg font-semibold text-ink hover:text-accent">{r.ticker}</Link>
            <span className="text-sm text-ink-3">{titleCase(r.name)}</span>
            <span className="ml-auto text-sm tabular text-ink-2">Score {r.score}/100</span>
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-3 text-sm text-ink-3">
            <span>At alert {price(r.price_at_alert)}</span>
            {r.since_alert_pct != null && <span className="inline-flex items-center gap-1.5">since <Delta value={r.since_alert_pct} /></span>}
            <span>1 yr {pct(r.return_1y_pct, 0)}</span>
          </div>
          {r.does && <p className="mt-3 text-sm leading-relaxed text-ink-2">{r.does}…</p>}
          <div className="mt-3 grid gap-4 sm:grid-cols-2">
            <div><div className="eyebrow mb-1.5">For</div><ul className="space-y-1.5 text-sm text-ink-2">{r.case_for.map((x: string, i: number) => <li key={i}>{x}</li>)}{!r.case_for.length && <li className="text-ink-3">Nothing found.</li>}</ul></div>
            <div><div className="eyebrow mb-1.5">Against</div><ul className="space-y-1.5 text-sm text-ink-2">{r.case_against.map((x: string, i: number) => <li key={i}>{x}</li>)}{!r.case_against.length && <li className="text-ink-3">Nothing found.</li>}</ul></div>
          </div>
        </div>
      ))}
      <p className="mt-4 text-xs text-ink-3">Generated by rules from the filing and market data. A prompt to research, not a recommendation.</p>
    </Card>
  );
}

const KIND_ICON: Record<string, any> = { company: Building2, fund: Landmark, person: User };

function Following({ onNavigate }: { onNavigate: () => void }) {
  const qc = useQueryClient();
  const [q, setQ] = useState("");
  const [term, setTerm] = useState("");
  useEffect(() => { const t = setTimeout(() => setTerm(q.trim()), 350); return () => clearTimeout(t); }, [q]);
  const follows = useQuery({ queryKey: ["follows"], queryFn: () => api("/follows") });
  const results = useQuery({ queryKey: ["follow-search", term], queryFn: () => api(`/follows/search?q=${encodeURIComponent(term)}`), enabled: term.length >= 2, staleTime: 600_000 });
  const add = useMutation({ mutationFn: (r: any) => post("/follows", r), onSuccess: () => { qc.invalidateQueries({ queryKey: ["follows"] }); setQ(""); onNavigate(); } });
  const remove = useMutation({ mutationFn: (cik: string) => api(`/follows/${cik}`, { method: "DELETE" }), onSuccess: () => qc.invalidateQueries({ queryKey: ["follows"] }) });
  const followed = new Set((follows.data ?? []).map((f: any) => f.cik));
  return (
    <Card>
      <h2 className="h-section flex items-center gap-2"><Bell size={16} /> Following</h2>
      <p className="mt-1 text-sm text-ink-3">Any company, fund or person who files with the SEC: executives, directors and big shareholders.</p>
      <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Add someone: Elon Musk, Michael Burry, TSLA…" aria-label="Search people and companies to follow"
        className="mt-3 h-10 w-full rounded-xl border border-line bg-raised/40 px-3 text-sm text-ink outline-none placeholder:text-ink-3 focus:border-accent/60" />
      {term.length >= 2 && (
        <div className="mt-2 rounded-xl border border-line">
          {results.isLoading ? <div className="p-3 text-sm text-ink-3">Searching SEC filers…</div>
            : !results.data?.length ? <div className="p-3 text-sm text-ink-3">No SEC filer found. Note that members of Congress report trades under a different law and don't file with the SEC.</div>
            : results.data.map((r: any) => {
              const Icon = KIND_ICON[r.kind];
              return (
                <div key={r.cik} className="flex items-center gap-3 border-b border-line px-3 py-2 last:border-0">
                  <Icon size={15} className="text-ink-3" />
                  <div className="min-w-0 flex-1"><div className="truncate text-sm text-ink">{titleCase(r.name)}</div><div className="text-xs text-ink-3">{r.kind} · {r.detail}</div></div>
                  {followed.has(r.cik) ? <span className="text-xs text-ink-3">Following</span>
                    : <button className="btn-ghost px-2.5 py-1 text-xs" disabled={add.isPending} onClick={() => add.mutate(r)}><Plus size={13} />Follow</button>}
                </div>);
            })}
        </div>)}
      <div className="mt-4 flex flex-wrap gap-2">
        {(follows.data ?? []).map((f: any) => {
          const Icon = KIND_ICON[f.kind] ?? Building2;
          return (
            <span key={f.cik} className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-raised/40 py-1 pl-2 pr-1 text-xs text-ink-2">
              <Icon size={12} className="text-ink-3" />{titleCase(f.name)}
              <button onClick={() => remove.mutate(f.cik)} aria-label={`Stop following ${f.name}`} className="rounded p-0.5 text-ink-3 hover:text-ink"><X size={12} /></button>
            </span>);
        })}
      </div>
    </Card>
  );
}
