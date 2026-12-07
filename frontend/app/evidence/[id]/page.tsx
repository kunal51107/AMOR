import { EvidenceExplorer } from "@/components/evidence-explorer";

export default async function EvidencePage({ params }: PageProps<"/evidence/[id]">) {
  const { id } = await params;
  return <EvidenceExplorer id={id} />;
}
