import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import { Card, TD, TH, Verdict } from "@/components/Card";
import { TableRowsSkeleton } from "@/components/Loading";
import { PageShell } from "@/components/PageShell";
import { Pager } from "@/components/Pager";
import { RefreshButton } from "@/components/RefreshButton";
import { ScrollTable, STICKY_HEAD } from "@/components/ScrollTable";
import { SearchInput } from "@/components/SearchInput";
import { Field, LAYOUT, TABLE, TableEditor, type Row } from "@/components/settings/DocForm";
import { visible, type FieldMeta } from "@/components/settings/FieldInput";
import { useToast } from "@/components/Toast";
import { ToolbarButton } from "@/components/ToolbarButton";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { call, isError } from "@/lib/frappe";
import { useLive } from "@/lib/realtime";
import { cn } from "@/lib/utils";
import { when } from "@/lib/when";

const M = "upande_security.api.records";
const PAGE = 50;

interface Register { doctype: string; group: string; read_only: boolean; can_create: boolean; count: number }
interface ListPage { columns: FieldMeta[]; rows: Row[]; total: number; start: number; read_only: boolean; can_create: boolean }
interface Form {
  doctype: string; name: string | null; title: string | null; fields: FieldMeta[]; children: Record<string, FieldMeta[]>;
  values: Record<string, unknown>; modified: string | null; can_write: boolean; can_delete: boolean;
}

const TABS_KEY = "sd-records-doctype";

function cell(c: FieldMeta, v: unknown) {
  if (c.fieldtype === "Check") return <Verdict ok={!!Number(v)}>{Number(v) ? "Yes" : "No"}</Verdict>;
  if (v === null || v === undefined || v === "") return <span className="text-[var(--sd-quiet)]">—</span>;
  if (c.fieldtype === "Datetime") return <span className="tabular-nums">{when(String(v))}</span>;
  return String(v);
}

/**
 * Setup records: the reference data behind the gate, patrol and incident
 * pages (categories, zones, routes, emergency contacts, assets...), each drawn
 * from its own doctype, so none of it needs Desk.
 */
