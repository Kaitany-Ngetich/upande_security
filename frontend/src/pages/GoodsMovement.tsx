import { useCallback, useEffect, useState } from "react";
import { Card, TD, TH, Verdict } from "@/components/Card";
import { ClearFiltersPill } from "@/components/ClearFiltersPill";
import { DateRangePicker } from "@/components/DateRangePicker";
import { FeatureOff } from "@/components/FeatureOff";
import { FilterSelect } from "@/components/FilterSelect";
import { GatePostPicker, PostLine } from "@/components/GatePostPicker";
import { TableRowsSkeleton } from "@/components/Loading";
import { LookupBox } from "@/components/LookupBox";
import { PageShell } from "@/components/PageShell";
import { Pager } from "@/components/Pager";
import { RefreshButton } from "@/components/RefreshButton";
import { ScopePicker } from "@/components/ScopePicker";
import { ScrollTable, STICKY_HEAD } from "@/components/ScrollTable";
import { SearchInput } from "@/components/SearchInput";
import { useToast } from "@/components/Toast";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Picker } from "@/components/ui/picker";
import { Textarea } from "@/components/ui/textarea";
import { isError } from "@/lib/frappe";
import {
  inTransit, recordGoods, searchGoods, TRANSPORT_MODES,
  type GoodsLogRow, type GoodsMatch, type InTransitRow,
} from "@/lib/gate-api";
import { useGatePost } from "@/lib/gate-post";
import { useScope, useTerms } from "@/lib/scope";
import { LOG_PAGE, useGateLog } from "@/lib/use-gate-log";
import { when } from "@/lib/when";

