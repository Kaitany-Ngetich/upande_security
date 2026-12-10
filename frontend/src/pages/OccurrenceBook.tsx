import { useCallback, useEffect, useMemo, useState } from "react";
import { Card, TD, TH, Verdict } from "@/components/Card";
import { DatePicker } from "@/components/DatePicker";
import { FeatureOff } from "@/components/FeatureOff";
import { FilterSelect } from "@/components/FilterSelect";
import { TableRowsSkeleton } from "@/components/Loading";
import { PageShell } from "@/components/PageShell";
import { PillTabs } from "@/components/PillTabs";
import { RefreshButton } from "@/components/RefreshButton";
import { ScopePicker } from "@/components/ScopePicker";
import { ScrollTable, STICKY_HEAD } from "@/components/ScrollTable";
import { SearchInput } from "@/components/SearchInput";
import { useToast } from "@/components/Toast";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { call, isError } from "@/lib/frappe";
import { useLive } from "@/lib/realtime";
import { useScope, useTerms } from "@/lib/scope";
import { cn, todayISO } from "@/lib/utils";
import { when } from "@/lib/when";

const M = "upande_security.api.occurrence_book";

interface Entry {
  name: string; ob_number: number; entry_time: string; category: string; details: string; farm: string; post: string;
  guard_name: string; photo: string; incident: string; correction_of: string; handover: string;
}
interface Handover {
  name: string; status: "Pending" | "Accepted" | "Disputed" | "Cancelled"; farm: string; post: string;
  handed_over_at: string | null; responded_at: string | null; outgoing_name: string; incoming_name: string;
  notes: string; summary: string; response_note: string; reviewed_by: string; reviewed_at: string | null; review_note: string;
  items?: { item: string; expected_qty: number; qty: number; condition: string; received: boolean; remark: string }[];
  shift_start?: string | null; shift_end?: string | null;
}

const TONE: Record<string, boolean | null> = { Accepted: true, Pending: null, Disputed: false, Cancelled: null };

/** The Occurrence Book guards keep at their posts, and the handovers at shift change. */
export function OccurrenceBook() {
  const { boot } = useScope();
  const [tab, setTab] = useState<"book" | "handovers">("book");
  if (boot.features.feature_occurrence_book === false) return <FeatureOff title="Occurrence Book" what="The Occurrence Book" />;
  return tab === "book" ? <Book tab={tab} setTab={setTab} /> : <Handovers tab={tab} setTab={setTab} />;
}

function Tabs({ tab, setTab }: { tab: string; setTab: (t: "book" | "handovers") => void }) {
  return (
    <PillTabs label="Occurrence Book" value={tab} onChange={(k) => setTab(k as "book" | "handovers")}
      tabs={[{ key: "book", label: "Book" }, { key: "handovers", label: "Handovers" }]} />
  );
}

