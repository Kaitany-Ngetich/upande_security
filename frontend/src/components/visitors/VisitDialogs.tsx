import { useEffect, useState } from "react";
import { EmployeePicker } from "@/components/EmployeePicker";
import { LinkInput } from "@/components/settings/LinkInput";
import { useToast } from "@/components/Toast";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Picker } from "@/components/ui/picker";
import { Textarea } from "@/components/ui/textarea";
import { isError } from "@/lib/frappe";
import { useScope, useTerms } from "@/lib/scope";
import { useDebounced } from "@/lib/use-debounced";
import { bookVisit, checkIn, checkOut, farmGates, findReturningVisitors, reviewVisit, walkIn, type ReturningVisitor, type Visit } from "@/lib/visitors-api";

const TRANSPORT = ["On Foot", "Vehicle", "Motorcycle", "Taxi"];

function Field({ label, htmlFor, children }: { label: string; htmlFor?: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={htmlFor}>{label}</Label>
      {children}
    </div>
  );
}

function Problems({ list }: { list: string[] }) {
  if (!list.length) return null;
  return (
    <ul className="list-disc pl-5 text-[13px] text-[var(--sd-data-red)]" role="alert">
      {list.map((p) => <li key={p}>{p}</li>)}
    </ul>
  );
}

function Actions({ busy, label, onCancel, onSave, tone }: {
  busy: boolean; label: string; onCancel: () => void; onSave: () => void; tone?: "danger";
}) {
  return (
    <div className="flex justify-end gap-2">
      <Button variant="outline" onClick={onCancel} disabled={busy}>Cancel</Button>
      <Button variant={tone === "danger" ? "destructive" : "default"} onClick={onSave} disabled={busy}>
        {busy ? "Saving…" : label}
      </Button>
    </div>
  );
}

/** The gates of a visit's farm, for the entry / exit gate picker. */
function useGates(farm: string | null | undefined, open: boolean) {
  const [gates, setGates] = useState<string[]>([]);
  useEffect(() => {
    if (!open || !farm) {
      setGates([]);
      return;
    }
    void farmGates(farm).then((r) => setGates(isError(r) || !Array.isArray(r) ? [] : r.map((g) => g.gate_name)));
  }, [farm, open]);
  return gates;
}

function who(v: Visit) {
  return v.customer_name || v.name;
}

// --- check in ----------------------------------------------------------------------

export function CheckInDialog({ visit, onClose, onDone }: { visit: Visit | null; onClose: () => void; onDone: () => void }) {
  const toast = useToast();
  const open = !!visit;
  const gates = useGates(visit?.custom_farmunit, open);
  const [gate, setGate] = useState("");
  const [transport, setTransport] = useState("On Foot");
  const [plate, setPlate] = useState("");
  const [colour, setColour] = useState("");
  const [passengers, setPassengers] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!visit) return;
    setTransport(visit.custom_mode_of_transport || "On Foot");
    setPlate(visit.custom_vehicles_number_plate || "");
    setColour("");
    setPassengers(visit.custom_number_of_passengers ? String(visit.custom_number_of_passengers) : "");
  }, [visit]);
  useEffect(() => setGate(gates[0] ?? ""), [gates]);

  const driving = transport === "Vehicle" || transport === "Motorcycle" || transport === "Taxi";
  const problems: string[] = [];
  if (driving && !plate.trim()) problems.push("Enter the number plate.");
  if (passengers && !(Number(passengers) >= 0)) problems.push("Passengers must be a number.");

  const save = async () => {
    if (!visit || problems.length) return;
    setBusy(true);
    const r = await checkIn({
      name: visit.name,
      entry_gate: gate || undefined,
      transport,
      plate: driving ? plate.trim() : "",
      colour: driving ? colour.trim() : "",
      passengers: passengers ? Number(passengers) : undefined,
    });
    setBusy(false);
    if (isError(r)) return void toast(r.error, "error");
    // Contractors get badges handed out at check-in: tell the guard which ones.
    const badges = (r.contractor_badges || []).map((b) => `#${b.badge_number} ${b.holder_name}`).join(", ");
    toast(`${who(visit)} checked in.`, "ok", { hint: badges ? `Badges: ${badges}` : gate ? `at ${gate}` : undefined });
    if (r.badge_warning) toast(r.badge_warning, "warn");
    onClose();
    onDone();
  };

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>Check in {visit ? who(visit) : ""}</DialogTitle>
          <DialogDescription>
            {visit?.custom_meet_with_name ? `Visiting ${visit.custom_meet_with_name}` : "Record the visitor's arrival at the gate."}
            {visit?.custom_farmunit ? ` · ${visit.custom_farmunit}` : ""}
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-4 sm:grid-cols-2">
          {gates.length > 1 && (
            <Field label="Entry gate" htmlFor="ci-gate">
              <Picker id="ci-gate" label="Entry gate" value={gate} onChange={setGate} options={gates} />
            </Field>
          )}
          <Field label="Transport" htmlFor="ci-transport">
            <Picker id="ci-transport" label="Transport" value={transport} onChange={setTransport} options={TRANSPORT} />
          </Field>
          {driving && (
            <>
              <Field label="Number plate" htmlFor="ci-plate">
                <Input id="ci-plate" value={plate} onChange={(e) => setPlate(e.target.value.toUpperCase())} />
              </Field>
              <Field label="Colour" htmlFor="ci-colour">
                <Input id="ci-colour" value={colour} onChange={(e) => setColour(e.target.value)} />
              </Field>
              <Field label="Passengers" htmlFor="ci-pass">
                <Input id="ci-pass" type="number" min={0} value={passengers} onChange={(e) => setPassengers(e.target.value)} />
              </Field>
            </>
          )}
        </div>
        <Problems list={problems} />
        <Actions busy={busy} label="Check in" onCancel={onClose} onSave={save} />
      </DialogContent>
    </Dialog>
  );
}

