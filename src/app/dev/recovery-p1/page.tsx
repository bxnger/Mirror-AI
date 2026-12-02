"use client";

import { notFound } from "next/navigation";
import { RecoveryP1Gallery } from "@/components/dev/dev-gallery";

/** Dev-only mock-up gallery: 404 in production builds. */
export default function Page() {
  if (process.env.NODE_ENV === "production") notFound();
  return <RecoveryP1Gallery />;
}
