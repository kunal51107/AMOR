import { Workspace } from "@/components/workspace";

export default async function WorkspacePage({ params }: PageProps<"/workspace/[id]">) {
  const { id } = await params;
  return <Workspace id={id} />;
}