// --- check out ---------------------------------------------------------------------

export function CheckOutDialog({ visit, onClose, onDone }: { visit: Visit | null; onClose: () => void; onDone: () => void }) {
  const toast = useToast();
  const open = !!visit;
  const gates = useGates(visit?.custom_farmunit, open);
  const [gate, setGate] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => setGate(visit?.custom_entry_gate && gates.includes(visit.custom_entry_gate) ? visit.custom_entry_gate : gates[0] ?? ""), [gates, visit]);

  const save = async () => {
    if (!visit) return;
    setBusy(true);
    const r = await checkOut({ name: visit.name, exit_gate: gate || undefined });
    setBusy(false);
    if (isError(r)) return void toast(r.error, "error");
    toast(`${who(visit)} checked out.`, "ok");
    onClose();
    onDone();
  };

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>Check out {visit ? who(visit) : ""}</DialogTitle>
          <DialogDescription>
            Closes the visit and frees their badge{visit?.custom_visitor_badge ? ` (${visit.custom_visitor_badge})` : ""}.
          </DialogDescription>
        </DialogHeader>
        {gates.length > 1 && (
          <Field label="Exit gate" htmlFor="co-gate">
            <Picker id="co-gate" label="Exit gate" value={gate} onChange={setGate} options={gates} />
          </Field>
        )}
        <Actions busy={busy} label="Check out" onCancel={onClose} onSave={save} />
      </DialogContent>
    </Dialog>
  );
}

// --- review (approve / reject / reschedule / redirect / forward) ----------------------

