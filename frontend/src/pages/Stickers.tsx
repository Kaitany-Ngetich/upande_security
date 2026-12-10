import { useCallback, useEffect, useState } from "react";
import { Plus, Printer } from "lucide-react";
import { EmployeePicker } from "@/components/EmployeePicker";
import { Card, TD, TH, Verdict } from "@/components/Card";
import { FeatureOff } from "@/components/FeatureOff";
import { TableRowsSkeleton } from "@/components/Loading";
import { PageShell } from "@/components/PageShell";
import { PrintSelectedButton, SelectAllTH, SelectTD, useSelection } from "@/components/PrintSelection";
import { Pager } from "@/components/Pager";
import { RefreshButton } from "@/components/RefreshButton";
import { ScrollTable, STICKY_HEAD } from "@/components/ScrollTable";
import { SearchInput } from "@/components/SearchInput";
import { useToast } from "@/components/Toast";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { isError } from "@/lib/frappe";
import {
  createSticker, setStickerStatus, stickerBoard,
  type Sticker, type StickerStatus,
} from "@/lib/registers-api";
import { useScope } from "@/lib/scope";
import { cn } from "@/lib/utils";
import { when } from "@/lib/when";
import { useLive } from "@/lib/realtime";

const PAGE = 50;
const printUrl = (name: string) =>
  `/printview?doctype=${encodeURIComponent("Staff Vehicle Sticker")}&name=${encodeURIComponent(name)}&format=${encodeURIComponent("Staff Vehicle Sticker Card")}&trigger_print=1`;

function Pill({ active, n, children, onClick }: { active: boolean; n?: number; children: React.ReactNode; onClick: () => void }) {
  return (
    <button
      role="tab" aria-selected={active} onClick={onClick}
      className={cn("flex h-9 items-center gap-2 rounded-full px-3.5 text-[13px] font-medium transition-colors",
        active ? "bg-[var(--sd-ink)] text-white" : "bg-[var(--sd-card)] text-[var(--sd-muted)] shadow-[var(--sd-shadow-1)] hover:text-[var(--sd-ink)]")}
    >
      {children}
      {n != null && <span className={cn("min-w-5 rounded-full px-1.5 text-center text-[11px] font-semibold tabular-nums", active ? "bg-white/20" : "bg-[var(--sd-line-soft)]")}>{n}</span>}
    </button>
  );
}

