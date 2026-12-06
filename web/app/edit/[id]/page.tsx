import type { Metadata } from "next";
import { EditorClient } from "@/components/editor/EditorClient";

export const metadata: Metadata = { title: "Editor · Clips" };

type Props = { params: Promise<{ id: string }> };

/** Editorn för ett klipp i Editing: receptet, bilden och tidslinjen. */
export default async function EditPage({ params }: Props) {
  const { id } = await params;
  return <EditorClient id={Number(id)} />;
}