export function ReviewDialog({ visit, action, onClose, onDone }: {
  visit: Visit | null; action: string; onClose: () => void; onDone: () => void;
}) {
  const toast = useToast();
  const open = !!visit && !!action;
  const [when, setWhen] = useState("");
  const [host, setHost] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [tried, setTried] = useState(false);

  useEffect(() => {
    if (!open) return;
    setWhen((visit?.scheduled_time || "").replace(" ", "T").slice(0, 16));
    setHost("");
    setNote("");
    setTried(false);
  }, [open, visit]);

  const reschedule = action === "Reschedule";
  const redirect = action === "Redirect to Another Host";
  const reject = action === "Reject Visit";
  const problems: string[] = [];
  if (reschedule && !when) problems.push("Choose the new date and time.");
  if (redirect && !host) problems.push("Choose the host to redirect to.");
  if (reject && !note.trim()) problems.push("Say why the visit is rejected.");

  const save = async () => {
    setTried(true);
    if (!visit || problems.length) return;
    setBusy(true);
    const r = await reviewVisit({
      name: visit.name,
      action,
      scheduled_time: reschedule ? when.replace("T", " ") + ":00" : undefined,
      new_host: redirect ? host : undefined,
      note: note.trim() || undefined,
    });
    setBusy(false);
    if (isError(r)) return void toast(r.error, "error");
    toast(`${who(visit)}: ${action}.`, "ok", { hint: r.workflow_state });
    onClose();
    onDone();
  };

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>{action}</DialogTitle>
          <DialogDescription>
            {visit ? `${who(visit)}${visit.customer_organization ? `, ${visit.customer_organization}` : ""}` : ""}
            {visit?.custom_meet_with_name ? ` · host ${visit.custom_meet_with_name}` : ""}
          </DialogDescription>
        </DialogHeader>
        {reschedule && (
          <Field label="New date and time" htmlFor="rv-when">
            <Input id="rv-when" type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} />
          </Field>
        )}
        {redirect && (
          <Field label="New host" htmlFor="rv-host">
            <EmployeePicker id="rv-host" value={host} onChange={(id) => setHost(id)} />
          </Field>
        )}
        <Field label={reject ? "Reason" : "Note (optional)"} htmlFor="rv-note">
          <Textarea id="rv-note" rows={2} value={note} onChange={(e) => setNote(e.target.value)} />
        </Field>
        {tried && <Problems list={problems} />}
        <Actions busy={busy} label={action} onCancel={onClose} onSave={save} tone={reject ? "danger" : undefined} />
      </DialogContent>
    </Dialog>
  );
}

// --- walk-in -----------------------------------------------------------------------

