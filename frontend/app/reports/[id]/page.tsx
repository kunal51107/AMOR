import { ReportView } from "@/components/report-view";

export default async function ReportPage({ params }: PageProps<"/reports/[id]">) {
  const { id } = await params;
  return <ReportView id={id} />;
}