/** Goods leaving for another farm (out here, in there) or going back to a supplier. */
export function GoodsMovement() {
  const T = useTerms();
  const { boot } = useScope();
  const toast = useToast();
  const post = useGatePost();
  const log = useGateLog<GoodsLogRow>("goods");
  const transfersOn = boot.features.feature_farm_transfers !== false;
  const returnsOn = boot.features.feature_purchase_returns !== false;
  const [looking, setLooking] = useState(false);
  const [match, setMatch] = useState<GoodsMatch | null>(null);
  const [counts, setCounts] = useState<Record<string, string>>({});
  const [carrier, setCarrier] = useState("");
  const [carrierId, setCarrierId] = useState("");
  const [phone, setPhone] = useState("");
  const [mode, setMode] = useState("");
  const [vehicle, setVehicle] = useState("");
  const [remarks, setRemarks] = useState("");
  const [saving, setSaving] = useState(false);
  const [transit, setTransit] = useState<InTransitRow[] | null>(null);

  const loadTransit = useCallback(async () => {
    if (!transfersOn) return;
    const r = await inTransit();
    setTransit(isError(r) ? [] : r);
  }, [transfersOn]);
  useEffect(() => void loadTransit(), [loadTransit]);

  if (!transfersOn && !returnsOn) return <FeatureOff title="Transfers & returns" what="Farm transfers and purchase returns at the gate" />;

  const lookup = async (ref: string) => {
    setLooking(true);
    const r = await searchGoods(ref);
    setLooking(false);
    if (isError(r)) {
      setMatch(null);
      return void toast(r.error, "error");
    }
    if ((r as unknown as { error?: string }).error) {
      setMatch(null);
      return void toast((r as unknown as { error: string }).error, "error");
    }
    setMatch(r);
    setCounts({});
    setCarrier(r.direction === "Arrival" ? r.carried_by || "" : r.driver_name || "");
    setCarrierId("");
    setPhone("");
    setMode("");
    setVehicle(r.direction === "Arrival" ? r.left_vehicle || "" : r.vehicle_no || "");
    setRemarks("");
  };

  const decide = async (status: "Verified" | "Rejected") => {
    if (!match) return;
    if (status === "Verified" && !carrier.trim()) return void toast("Enter who is carrying the goods.", "warn");
    if (status === "Rejected" && !remarks.trim()) return void toast("Say why the goods are stopped.", "warn");
    setSaving(true);
    const item_checks = Object.entries(counts)
      .filter(([, v]) => v.trim() !== "" && Number(v) >= 0)
      .map(([row_id, v]) => ({ row_id, actual_qty: Number(v) }));
    const r = await recordGoods({
      ...post.post, reference: match.reference_name, gate_verification_status: status, item_checks,
      carried_by: carrier.trim() || undefined, carrier_id_number: carrierId.trim() || undefined,
      carrier_phone: phone.trim() || undefined, mode_of_transport: mode || undefined,
      vehicle_no: vehicle.trim() || undefined, remarks: remarks.trim() || undefined,
    });
    setSaving(false);
    if (isError(r)) return void toast(r.error, "error");
    const what = match.movement_type === "Farm Transfer" ? (match.direction === "Exit" ? `left for ${match.to_farm}` : `arrived from ${match.from_farm}`) : "returned to the supplier";
    toast(
      status === "Verified" ? `${match.reference_name} ${what}.` : `${match.reference_name} stopped.`,
      status === "Verified" ? "ok" : "warn",
      { hint: r.shortfall_incident ? `Short count: incident ${r.shortfall_incident} filed.` : undefined },
    );
    setMatch(null);
    void log.load();
    void loadTransit();
  };

  const rows = log.page?.rows ?? [];
  const arriving = match?.direction === "Arrival";
  const verb = arriving ? "Receive" : "Release";

  return (
    <PageShell
      title="Transfers & returns"
      eyebrow="Gate operations"
      actions={
        <>
          <ScopePicker />
          <GatePostPicker {...post} />
        </>
      }
    >
      <Card title="Scan goods leaving or arriving">
        <div className="flex flex-col gap-4 p-4">
          <LookupBox
            label="Transfer or return receipt"
            placeholder={`Scan or type the ${[transfersOn && "transfer", returnsOn && "return receipt"].filter(Boolean).join(" or ")} number`}
            busy={looking}
            onLookup={lookup}
          />
          <PostLine farm={post.farm} gate={post.gate} />
          {match && (
            <div className="flex flex-col gap-4 rounded-[var(--sd-radius-md,10px)] border border-[var(--sd-line)] p-4">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <div className="text-[15px] font-semibold">{match.reference_name}</div>
                  <div className="text-[12px] text-[var(--sd-quiet)]">
                    {[match.reference_doctype, match.source_status, match.dispatch_datetime && when(match.dispatch_datetime)].filter(Boolean).join(" · ")}
                  </div>
                </div>
                <div className="flex gap-1.5">
                  <Verdict ok={null}>{match.movement_type}</Verdict>
                  <Verdict ok={true}>
                    {match.movement_type === "Purchase Return"
                      ? `Leaving ${match.from_farm || ""} for the supplier`
                      : arriving ? `Arriving from ${match.from_farm}` : `Leaving ${match.from_farm} for ${match.to_farm}`}
                  </Verdict>
                </div>
              </div>
              {arriving && (
                <p className="text-[13px] text-[var(--sd-muted)]">
                  Left {match.from_farm}{match.left_gate ? ` (${match.left_gate})` : ""} {when(match.left_at || null)}
                  {match.carried_by ? `, carried by ${match.carried_by}` : ""}{match.left_vehicle ? ` on ${match.left_vehicle}` : ""}.
                </p>
              )}
              {match.items_summary && <p className="text-[13px] text-[var(--sd-muted)]">{match.items_summary}</p>}

              {match.expected_items.length > 0 && (
                <table className="w-full text-[13px]">
                  <thead>
                    <tr>
                      <th className={TH}>Item</th>
                      <th className={TH}>On the paper</th>
                      <th className={TH}>Counted</th>
                    </tr>
                  </thead>
                  <tbody>
                    {match.expected_items.map((it) => {
                      const c = counts[it.row_id] ?? "";
                      const off = c.trim() !== "" && Number(c) !== Number(it.qty);
                      return (
                        <tr key={it.row_id} className="border-t border-[var(--sd-line-soft)]">
                          <td className={TD}>{it.item_name}<div className="text-[12px] text-[var(--sd-quiet)]">{it.item_code}</div></td>
                          <td className={`${TD} tabular-nums`}>{it.qty} {it.uom || ""}</td>
                          <td className={TD}>
                            <Input
                              aria-label={`Counted ${it.item_name}`}
                              type="number"
                              min={0}
                              className={off ? "w-28 border-[var(--sd-data-red)]" : "w-28"}
                              value={c}
                              placeholder="not counted"
                              onChange={(e) => setCounts((cur) => ({ ...cur, [it.row_id]: e.target.value }))}
                            />
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}

              <div className="grid gap-4 sm:grid-cols-3">
                <div className="flex flex-col gap-1.5">
                  <Label htmlFor="gm-carrier">Carried by</Label>
                  <Input id="gm-carrier" value={carrier} onChange={(e) => setCarrier(e.target.value)} placeholder="Full name" />
                </div>
                <div className="flex flex-col gap-1.5">
                  <Label htmlFor="gm-id">ID number</Label>
                  <Input id="gm-id" value={carrierId} onChange={(e) => setCarrierId(e.target.value)} placeholder="Optional" />
                </div>
                <div className="flex flex-col gap-1.5">
                  <Label htmlFor="gm-phone">Phone</Label>
                  <Input id="gm-phone" inputMode="tel" value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="Optional" />
                </div>
                <div className="flex flex-col gap-1.5">
                  <Label htmlFor="gm-mode">Mode of transport</Label>
                  <Picker id="gm-mode" label="Mode of transport" value={mode} onChange={(v) => setMode(v || "")} options={TRANSPORT_MODES} />
                </div>
                <div className="flex flex-col gap-1.5">
                  <Label htmlFor="gm-veh">Vehicle / plate</Label>
                  <Input id="gm-veh" value={vehicle} onChange={(e) => setVehicle(e.target.value.toUpperCase())} placeholder={mode === "On Foot" ? "—" : ""} />
                </div>
              </div>
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="gm-rem">Remarks</Label>
                <Textarea id="gm-rem" rows={2} value={remarks} onChange={(e) => setRemarks(e.target.value)} placeholder="Required when stopping the goods" />
              </div>
              {boot.can_check_in_out ? (
                <div className="flex justify-end gap-2">
                  <Button variant="outline" onClick={() => setMatch(null)} disabled={saving}>Cancel</Button>
                  <Button variant="destructive" onClick={() => decide("Rejected")} disabled={saving}>Stop goods</Button>
                  <Button onClick={() => decide("Verified")} disabled={saving}>{saving ? "Saving…" : `${verb} goods`}</Button>
                </div>
              ) : (
                <p className="text-[12px] text-[var(--sd-quiet)]">Only gate guards and security heads record goods at the gate.</p>
              )}
            </div>
          )}
        </div>
      </Card>

      {transfersOn && (
        <Card title="Transfers in transit" actions={<RefreshButton onClick={() => void loadTransit()} loading={transit === null} label="Refresh transfers in transit" />}>
          <ScrollTable className="mt-3">
            <table className="w-full text-[13px]">
              <thead className={STICKY_HEAD}>
                <tr>
                  <th className={TH}>Left</th>
                  <th className={TH}>Transfer</th>
                  <th className={TH}>From → to</th>
                  <th className={TH}>Carried by</th>
                  <th className={TH}>On the road</th>
                </tr>
              </thead>
              <tbody>
                {transit === null ? (
                  <TableRowsSkeleton cols={5} rows={3} />
                ) : transit.length === 0 ? (
                  <tr><td colSpan={5} className="px-4 py-8 text-center text-[var(--sd-muted)]">Nothing in transit.</td></tr>
                ) : (
                  transit.map((r) => (
                    <tr key={r.name} className="border-t border-[var(--sd-line-soft)]">
                      <td className={`${TD} tabular-nums`}>{when(r.gate_exit_time)}<div className="text-[12px] text-[var(--sd-quiet)]">{r.gate}</div></td>
                      <td className={TD}>{r.reference_name}<div className="text-[12px] text-[var(--sd-quiet)]">{r.reference_doctype}</div></td>
                      <td className={TD}>{r.farm} → {r.to_farm}</td>
                      <td className={TD}>{r.driver_name || "—"}<div className="text-[12px] text-[var(--sd-quiet)]">{[r.mode_of_transport, r.vehicle_no].filter(Boolean).join(" · ")}</div></td>
                      <td className={TD}><Verdict ok={r.overdue ? false : null}>{r.hours_in_transit ?? "—"} h{r.overdue ? " · overdue" : ""}</Verdict></td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </ScrollTable>
        </Card>
      )}

      <Card
        title="Transfers & returns log"
        actions={
          <>
            <DateRangePicker label="Dates" value={log.range} onChange={log.setRange} />
            <FilterSelect label="Result" value={log.status} onChange={log.setStatus} options={["Verified", "Rejected"]} allLabel="All results" />
            <SearchInput value={log.search} onChange={log.setSearch} placeholder="Document, vehicle, carrier" aria-label="Search transfers and returns" />
            <ClearFiltersPill active={log.dirty} onClear={log.clear} />
            <RefreshButton onClick={() => void log.load()} loading={log.loading} label="Refresh transfers and returns log" />
          </>
        }
      >
        <ScrollTable className="mt-3">
          <table className="w-full text-[13px]">
            <thead className={STICKY_HEAD}>
              <tr>
                <th className={TH}>When</th>
                <th className={TH}>What</th>
                <th className={TH}>Document</th>
                <th className={TH}>{T.Site}s</th>
                <th className={TH}>Carried by</th>
                <th className={TH}>Result</th>
                <th className={TH}>By</th>
              </tr>
            </thead>
            <tbody>
              {log.loading && !log.page ? (
                <TableRowsSkeleton cols={7} rows={4} />
              ) : rows.length === 0 ? (
                <tr><td colSpan={7} className="px-4 py-8 text-center text-[var(--sd-muted)]">No transfers or returns in this period.</td></tr>
              ) : (
                rows.map((r) => (
                  <tr key={r.name} className="border-t border-[var(--sd-line-soft)]">
                    <td className={`${TD} tabular-nums`}>{when(r.gate_exit_time)}<div className="text-[12px] text-[var(--sd-quiet)]">{r.gate}</div></td>
                    <td className={TD}>{r.movement_type === "Purchase Return" ? "Return" : r.direction === "Exit" ? "Transfer out" : "Transfer in"}</td>
                    <td className={TD}>{r.reference_name}<div className="text-[12px] text-[var(--sd-quiet)]">{r.reference_doctype}</div></td>
                    <td className={TD}>{r.movement_type === "Farm Transfer" ? `${r.farm || "?"} → ${r.to_farm || "?"}` : r.farm || "—"}</td>
                    <td className={TD}>
                      {r.driver_name || "—"}
                      <div className="text-[12px] text-[var(--sd-quiet)]">{[r.carrier_id_number && `ID ${r.carrier_id_number}`, r.carrier_phone, r.mode_of_transport, r.vehicle_no].filter(Boolean).join(" · ")}</div>
                    </td>
                    <td className={TD}>
                      <Verdict ok={r.gate_verification_status === "Verified"}>{r.gate_verification_status === "Verified" ? "Passed" : "Stopped"}</Verdict>
                      {r.remarks && <div className="mt-1 text-[12px] text-[var(--sd-quiet)]">{r.remarks}</div>}
                    </td>
                    <td className={TD}>{r.gate_verified_by_name || "—"}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </ScrollTable>
        <Pager start={log.start} total={log.page?.total ?? 0} page={LOG_PAGE} loading={log.loading} onChange={log.setStart} />
      </Card>
    </PageShell>
  );
}