export function WalkInDialog({ open, onClose, onDone }: { open: boolean; onClose: () => void; onDone: () => void }) {
  const T = useTerms();
  const toast = useToast();
  const { boot, scope, farmsInScope } = useScope();
  const kinds = boot.other_visit_types ?? [];
  const [vtype, setVtype] = useState<"Visitor" | "Other Visit">("Visitor");
  const [kind, setKind] = useState("");
  const [f, setF] = useState({
    customer_name: "", phone: "", id_number: "", organization: "", purpose: "",
    transport: "On Foot", plate: "", colour: "", passengers: "", farm: "",
  });
  const [host, setHost] = useState("");
  const [busy, setBusy] = useState(false);
  const [tried, setTried] = useState(false);
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF((cur) => ({ ...cur, [k]: e.target.value }));

  useEffect(() => {
    if (!open) return;
    setF({
      customer_name: "", phone: "", id_number: "", organization: "", purpose: "",
      transport: "On Foot", plate: "", colour: "", passengers: "", farm: scope.farm || (farmsInScope.length === 1 ? farmsInScope[0] : ""),
    });
    setHost("");
    setVtype("Visitor");
    setKind("");
    setTried(false);
  }, [open, scope.farm, farmsInScope]);

  const driving = f.transport !== "On Foot";
  const problems: string[] = [];
  if (!f.customer_name.trim()) problems.push("Enter the visitor's name.");
  if (!f.phone.trim()) problems.push("Enter the visitor's phone number.");
  if (!host) problems.push("Choose who they are visiting.");
  if (vtype === "Other Visit" && !kind) problems.push("Choose what kind of visit it is.");
  if (!f.farm && farmsInScope.length > 0) problems.push(`Choose the ${T.site}.`);
  if (driving && !f.plate.trim()) problems.push("Enter the number plate.");

  const save = async () => {
    setTried(true);
    if (problems.length) return;
    setBusy(true);
    const r = await walkIn({
      customer_name: f.customer_name.trim(),
      phone: f.phone.trim(),
      host,
      id_number: f.id_number.trim() || undefined,
      organization: f.organization.trim() || undefined,
      purpose: f.purpose.trim() || undefined,
      transport: f.transport,
      plate: driving ? f.plate.trim() : undefined,
      colour: driving ? f.colour.trim() : undefined,
      passengers: driving && f.passengers ? Number(f.passengers) : undefined,
      farm: f.farm || undefined,
      company: scope.company || undefined,
      visitor_type: vtype,
      other_visit_type: vtype === "Other Visit" ? kind : undefined,
    });
    setBusy(false);
    if (isError(r)) return void toast(r.error, "error");
    toast(
      r.duplicate_suppressed ? `${f.customer_name} is already checked in.` : `${f.customer_name} checked in as a walk-in.`,
      r.duplicate_suppressed ? "warn" : "ok",
      { hint: r.name },
    );
    onClose();
    onDone();
  };

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>Walk-in visitor</DialogTitle>
          <DialogDescription>Someone at the gate without a booking. They are checked in straight away.</DialogDescription>
        </DialogHeader>
        <div className="grid gap-4 sm:grid-cols-2">
          {kinds.length > 0 && (
            <>
              <Field label="Type of visit" htmlFor="wi-type"><Picker id="wi-type" label="Type of visit" value={vtype} onChange={(v) => setVtype((v as "Visitor" | "Other Visit") || "Visitor")} options={["Visitor", "Other Visit"]} /></Field>
              {vtype === "Other Visit" ? <Field label="Kind" htmlFor="wi-kind"><Picker id="wi-kind" label="Kind" value={kind} onChange={(v) => setKind(v || "")} options={kinds} placeholder="Mechanic, service provider…" /></Field> : <span />}
            </>
          )}
          <Field label="Full name" htmlFor="wi-name"><Input id="wi-name" value={f.customer_name} onChange={set("customer_name")} /></Field>
          <Field label="Phone" htmlFor="wi-phone"><Input id="wi-phone" inputMode="tel" value={f.phone} onChange={set("phone")} /></Field>
          <Field label="ID number" htmlFor="wi-id"><Input id="wi-id" value={f.id_number} onChange={set("id_number")} /></Field>
          <Field label="Organisation" htmlFor="wi-org"><Input id="wi-org" value={f.organization} onChange={set("organization")} /></Field>
          <Field label="Visiting (host)" htmlFor="wi-host"><EmployeePicker id="wi-host" value={host} onChange={(id) => setHost(id)} /></Field>
          {farmsInScope.length > 0 && (
            <Field label={T.Site} htmlFor="wi-farm">
              <Picker id="wi-farm" label={T.Site} value={f.farm} onChange={(v) => setF((c) => ({ ...c, farm: v }))} options={farmsInScope} placeholder={`Choose a ${T.site}`} />
            </Field>
          )}
          <Field label="Purpose" htmlFor="wi-purpose"><Input id="wi-purpose" value={f.purpose} onChange={set("purpose")} /></Field>
          <Field label="Transport" htmlFor="wi-transport">
            <Picker id="wi-transport" label="Transport" value={f.transport} onChange={(v) => setF((c) => ({ ...c, transport: v }))} options={TRANSPORT} />
          </Field>
          {driving && (
            <>
              <Field label="Number plate" htmlFor="wi-plate">
                <Input id="wi-plate" value={f.plate} onChange={(e) => setF((c) => ({ ...c, plate: e.target.value.toUpperCase() }))} />
              </Field>
              <Field label="Colour" htmlFor="wi-colour"><Input id="wi-colour" value={f.colour} onChange={set("colour")} /></Field>
              <Field label="Passengers" htmlFor="wi-pass"><Input id="wi-pass" type="number" min={0} value={f.passengers} onChange={set("passengers")} /></Field>
            </>
          )}
        </div>
        {tried && <Problems list={problems} />}
        <Actions busy={busy} label="Check in walk-in" onCancel={onClose} onSave={save} />
      </DialogContent>
    </Dialog>
  );
}

/** Book a visit ahead for any host: approved at once, the visitor gets their visit code by SMS. */
/** Past visitors matching what is typed in the name or ID box: a name lists
 * everyone it matches, an ID number only that exact person. Picking one
 * fills the form. */
