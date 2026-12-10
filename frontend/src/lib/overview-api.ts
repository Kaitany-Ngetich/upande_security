import { call, type Envelope } from "@/lib/frappe";

/** One figure on the Overview, linking to the page with its detail. */
export interface OverviewCard {
  label: string;
  value: number | string;
  href: string | null;
  hint: string | null;
  tone: "warning" | "critical" | "good" | "accent" | null;
}
export interface OverviewSection {
  key: string;
  title: string;
  cards: OverviewCard[];
}
export interface Overview {
  date: string;
  sections: OverviewSection[];
}

export const overview = (args: { company?: string; farm?: string; date?: string }): Promise<Envelope<Overview>> =>
  call<Overview>("upande_security.api.dashboard_v2.overview", args);