function Book({ tab, setTab }: { tab: string; setTab: (t: "book" | "handovers") => void }) {
  const T = useTerms();
  const toast = useToast();
  const { scope, farmsInScope } = useScope();
  const [date, setDate] = useState(todayISO());
  const [category, setCategory] = useState("");
  const [search, setSearch] = useState("");
  const [data, setData] = useState<{ entries: Entry[]; categories?: string[] } | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    const r = await call<{ entries: Entry[]; categories?: string[] }>(`${M}.list_entries`, { farm: scope.farm || undefined, date, limit: 500 });
    setLoading(false);
    if (isError(r)) return void toast(r.error, "error");
    setData(r);
  }, [scope.farm, date, toast]);
  useEffect(() => {
    void load();
  }, [load]);
  useLive(["Occurrence Book Entry"], () => void load());

  const rows = useMemo(() => {
    const q = search.trim().toLowerCase();
    return (data?.entries ?? []).filter((e) =>
      (scope.farm || !scope.company || farmsInScope.includes(e.farm)) &&
      (!category || e.category === category) &&
      (!q || `${e.details} ${e.guard_name} ${e.post} ${e.ob_number}`.toLowerCase().includes(q)));
  }, [data, scope, farmsInScope, category, search]);
  const cats = useMemo(() => [...new Set([...(data?.categories ?? []), "Handover", "Takeover", "Correction"])], [data]);

  return (
    <PageShell
      title="Occurrence Book"
      eyebrow="Security"
      tabs={<Tabs tab={tab} setTab={setTab} />}
      actions={
        <>
          <ScopePicker />
          <DatePicker value={date} onChange={setDate} max={todayISO()} aria-label="Day" />
          <FilterSelect label="Category" value={category} onChange={setCategory} options={cats} allLabel="All entries" />
          <SearchInput value={search} onChange={setSearch} placeholder="What happened, who, OB number" aria-label="Search the book" />
          <RefreshButton onClick={() => void load()} loading={loading} label="Refresh the book" />
        </>
      }
      description="Guards write entries from the app at their post; an entry is never changed afterwards - a mistake is put right by a correction entry."
    >
      <Card>
        <ScrollTable tall>
          <table className="w-full text-[13px]">
            <thead className={STICKY_HEAD}><tr><th className={TH}>OB no.</th><th className={TH}>Time</th><th className={TH}>{T.Site} / post</th><th className={TH}>Category</th><th className={TH}>What happened</th><th className={TH}>Guard</th></tr></thead>
            <tbody>
              {!data ? <TableRowsSkeleton cols={6} rows={6} /> : rows.length === 0 ? (
                <tr><td colSpan={6} className="px-4 py-10 text-center text-[var(--sd-muted)]">No entries for this day.</td></tr>
              ) : rows.map((e) => (
                <tr key={e.name} className={cn("border-t border-[var(--sd-line-soft)] align-top", loading && "opacity-60")}>
                  <td className={`${TD} font-semibold tabular-nums`}>{e.ob_number}</td>
                  <td className={`${TD} tabular-nums`}>{when(e.entry_time)}</td>
                  <td className={TD}>{e.farm}{e.post && <div className="text-[12px] text-[var(--sd-quiet)]">{e.post}</div>}</td>
                  <td className={TD}><span className={cn("rounded-full px-2 py-0.5 text-[12px]", e.category === "Correction" ? "bg-[var(--sd-data-red)]/10 text-[var(--sd-data-red)]" : "bg-[var(--sd-line-soft)]")}>{e.category}</span></td>
                  <td className={`${TD} max-w-[36rem] whitespace-pre-wrap`}>
                    {e.details}
                    <div className="mt-1 flex flex-wrap gap-3 text-[12px] text-[var(--sd-quiet)]">
                      {e.correction_of && <span>Corrects {e.correction_of}</span>}
                      {e.incident && <span>Incident {e.incident}</span>}
                      {e.handover && <span>Handover {e.handover}</span>}
                      {e.photo && <a href={e.photo} target="_blank" rel="noreferrer" className="text-[var(--sd-target)] underline">Photo</a>}
                    </div>
                  </td>
                  <td className={TD}>{e.guard_name}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </ScrollTable>
        <div className="h-2" />
      </Card>
    </PageShell>
  );
}

function Handovers({ tab, setTab }: { tab: string; setTab: (t: "book" | "handovers") => void }) {
  const T = useTerms();
  const toast = useToast();
  const { scope, farmsInScope } = useScope();
  const [date, setDate] = useState(todayISO());
  const [status, setStatus] = useState("");
  const [rows, setRows] = useState<Handover[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [open, setOpen] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    const r = await call<Handover[]>(`${M}.handover_board`, { farm: scope.farm || undefined, date, limit: 300 });
    setLoading(false);
    if (isError(r)) return void toast(r.error, "error");
    setRows(Array.isArray(r) ? r : []);
  }, [scope.farm, date, toast]);
  useEffect(() => {
    void load();
  }, [load]);
  useLive(["Shift Handover"], () => void load());

  const inScope = useMemo(() => (rows ?? []).filter((h) => scope.farm || !scope.company || farmsInScope.includes(h.farm)), [rows, scope, farmsInScope]);
  const count = (s: string) => inScope.filter((h) => h.status === s).length;
  const shown = inScope.filter((h) => !status || h.status === status);

  return (
    <PageShell
      title="Occurrence Book"
      eyebrow="Security"
      tabs={<Tabs tab={tab} setTab={setTab} />}
      actions={
        <>
          <ScopePicker />
          <DatePicker value={date} onChange={setDate} max={todayISO()} aria-label="Day" />
          <RefreshButton onClick={() => void load()} loading={loading} label="Refresh handovers" />
        </>
      }
      description="At shift change the outgoing guard hands the post over; the incoming guard accepts it or disputes it. Disputes come to you to settle."
    >
      <div className="mb-3">
        <PillTabs label="Handover status" value={status} onChange={setStatus} tabs={[
          { key: "Disputed", label: "Disputed", count: count("Disputed"), alert: true },
          { key: "Pending", label: "Waiting", count: count("Pending") },
          { key: "Accepted", label: "Accepted", count: count("Accepted") },
          { key: "", label: "All" },
        ]} />
      </div>
      <Card>
        <ScrollTable tall>
          <table className="w-full text-[13px]">
            <thead className={STICKY_HEAD}><tr><th className={TH}>Handed over</th><th className={TH}>{T.Site} / post</th><th className={TH}>From → to</th><th className={TH}>Status</th><th className={TH}>Note</th></tr></thead>
            <tbody>
              {!rows ? <TableRowsSkeleton cols={5} rows={5} /> : shown.length === 0 ? (
                <tr><td colSpan={5} className="px-4 py-10 text-center text-[var(--sd-muted)]">No handovers here.</td></tr>
              ) : shown.map((h) => (
                <tr key={h.name} onClick={() => setOpen(h.name)} className={cn("cursor-pointer border-t border-[var(--sd-line-soft)] align-top hover:bg-[var(--sd-line-soft)]/40", loading && "opacity-60")}>
                  <td className={`${TD} tabular-nums`}>{h.handed_over_at ? when(h.handed_over_at) : "—"}</td>
                  <td className={TD}>{h.farm}{h.post && <div className="text-[12px] text-[var(--sd-quiet)]">{h.post}</div>}</td>
                  <td className={TD}>{h.outgoing_name} → {h.incoming_name}</td>
                  <td className={TD}>
                    <Verdict ok={TONE[h.status] ?? null}>{h.status}</Verdict>
                    {h.status === "Disputed" && <div className="text-[12px] text-[var(--sd-quiet)]">{h.reviewed_at ? `Reviewed by ${h.reviewed_by}` : "Not reviewed yet"}</div>}
                  </td>
                  <td className={`${TD} max-w-[28rem]`}>{h.response_note || h.notes || <span className="text-[var(--sd-quiet)]">—</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </ScrollTable>
        <div className="h-2" />
      </Card>
      {open && <HandoverDialog name={open} onClose={() => setOpen(null)} onDone={() => void load()} />}
    </PageShell>
  );
}

function HandoverDialog({ name, onClose, onDone }: { name: string; onClose: () => void; onDone: () => void }) {
  const toast = useToast();
  const [h, setH] = useState<Handover | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    void (async () => {
      const r = await call<Handover>(`${M}.get_handover`, { name });
      if (isError(r)) return void toast(r.error, "error");
      setH(r);
    })();
  }, [name, toast]);
  const review = async () => {
    if (note.trim().length < 3) return void toast("Say how it was settled.", "warn");
    setBusy(true);
    const r = await call<Handover>(`${M}.review_handover`, { name, note: note.trim() });
    setBusy(false);
    if (isError(r)) return void toast(r.error, "error");
    toast("Review saved; both guards were told.", "ok");
    onDone();
    onClose();
  };
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[90vh] max-w-2xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{h ? `${h.outgoing_name} → ${h.incoming_name}` : "Loading…"}</DialogTitle>
          <DialogDescription>{h ? `${h.post || h.farm} · ${h.status}${h.handed_over_at ? ` · ${when(h.handed_over_at)}` : ""}` : ""}</DialogDescription>
        </DialogHeader>
        {h && (
          <div className="flex flex-col gap-4 text-[13px]">
            {h.items && h.items.length > 0 && (
              <div>
                <div className="mb-1 font-medium">Equipment</div>
                <table className="w-full">
                  <thead><tr><th className={TH}>Item</th><th className={TH}>Qty</th><th className={TH}>Condition</th><th className={TH}>Received</th></tr></thead>
                  <tbody>
                    {h.items.map((i) => (
                      <tr key={i.item} className="border-t border-[var(--sd-line-soft)]">
                        <td className={TD}>{i.item}{i.remark && <div className="text-[12px] text-[var(--sd-quiet)]">{i.remark}</div>}</td>
                        <td className={`${TD} tabular-nums`}>{i.qty}{i.expected_qty && i.qty !== i.expected_qty ? ` of ${i.expected_qty}` : ""}</td>
                        <td className={TD}>{i.condition || "—"}</td>
                        <td className={TD}>{h.status === "Pending" ? "—" : <Verdict ok={i.received}>{i.received ? "Yes" : "No"}</Verdict>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {h.summary && <div><div className="mb-1 font-medium">Shift summary</div><p className="whitespace-pre-wrap text-[var(--sd-muted)]">{h.summary}</p></div>}
            {h.notes && <div><div className="mb-1 font-medium">Outgoing guard's notes</div><p className="whitespace-pre-wrap">{h.notes}</p></div>}
            {h.response_note && <div><div className="mb-1 font-medium">Incoming guard</div><p className="whitespace-pre-wrap">{h.response_note}</p></div>}
            {h.review_note && <div><div className="mb-1 font-medium">Review · {h.reviewed_by}{h.reviewed_at ? `, ${when(h.reviewed_at)}` : ""}</div><p className="whitespace-pre-wrap">{h.review_note}</p></div>}
            {h.status === "Disputed" && !h.review_note && (
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="ho-review">How was it settled?</Label>
                <Textarea id="ho-review" rows={3} value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. Radio found in the guard hut; both guards briefed." />
              </div>
            )}
          </div>
        )}
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={onClose} disabled={busy}>Close</Button>
          {h?.status === "Disputed" && !h.review_note && <Button onClick={review} disabled={busy}>{busy ? "Saving…" : "Save review"}</Button>}
        </div>
      </DialogContent>
    </Dialog>
  );
}
