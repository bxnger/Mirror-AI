"use client";

import { ProfileGate } from "@/components/layout/profile-gate";
import { TodayDashboard } from "@/components/today/today-dashboard";
import { useLocale } from "@/i18n/use-locale";

export default function TodayPage() {
  useLocale();
  return <ProfileGate>{(state) => <TodayDashboard state={state} />}</ProfileGate>;
}
