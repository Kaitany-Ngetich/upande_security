import { useCallback, useEffect, useState } from "react";
import { KpiCard, KpiGrid } from "@/components/KpiCard";
import { DatePicker } from "@/components/DatePicker";
import { PageShell } from "@/components/PageShell";
import { RefreshButton } from "@/components/RefreshButton";
import { ScopePicker } from "@/components/ScopePicker";
import { useToast } from "@/components/Toast";
import { isError } from "@/lib/frappe";
import { overview, type Overview as OverviewData } from "@/lib/overview-api";
import { useScope } from "@/lib/scope";
import { todayISO } from "@/lib/utils";
import { useLive } from "@/lib/realtime";

// Placeholder sections while the first load runs, so the page keeps its shape.
const SKELETON = [
  { key: "gate", title: "Gate operations", n: 4 },
  { key: "movement", title: "Movement & goods", n: 5 },
  { key: "security", title: "Security", n: 4 },
  { key: "shifts", title: "Guards & shifts", n: 4 },
];

/** The day at a glance across the gate, security and shifts; every card opens its page. */
export function Overview() {
  const toast = useToast();
  const { scope } = useScope();
  const [date, setDate] = useState(todayISO());
  const [data, setData] = useState<OverviewData | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    const r = await overview({ company: scope.company || undefined, farm: scope.farm || undefined, date });
    setLoading(false);
    if (isError(r)) return void toast(r.error, "error");
    setData(r);
  }, [scope, date, toast]);

  useEffect(() => {
    void load();
  }, [load]);

  useLive(["Appointment", "Attendance", "Gate Vehicle Verification", "Gate Dispatch Verification", "Gate Receiving Verification", "Incident Report", "Unauthorized Access Attempt", "Patrol Report", "Shift Handover", "Security Checkin", "Security Guard Shift Assignment"], () => void load());
  // Today's figures move all day: refresh every minute while the page is open.
  useEffect(() => {
    if (date !== todayISO()) return;
    const t = setInterval(() => void load(), 60_000);
    return () => clearInterval(t);
  }, [date, load]);

  return (
    <PageShell
      title="Overview"
      eyebrow={date === todayISO() ? "Today" : "Day"}
      actions={
        <>
          <ScopePicker />
          <DatePicker value={date} onChange={(d) => setDate(d || todayISO())} max={todayISO()} />
          <RefreshButton onClick={() => void load()} loading={loading} label="Refresh overview" />
        </>
      }
      description="The day at a glance for the company and farm picked. Each figure opens the page with the detail."
    >
      <div className="flex flex-col gap-8">
        {!data
          ? SKELETON.map((s) => (
              <section key={s.key} className="flex flex-col gap-3">
                <h2 className="text-[13px] font-semibold uppercase tracking-[0.12em] text-[var(--sd-quiet)]">{s.title}</h2>
                <KpiGrid cols={s.n > 4 ? 5 : 4}>
                  {Array.from({ length: s.n }, (_, i) => (
                    <KpiCard key={i} label="…" value="" loading />
                  ))}
                </KpiGrid>
              </section>
            ))
          : data.sections.map((s) => (
              <section key={s.key} className="flex flex-col gap-3">
                <h2 className="text-[13px] font-semibold uppercase tracking-[0.12em] text-[var(--sd-quiet)]">{s.title}</h2>
                <KpiGrid cols={s.cards.length > 4 ? 5 : s.cards.length === 3 ? 3 : 4}>
                  {s.cards.map((c) => (
                    <KpiCard
                      key={c.label}
                      label={c.label}
                      value={c.value}
                      hint={c.hint ?? undefined}
                      tone={c.tone ?? "default"}
                      href={c.href ?? undefined}
                    />
                  ))}
                </KpiGrid>
              </section>
            ))}
      </div>
    </PageShell>
  );
}