export function Records() {
  const toast = useToast();
  const [regs, setRegs] = useState<Register[] | null>(null);
  const [doctype, setDoctype] = useState<string>(() => {
    try { return localStorage.getItem(TABS_KEY) || ""; } catch { return ""; }
  });
  const [search, setSearch] = useState("");
  const [debounced, setDebounced] = useState("");
  const [start, setStart] = useState(0);
  const [page, setPage] = useState<ListPage | null>(null);
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState<{ name: string | null } | null>(null);

  useEffect(() => {
    void (async () => {
      const r = await call<{ registers: Register[] }>(`${M}.registers`);
      if (isError(r)) return void toast(r.error, "error");
      setRegs(r.registers);
      setDoctype((cur) => (r.registers.some((x) => x.doctype === cur) ? cur : r.registers[0]?.doctype || ""));
    })();
  }, [toast]);
  useEffect(() => {
    try { if (doctype) localStorage.setItem(TABS_KEY, doctype); } catch { /* private mode */ }
  }, [doctype]);
  useEffect(() => {
    const t = window.setTimeout(() => setDebounced(search.trim()), 300);
    return () => window.clearTimeout(t);
  }, [search]);
  useEffect(() => setStart(0), [doctype, debounced]);

  const load = useCallback(async () => {
    if (!doctype) return;
    setLoading(true);
    const r = await call<ListPage>(`${M}.register_list`, { doctype, search: debounced || undefined, start, page_length: PAGE });
    setLoading(false);
    if (isError(r)) return void toast(r.error, "error");
    setPage(r);
  }, [doctype, debounced, start, toast]);
  useEffect(() => {
    setPage(null);
    void load();
  }, [load]);
  useLive(doctype ? [doctype] : [], () => void load());

  const groups = useMemo(() => {
    const g: Record<string, Register[]> = {};
    for (const r of regs ?? []) (g[r.group] ??= []).push(r);
    return Object.entries(g);
  }, [regs]);
  const cols = page?.columns ?? [];

  return (
    <PageShell
      title="Setup records"
      eyebrow="Admin"
      actions={
        <>
          <SearchInput value={search} onChange={setSearch} placeholder={`Search ${doctype || "records"}`} aria-label="Search records" />
          <RefreshButton onClick={() => void load()} loading={loading} label="Refresh records" />
          {page?.can_create && <ToolbarButton onClick={() => setOpen({ name: null })}><Plus className="h-4 w-4" /> Add</ToolbarButton>}
        </>
      }
      description="The reference data the gate, patrol and incident pages use. Saves go through the same checks as Desk."
    >
      <div className="grid gap-6 lg:grid-cols-[14rem_1fr]">
        <nav aria-label="Record types" className="flex flex-col gap-3 text-[13px]">
          {!regs ? <p className="text-[var(--sd-muted)]">Loading…</p> : groups.map(([g, list]) => (
            <div key={g}>
              <div className="px-2.5 pb-1 text-[11px] font-semibold uppercase tracking-wide text-[var(--sd-quiet)]">{g}</div>
              <ul className="flex flex-col gap-0.5">
                {list.map((r) => (
                  <li key={r.doctype}>
                    <button type="button" onClick={() => setDoctype(r.doctype)} aria-current={r.doctype === doctype}
                      className={cn("flex w-full items-center justify-between rounded-md px-2.5 py-1.5 text-left",
                        r.doctype === doctype ? "bg-[var(--sd-ink)] text-white" : "text-[var(--sd-muted)] hover:bg-[var(--sd-line-soft)] hover:text-[var(--sd-ink)]")}>
                      <span>{r.doctype}{r.read_only && <span className="ml-1 text-[11px] opacity-70">(log)</span>}</span>
                      <span className="text-[11px] tabular-nums opacity-70">{r.count}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </nav>

        <Card className="min-w-0">
          <ScrollTable tall>
            <table className="w-full text-[13px]">
              <thead className={STICKY_HEAD}><tr>{cols.map((c) => <th key={c.fieldname} className={TH}>{c.label || c.fieldname}</th>)}<th className={TH}>Changed</th></tr></thead>
              <tbody>
                {!page ? <TableRowsSkeleton cols={4} rows={6} /> : page.rows.length === 0 ? (
                  <tr><td colSpan={cols.length + 1} className="px-4 py-10 text-center text-[var(--sd-muted)]">{debounced ? "Nothing matches." : "None yet."}</td></tr>
                ) : page.rows.map((r) => (
                  <tr key={String(r.name)} onClick={() => setOpen({ name: String(r.name) })}
                    className={cn("cursor-pointer border-t border-[var(--sd-line-soft)] hover:bg-[var(--sd-line-soft)]/40", loading && "opacity-60")}>
                    {cols.map((c, i) => (
                      <td key={c.fieldname} className={cn(TD, i === 0 && "font-medium")}>{cell(c, r[c.fieldname])}{i === 0 && r[c.fieldname] !== r.name && <div className="text-[12px] font-normal text-[var(--sd-quiet)]">{String(r.name)}</div>}</td>
                    ))}
                    <td className={`${TD} tabular-nums text-[var(--sd-quiet)]`}>{when(String(r.modified))}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </ScrollTable>
          <Pager start={start} total={page?.total ?? 0} page={PAGE} loading={loading} onChange={setStart} />
        </Card>
      </div>
      {open && doctype && <RecordDialog doctype={doctype} name={open.name} onClose={() => setOpen(null)} onSaved={() => void load()} />}
    </PageShell>
  );
}

const same = (a: unknown, b: unknown) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

/** Open, add, change or delete one record, every field the doctype has. */
function RecordDialog({ doctype, name, onClose, onSaved }: { doctype: string; name: string | null; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const [form, setForm] = useState<Form | null>(null);
  const [values, setValues] = useState<Record<string, unknown>>({});
  const [busy, setBusy] = useState(false);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;

  useEffect(() => {
    void (async () => {
      const r = await call<Form>(`${M}.register_form`, { doctype, name: name || undefined });
      if (isError(r)) {
        toast(r.error, "error");
        return closeRef.current();
      }
      setForm(r);
      setValues(structuredClone(r.values));
    })();
  }, [doctype, name, toast]);

  const fields = useMemo(() => (form?.fields ?? []).filter((f) => !LAYOUT.has(f.fieldtype) && f.fieldtype !== "HTML" && f.fieldtype !== "Button"), [form]);
  const changed = form ? Object.keys(values).filter((k) => !same(values[k], form.values[k])) : [];
  const can = !!form?.can_write;
  const set = (k: string, v: unknown) => setValues((cur) => ({ ...cur, [k]: v }));

  const save = async () => {
    if (!form) return;
    const missing = fields.filter((f) => f.reqd && visible(f, values) && !TABLE.has(f.fieldtype) && (values[f.fieldname] === null || values[f.fieldname] === undefined || values[f.fieldname] === ""));
    if (missing.length) return void toast(`Fill in ${missing.map((f) => f.label || f.fieldname).join(", ")}.`, "warn");
    setBusy(true);
    const payload = form.name ? Object.fromEntries(changed.map((k) => [k, values[k]])) : values;
    const r = await call<{ ok: true; name: string }>(`${M}.register_save`, { doctype, values: payload, name: form.name || undefined, modified: form.modified || undefined });
    setBusy(false);
    if (isError(r)) return void toast(r.error, "error");
    toast(form.name ? "Saved." : `${r.name} added.`, "ok");
    onSaved();
    onClose();
  };
  const remove = async () => {
    if (!form?.name || !window.confirm(`Delete ${form.title || form.name}? This cannot be undone.`)) return;
    setBusy(true);
    const r = await call<{ ok: true }>(`${M}.register_delete`, { doctype, name: form.name });
    setBusy(false);
    if (isError(r)) return void toast(r.error, "error");
    toast("Deleted.", "ok");
    onSaved();
    onClose();
  };

  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[90vh] max-w-2xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{form ? (form.name ? form.title || form.name : `New ${doctype}`) : "Loading…"}</DialogTitle>
          <DialogDescription>{doctype}{form && !can ? " · read only" : ""}</DialogDescription>
        </DialogHeader>
        {form && (
          <div className="grid gap-x-6 gap-y-4 md:grid-cols-2">
            {fields.filter((f) => visible(f, values)).map((f) =>
              TABLE.has(f.fieldtype) ? (
                <div key={f.fieldname} className="md:col-span-2">
                  <TableEditor df={f} cols={form.children[f.options || ""] ?? []} rows={(values[f.fieldname] as Row[]) ?? []}
                    onChange={(rows) => set(f.fieldname, rows)} disabled={!can} />
                </div>
              ) : (
                <Field key={f.fieldname} df={f} value={values[f.fieldname]} onChange={(v) => set(f.fieldname, v)}
                  disabled={!can || (!!form.name && !!f.read_only)} dirty={!!form.name && !same(values[f.fieldname], form.values[f.fieldname])} />
              ),
            )}
          </div>
        )}
        <div className="flex items-center justify-between gap-2 pt-2">
          <span>
            {form?.can_delete && <Button variant="outline" className="text-[var(--sd-data-red)]" disabled={busy} onClick={remove}><Trash2 className="mr-1 h-4 w-4" /> Delete</Button>}
          </span>
          <span className="flex gap-2">
            <Button variant="outline" onClick={onClose} disabled={busy}>{can ? "Cancel" : "Close"}</Button>
            {can && <Button onClick={save} disabled={busy || (!!form?.name && !changed.length)}>{busy ? "Saving…" : form?.name ? "Save" : "Add"}</Button>}
          </span>
        </div>
      </DialogContent>
    </Dialog>
  );
}
