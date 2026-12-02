"use client";

import { notFound } from "next/navigation";
import { AuthGallery } from "@/components/dev/dev-gallery";

/** Dev-only mock-up gallery: 404 in production builds. */
export default function Page() {
  if (process.env.NODE_ENV === "production") notFound();
  return <AuthGallery />;
}