function ReturningVisitorSuggestions({ query, onPick }: { query: string; onPick: (v: ReturningVisitor) => void }) {
  const q = useDebounced(query, 300);
  const [rows, setRows] = useState<ReturningVisitor[]>([]);
  useEffect(() => {
    let live = true;
    if (q.length < 2) return void setRows([]);
    findReturningVisitors(q).then((r) => live && setRows(isError(r) ? [] : r));
    return () => {
      live = false;
    };
  }, [q]);
  if (!rows.length) return null;
  return (
    <div className="rounded-[var(--sd-radius)] border border-[var(--sd-line)] bg-[var(--sd-card)] text-[12px] shadow-sm">
      <div className="px-2.5 pt-1.5 text-[11px] text-[var(--sd-quiet)]">Has visited before - pick to fill in</div>
      {rows.map((v) => (
        <button key={`${v.id_number}-${v.name}-${v.phone}`} type="button" onClick={() => onPick(v)}
          className="flex w-full items-center justify-between gap-3 px-2.5 py-1.5 text-left hover:bg-[var(--sd-line-soft)]">
          <span>
            <span className="font-medium text-[var(--sd-ink)]">{v.name}</span>
            <span className="text-[var(--sd-muted)]">{[v.id_number && `ID ${v.id_number}`, v.phone, v.organization].filter(Boolean).map((x) => ` · ${x}`).join("")}</span>
          </span>
          {v.last_visit && <span className="shrink-0 text-[var(--sd-quiet)]">last {v.last_visit}</span>}
        </button>
      ))}
    </div>
  );
}

