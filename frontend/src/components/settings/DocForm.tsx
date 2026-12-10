import { useState } from "react";
import { ChevronDown, ChevronRight, Plus, Trash2 } from "lucide-react";
import { FieldInput, visible, type FieldMeta } from "@/components/settings/FieldInput";
import { Button } from "@/components/ui/button";

export type Row = Record<string, unknown> & { name?: string };
export const LAYOUT = new Set(["Section Break", "Column Break", "Tab Break"]);
export const TABLE = new Set(["Table", "Table MultiSelect"]);

/** A labelled field; a Check sits beside its label, everything else under it. */
export function Field({ df, value, onChange, disabled, dirty }: { df: FieldMeta; value: unknown; onChange: (v: unknown) => void; disabled: boolean; dirty?: boolean }) {
  const id = `f-${df.fieldname}`;
  const label = (
    <label htmlFor={id} className="text-[13px] font-medium text-[var(--sd-ink)]">
      {df.label || df.fieldname}
      {!!df.reqd && <span className="text-[var(--sd-data-red)]"> *</span>}
      {dirty && <span className="ml-1.5 text-[11px] font-normal text-[var(--sd-target)]">changed</span>}
    </label>
  );
  const help = df.description && <p className="text-[12px] leading-snug text-[var(--sd-muted)]">{df.description}</p>;
  if (df.fieldtype === "Check") {
    return (
      <div className="flex items-start justify-between gap-4">
        <div className="flex flex-col gap-0.5">{label}{help}</div>
        <FieldInput id={id} df={df} value={value} onChange={onChange} disabled={disabled} />
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-1.5">
      {label}
      <FieldInput id={id} df={df} value={value} onChange={onChange} disabled={disabled} />
      {help}
    </div>
  );
}

/** A child table: one card per row, its list columns as a summary, every field when opened. */
export function TableEditor({ df, cols, rows, onChange, disabled }: {
  df: FieldMeta; cols: FieldMeta[]; rows: Row[]; onChange: (rows: Row[]) => void; disabled: boolean;
}) {
  const [openRow, setOpenRow] = useState<number | null>(null);
  const editable = cols.filter((c) => !LAYOUT.has(c.fieldtype) && c.fieldtype !== "HTML" && c.fieldtype !== "Button");
  const summary = (editable.filter((c) => c.in_list_view).length ? editable.filter((c) => c.in_list_view) : editable).slice(0, 4);
  const setCell = (i: number, k: string, v: unknown) => onChange(rows.map((r, j) => (j === i ? { ...r, [k]: v } : r)));
  const add = () => {
    const blank: Row = { name: `new-${Date.now()}` };
    for (const c of editable) if (c.default != null) blank[c.fieldname] = c.fieldtype === "Check" || c.fieldtype === "Int" ? Number(c.default) : c.default;
    onChange([...rows, blank]);
    setOpenRow(rows.length);
  };
  const show = (c: FieldMeta, v: unknown) => (c.fieldtype === "Check" ? (Number(v) ? "Yes" : "No") : v === null || v === undefined || v === "" ? "—" : String(v));

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center justify-between">
        <span className="text-[13px] font-medium">{df.label} <span className="font-normal text-[var(--sd-quiet)]">({rows.length})</span></span>
        {!disabled && <Button size="sm" variant="outline" onClick={add}><Plus className="mr-1 h-3.5 w-3.5" /> Add row</Button>}
      </div>
      {df.description && <p className="text-[12px] text-[var(--sd-muted)]">{df.description}</p>}
      {rows.length === 0 ? (
        <p className="rounded-md border border-dashed border-[var(--sd-line)] px-3 py-3 text-[12px] text-[var(--sd-quiet)]">No rows.</p>
      ) : (
        <div className="overflow-hidden rounded-[var(--sd-radius-md,10px)] border border-[var(--sd-line-soft)]">
          {rows.map((r, i) => (
            <div key={(r.name as string) || i} className="border-t border-[var(--sd-line-soft)] first:border-t-0">
              <div className="flex items-center gap-2 px-3 py-2">
                <button type="button" className="flex min-w-0 flex-1 flex-wrap items-center gap-x-4 gap-y-0.5 text-left text-[13px]" onClick={() => setOpenRow(openRow === i ? null : i)}>
                  {openRow === i ? <ChevronDown className="h-3.5 w-3.5 shrink-0" /> : <ChevronRight className="h-3.5 w-3.5 shrink-0" />}
                  {summary.map((c) => (
                    <span key={c.fieldname} className="min-w-0 truncate"><span className="text-[11px] text-[var(--sd-quiet)]">{c.label}: </span>{show(c, r[c.fieldname])}</span>
                  ))}
                </button>
                {!disabled && (
                  <button type="button" aria-label="Remove row" title="Remove row" className="grid size-7 place-items-center rounded-md text-[var(--sd-quiet)] hover:bg-[var(--sd-line-soft)] hover:text-[var(--sd-data-red)]"
                    onClick={() => { onChange(rows.filter((_, j) => j !== i)); setOpenRow(null); }}>
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
              {openRow === i && (
                <div className="grid gap-x-6 gap-y-3 bg-[var(--sd-line-soft)]/30 px-3 py-3 md:grid-cols-2">
                  {editable.filter((c) => visible(c, r)).map((c) => (
                    <Field key={c.fieldname} df={c} value={r[c.fieldname]} onChange={(v) => setCell(i, c.fieldname, v)} disabled={disabled} />
                  ))}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