/** Staff vehicle stickers: every sticker issued, and issuing new ones. */
export function Stickers() {
  const toast = useToast();
  const { boot, scope } = useScope();
  const [tab, setTab] = useState<StickerStatus | "">("Active");
  const [search, setSearch] = useState("");
  const [debounced, setDebounced] = useState("");
  const [start, setStart] = useState(0);
  const [board, setBoard] = useState<Awaited<ReturnType<typeof stickerBoard>> | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [adding, setAdding] = useState(false);
  const sel = useSelection();

  useEffect(() => {
    const t = window.setTimeout(() => setDebounced(search.trim()), 300);
    return () => window.clearTimeout(t);
  }, [search]);
  useEffect(() => setStart(0), [tab, debounced, scope.company]);

  const load = useCallback(async () => {
    setLoading(true);
    const b = await stickerBoard({ company: scope.company || undefined, status: tab || undefined, search: debounced || undefined, start });
    setLoading(false);
    if (isError(b)) toast(b.error, "error");
    else setBoard(b);
  }, [tab, debounced, start, scope.company, toast]);
  useEffect(() => {
    void load();
  }, [load]);
  useLive(["Staff Vehicle Sticker"], () => void load());

  if (boot.features.feature_vehicle_stickers === false) return <FeatureOff title="Vehicle stickers" what="Staff vehicle stickers" />;

  const changeStatus = async (s: Sticker, status: StickerStatus) => {
    setBusy(s.name);
    const res = await setStickerStatus(s.name, status);
    setBusy("");
    if (isError(res)) return void toast(res.error, "error");
    toast(res.status === status ? `${s.plate_number}: ${status.toLowerCase()}.` : `${s.plate_number} is ${res.status}: a sticker with no holder cannot be active.`, res.status === status ? "ok" : "warn");
    void load();
  };

  const c = board && !isError(board) ? board.counts : null;
  const rows = board && !isError(board) ? board.rows : [];
  const manage = !!(board && !isError(board) && board.can_manage);

  return (
    <PageShell
      title="Vehicle stickers"
      eyebrow="Gate operations"
      tabs={
        <div role="tablist" aria-label="Stickers" className="flex flex-wrap gap-1.5">
          {(["Active", "Unassigned", "Suspended", "Lost"] as StickerStatus[]).map((s) => (
            <Pill key={s} active={tab === s} n={c?.[s]} onClick={() => setTab(s)}>{s}</Pill>
          ))}
          <Pill active={tab === ""} onClick={() => setTab("")}>All</Pill>
        </div>
      }
      actions={
        <>
          <SearchInput value={search} onChange={setSearch} placeholder="Name, staff ID, plate" aria-label="Search stickers" />
          <RefreshButton onClick={() => void load()} loading={loading} label="Refresh stickers" />
          <PrintSelectedButton sel={sel} doctype="Staff Vehicle Sticker" />
          {manage && <Button size="sm" onClick={() => setAdding(true)}><Plus className="h-4 w-4" /> Add sticker</Button>}
        </>
      }
      description="Add sticker issues the next number for the staff member's company; it scans at the gate straight away."
    >
      <Card>
          <ScrollTable tall>
            <table className="w-full text-[13px]">
              <thead className={STICKY_HEAD}><tr><SelectAllTH sel={sel} names={rows.map((r) => r.name)} /><th className={TH}>Sticker</th><th className={TH}>Holder</th><th className={TH}>Vehicle</th><th className={TH}>Status</th><th className={TH} /></tr></thead>
              <tbody>
                {loading && !board ? <TableRowsSkeleton cols={6} rows={5} /> : rows.length === 0 ? (
                  <tr><td colSpan={6} className="px-4 py-10 text-center text-[var(--sd-muted)]">No stickers here.</td></tr>
                ) : rows.map((s) => (
                  <tr key={s.name} className={cn("border-t border-[var(--sd-line-soft)]", loading && "opacity-60")}>
                  <SelectTD sel={sel} name={s.name} label={`sticker ${s.sticker_number}`} />
                    <td className={TD}><span className="font-semibold tabular-nums">#{s.sticker_number}</span><div className="text-[12px] text-[var(--sd-quiet)]">{s.company}</div></td>
                    <td className={TD}>{s.employee_name || <span className="text-[var(--sd-quiet)]">Nobody</span>}{s.employee && <div className="text-[12px] text-[var(--sd-quiet)]">{s.employee}</div>}</td>
                    <td className={TD}>{s.plate_number}<div className="text-[12px] text-[var(--sd-quiet)]">{[s.vehicle_type, s.color].filter(Boolean).join(" · ")}</div></td>
                    <td className={TD}><Verdict ok={s.status === "Active" ? true : s.status === "Unassigned" ? null : false}>{s.status}</Verdict></td>
                    <td className={`${TD} text-right`}>
                      <span className="flex flex-wrap justify-end gap-1.5">
                        <a href={printUrl(s.name)} target="_blank" rel="noreferrer" className="inline-flex h-8 items-center gap-1 rounded-md border border-[var(--sd-line)] px-2.5 text-[12px] hover:bg-[var(--sd-line-soft)]"><Printer className="h-3.5 w-3.5" /> Print</a>
                        {manage && s.status === "Active" && <Button size="sm" variant="outline" disabled={!!busy} onClick={() => changeStatus(s, "Suspended")}>Suspend</Button>}
                        {manage && s.status !== "Lost" && <Button size="sm" variant="outline" disabled={!!busy} onClick={() => changeStatus(s, "Lost")}>Lost</Button>}
                        {manage && (s.status === "Suspended" || s.status === "Lost") && <Button size="sm" variant="outline" disabled={!!busy} onClick={() => changeStatus(s, "Active")}>Reactivate</Button>}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </ScrollTable>
          <Pager start={start} total={board && !isError(board) ? board.total : 0} page={PAGE} loading={loading} onChange={setStart} />
      </Card>
      <AddStickerDialog open={adding} onClose={() => setAdding(false)} onDone={() => { setTab("Active"); void load(); }} />
    </PageShell>
  );
}

/** Issue a sticker straight to a staff member. */
function AddStickerDialog({ open, onClose, onDone }: { open: boolean; onClose: () => void; onDone: () => void }) {
  const toast = useToast();
  const [employee, setEmployee] = useState("");
  const [employeeName, setEmployeeName] = useState("");
  const [type, setType] = useState<"Vehicle" | "Motorcycle">("Vehicle");
  const [plate, setPlate] = useState("");
  const [color, setColor] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!open) return;
    setEmployee(""); setEmployeeName(""); setType("Vehicle"); setPlate(""); setColor("");
  }, [open]);
  const go = async () => {
    if (!employee) return void toast("Choose the staff member.", "warn");
    if (!plate.trim()) return void toast("Type the plate number.", "warn");
    setBusy(true);
    const r = await createSticker({ employee, vehicle_type: type, plate_number: plate.trim(), color: color.trim() || undefined });
    setBusy(false);
    if (isError(r)) return void toast(r.error, "error");
    toast(`Sticker #${r.sticker_number} (${r.company}) issued to ${r.employee_name}.`, "ok", { hint: "Print it from the list." });
    window.open(printUrl(r.name), "_blank", "noopener");
    onClose();
    onDone();
  };
  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>Add a vehicle sticker</DialogTitle>
          <DialogDescription>Gets the next sticker number for the staff member's company and is active at the gate straight away.</DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-3">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="as-emp">Staff member</Label>
            <EmployeePicker id="as-emp" value={employee} onChange={(id, label) => { setEmployee(id); setEmployeeName(label); }} placeholder="Name or staff ID" />
            {employeeName && <span className="text-[12px] text-[var(--sd-quiet)]">{employeeName}</span>}
          </div>
          <div className="flex flex-col gap-1.5">
            <Label>Type</Label>
            <div className="flex gap-1.5">
              {(["Vehicle", "Motorcycle"] as const).map((t) => (
                <Button key={t} type="button" size="sm" variant={type === t ? "default" : "outline"} onClick={() => setType(t)}>{t}</Button>
              ))}
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div className="flex flex-col gap-1.5"><Label htmlFor="as-plate">Plate number</Label><Input id="as-plate" value={plate} onChange={(e) => setPlate(e.target.value.toUpperCase())} placeholder="KDA 123A" /></div>
            <div className="flex flex-col gap-1.5"><Label htmlFor="as-color">Colour</Label><Input id="as-color" value={color} onChange={(e) => setColor(e.target.value)} placeholder="Optional" /></div>
          </div>
        </div>
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={onClose} disabled={busy}>Cancel</Button>
          <Button onClick={go} disabled={busy}>{busy ? "Issuing…" : "Issue sticker"}</Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