export function BookVisitDialog({ open, onClose, onDone }: { open: boolean; onClose: () => void; onDone: () => void }) {
  const toast = useToast();
  const { boot } = useScope();
  const kinds = boot.other_visit_types ?? [];
  const blank = { visitor_name: "", phone: "", id_number: "", organization: "", purpose: "", when: "", transport: "On Foot", plate: "", colour: "" };
  const [f, setF] = useState(blank);
  const [host, setHost] = useState("");
  const [vtype, setVtype] = useState<"Visitor" | "Customer" | "Other Visit">("Visitor");
  const [customer, setCustomer] = useState("");
  const [kind, setKind] = useState("");
  const [busy, setBusy] = useState(false);
  const [tried, setTried] = useState(false);
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF((cur) => ({ ...cur, [k]: e.target.value }));
  // Which box the visitor search follows; cleared once someone is picked.
  const [lookup, setLookup] = useState<"name" | "id" | null>(null);
  const pick = (v: ReturningVisitor) => {
    const moving = v.transport && v.transport !== "On Foot" && ["Vehicle", "Motor Bike"].includes(v.transport);
    setF((c) => ({
      ...c, visitor_name: v.name || c.visitor_name, phone: v.phone || c.phone, id_number: v.id_number || c.id_number,
      organization: v.organization || c.organization, transport: moving ? v.transport! : c.transport,
      plate: moving ? v.plate || "" : c.plate, colour: moving ? v.colour || "" : c.colour,
    }));
    setLookup(null);
  };
  useEffect(() => {
    if (!open) return;
    setF(blank);
    setLookup(null);
    setHost("");
    setVtype("Visitor");
    setCustomer("");
    setKind("");
    setTried(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const driving = f.transport !== "On Foot";
  const problems: string[] = [];
  if (!f.visitor_name.trim()) problems.push("Enter the visitor's name.");
  if (!f.phone.trim()) problems.push("Enter the visitor's phone number - the visit code goes to it.");
  if (!host) problems.push("Choose who they are visiting.");
  if (!f.when) problems.push("Choose the date and time.");
  if (vtype === "Customer" && !customer) problems.push("Choose the customer they come from.");
  if (vtype === "Other Visit" && !kind) problems.push("Choose what kind of visit it is.");
  if (driving && !f.plate.trim()) problems.push("Enter the number plate.");

  const save = async () => {
    setTried(true);
    if (problems.length) return;
    setBusy(true);
    const r = await bookVisit({
      host, visitor_name: f.visitor_name.trim(), phone: f.phone.trim(), scheduled_time: `${f.when.replace("T", " ")}:00`,
      purpose: f.purpose.trim() || undefined, id_number: f.id_number.trim() || undefined, organization: f.organization.trim() || undefined,
      transport: f.transport, plate: driving ? f.plate.trim() : undefined, colour: driving ? f.colour.trim() : undefined,
      visitor_type: vtype, customer: vtype === "Customer" ? customer : undefined, other_visit_type: vtype === "Other Visit" ? kind : undefined,
    });
    setBusy(false);
    if (isError(r)) return void toast(r.error, "error");
    toast(`${r.customer_name} booked.`, "ok", { hint: r.name });
    onClose();
    onDone();
  };

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[90vh] max-w-lg overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Book a visit</DialogTitle>
          <DialogDescription>Approved straight away for the host; the gate checks the visitor in when they arrive.</DialogDescription>
        </DialogHeader>
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="flex flex-col gap-1.5"><Label htmlFor="bv-type">Type of visit</Label>
            <Picker id="bv-type" label="Type of visit" value={vtype} onChange={(v) => setVtype((v as "Visitor" | "Customer" | "Other Visit") || "Visitor")}
              options={kinds.length ? ["Visitor", "Customer", "Other Visit"] : ["Visitor", "Customer"]} />
          </div>
          {vtype === "Customer" ? (
            <div className="flex flex-col gap-1.5"><Label htmlFor="bv-cust">Customer</Label><LinkInput id="bv-cust" doctype="Customer" value={customer} onChange={(v) => setCustomer(String(v || ""))} /></div>
          ) : vtype === "Other Visit" ? (
            <div className="flex flex-col gap-1.5"><Label htmlFor="bv-kind">Kind</Label><Picker id="bv-kind" label="Kind" value={kind} onChange={(v) => setKind(v || "")} options={kinds} /></div>
          ) : <span />}
          <div className="flex flex-col gap-1.5 sm:col-span-2"><Label htmlFor="bv-name">{vtype === "Customer" ? "Person coming" : "Visitor's name"}</Label><Input id="bv-name" value={f.visitor_name} autoComplete="off" onChange={(e) => { set("visitor_name")(e); setLookup("name"); }} />
            {lookup === "name" && vtype !== "Customer" && <ReturningVisitorSuggestions query={f.visitor_name} onPick={pick} />}</div>
          <div className="flex flex-col gap-1.5"><Label htmlFor="bv-phone">Phone</Label><Input id="bv-phone" inputMode="tel" value={f.phone} onChange={set("phone")} /></div>
          <div className="flex flex-col gap-1.5"><Label htmlFor="bv-id">ID number</Label><Input id="bv-id" value={f.id_number} autoComplete="off" onChange={(e) => { set("id_number")(e); setLookup("id"); }} placeholder="Optional" />
            {lookup === "id" && <ReturningVisitorSuggestions query={f.id_number} onPick={pick} />}</div>
          <div className="flex flex-col gap-1.5 sm:col-span-2"><Label htmlFor="bv-host">Visiting</Label><EmployeePicker id="bv-host" value={host} onChange={(id) => setHost(id)} placeholder="Search the host" /></div>
          <div className="flex flex-col gap-1.5"><Label htmlFor="bv-when">Date and time</Label><Input id="bv-when" type="datetime-local" value={f.when} onChange={set("when")} /></div>
          <div className="flex flex-col gap-1.5"><Label htmlFor="bv-org">Organisation</Label><Input id="bv-org" value={f.organization} onChange={set("organization")} placeholder="Optional" /></div>
          <div className="flex flex-col gap-1.5 sm:col-span-2"><Label htmlFor="bv-purpose">Purpose</Label><Textarea id="bv-purpose" rows={2} value={f.purpose} onChange={set("purpose")} /></div>
          <div className="flex flex-col gap-1.5 sm:col-span-2">
            <Label>Coming by</Label>
            <Picker label="Coming by" value={f.transport} onChange={(v) => setF((c) => ({ ...c, transport: v || "On Foot" }))} options={["On Foot", "Vehicle", "Motor Bike"]} />
          </div>
          {driving && (
            <>
              <div className="flex flex-col gap-1.5"><Label htmlFor="bv-plate">Number plate</Label><Input id="bv-plate" value={f.plate} onChange={(e) => setF((c) => ({ ...c, plate: e.target.value.toUpperCase() }))} /></div>
              <div className="flex flex-col gap-1.5"><Label htmlFor="bv-colour">Colour</Label><Input id="bv-colour" value={f.colour} onChange={set("colour")} placeholder="Optional" /></div>
            </>
          )}
        </div>
        {tried && problems.length > 0 && <ul className="list-disc pl-5 text-[12px] text-[var(--sd-data-red)]">{problems.map((p) => <li key={p}>{p}</li>)}</ul>}
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={onClose} disabled={busy}>Cancel</Button>
          <Button onClick={save} disabled={busy}>{busy ? "Booking…" : "Book visit"}</Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
