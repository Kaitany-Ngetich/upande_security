import { useCallback, useMemo, useState } from "react";
import { Printer, X } from "lucide-react";
import { ToolbarButton } from "@/components/ToolbarButton";
import { TH, TD } from "@/components/Card";

/** The doctypes api.dashboard_v2.print_many knows a print format for. */
export type PrintableDoctype = "Staff Vehicle Sticker" | "Gate Badge" | "Security Checkpoint";

const PRINT_MAX = 200;

/** Open one print page holding every chosen record, one per page. */
export function printMany(doctype: PrintableDoctype, names: string[]) {
  const q = new URLSearchParams({ doctype, names: JSON.stringify(names) });
  window.open(`/api/method/upande_security.api.dashboard_v2.print_many?${q}`, "_blank", "noopener");
}

/**
 * Ticked rows on a printable list. Survives paging and refreshes, so a run of
 * badges can be picked across pages and printed together.
 */
export function useSelection() {
  const [picked, setPicked] = useState<Set<string>>(() => new Set());
  const toggle = useCallback((name: string) => setPicked((p) => {
    const n = new Set(p);
    if (n.has(name)) n.delete(name); else n.add(name);
    return n;
  }), []);
  const setMany = useCallback((names: string[], on: boolean) => setPicked((p) => {
    const n = new Set(p);
    for (const x of names) if (on) n.add(x); else n.delete(x);
    return n;
  }), []);
  const clear = useCallback(() => setPicked(new Set()), []);
  return useMemo(() => ({ picked, toggle, setMany, clear }), [picked, toggle, setMany, clear]);
}
export type Selection = ReturnType<typeof useSelection>;

const BOX = "h-4 w-4 cursor-pointer accent-[var(--sd-ink)]";

/** Header cell: tick or untick every row on this page. */
export function SelectAllTH({ sel, names }: { sel: Selection; names: string[] }) {
  const on = names.length > 0 && names.every((n) => sel.picked.has(n));
  return (
    <th className={`${TH} w-8`}>
      <input type="checkbox" className={BOX} aria-label="Select all on this page" checked={on} disabled={!names.length}
        onChange={() => sel.setMany(names, !on)} />
    </th>
  );
}

export function SelectTD({ sel, name, label }: { sel: Selection; name: string; label: string }) {
  return (
    <td className={`${TD} w-8`}>
      <input type="checkbox" className={BOX} aria-label={`Select ${label}`} checked={sel.picked.has(name)} onChange={() => sel.toggle(name)} />
    </td>
  );
}

/** Toolbar action: "Print 12 selected", plus a clear button. Hidden until something is ticked. */
export function PrintSelectedButton({ sel, doctype }: { sel: Selection; doctype: PrintableDoctype }) {
  const n = sel.picked.size;
  if (!n) return null;
  const over = n > PRINT_MAX;
  return (
    <span className="inline-flex items-center gap-1">
      <ToolbarButton disabled={over} title={over ? `Print at most ${PRINT_MAX} at a time` : undefined}
        onClick={() => printMany(doctype, [...sel.picked])}>
        <Printer className="h-4 w-4" /> Print {n} selected
      </ToolbarButton>
      <ToolbarButton aria-label="Clear selection" onClick={sel.clear}><X className="h-4 w-4" /></ToolbarButton>
    </span>
  );
}
