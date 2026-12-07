import type { Plan, RunEvent, RunStatus, Usage } from "./types";

export const stages = ["planner", "academic", "web", "local", "fusion", "analyst", "extraction", "verifier", "reflection", "report"] as const;
export type Stage = typeof stages[number];
export type StageState = "pending" | "active" | "completed" | "skipped" | "failed";
export type Connection = "connecting" | "online" | "reconnecting" | "complete" | "unavailable";

export const stageLabels: Record<Stage, string> = {
  planner: "Planner", academic: "Academic retrieval", web: "Web search", local: "Local retrieval",
  fusion: "Evidence fusion", analyst: "Research analyst", extraction: "Claim extraction",
  verifier: "Verifier", reflection: "Reflection", report: "Report generation",
};

export const waiting = Object.fromEntries(stages.map((stage) => [stage, "pending"])) as Record<Stage, StageState>;

type RetrievalStage = "academic" | "web" | "local";
type Counters = { started: number; completed: number; successful: number };
const retrievalStage = (source: string): RetrievalStage => source === "tavily" ? "web"
  : source === "local" ? "local" : "academic";
const numberField = (value: unknown) => typeof value === "number" ? value : 0;

export function projectEvents(events: RunEvent[]) {
  const state = { ...waiting };
  let plan: Plan | undefined;
  let usage: Usage | undefined;
  let status: RunStatus | undefined;
  let evidenceCount: number | undefined;
  const records = new Map<string, string>();
  const retrieval = new Map<RetrievalStage, Counters>();
  const finishRetrieval = () => {
    for (const [stage, entry] of retrieval) {
      if (state[stage] === "active") state[stage] = entry.successful ? "completed" : "failed";
    }
  };
  const settle = () => {
    finishRetrieval();
    for (const stage of stages) {
      if (state[stage] === "pending") state[stage] = "skipped";
      if (state[stage] === "active") state[stage] = "failed";
    }
  };
  for (const item of events) {
    const data = item.data;
    switch (item.event) {
      case "run.queued": status = "queued"; break;
      case "run.started": status = "running"; break;
      case "planner.started": state.planner = "active"; break;
      case "planner.completed": {
        state.planner = "completed";
        plan = data as unknown as Plan;
        const selected = new Set(plan.retrieval_sources?.map(retrievalStage));
        for (const stage of ["academic", "web", "local"] as const) {
          if (!selected.has(stage)) state[stage] = "skipped";
        }
        if (!selected.size) state.fusion = "skipped";
        if (!plan.verification_required) state.verifier = "skipped";
        if (!plan.reflection_limit) state.reflection = "skipped";
        break;
      }
      case "retrieval.started":
        retrieval.clear();
        for (const search of (data.searches || []) as { source: string }[]) {
          const stage = retrievalStage(search.source);
          const counter = retrieval.get(stage) || { started: 0, completed: 0, successful: 0 };
          counter.started++;
          retrieval.set(stage, counter);
          state[stage] = "active";
        }
        break;
      case "retrieval.completed": {
        const stage = retrievalStage(String(data.source));
        const entry = retrieval.get(stage);
        if (entry) {
          entry.completed++;
          if (!data.error) entry.successful++;
          if (entry.completed >= entry.started) state[stage] = entry.successful ? "completed" : "failed";
        }
        break;
      }
      case "evidence.discovered":
        for (const record of (data.evidence || []) as { id: string; source: string }[]) records.set(record.id, record.source);
        break;
      case "evidence.fusion.started": state.fusion = "active"; break;
      case "evidence.fused":
        finishRetrieval();
        state.fusion = "completed";
        evidenceCount = numberField(data.unique_total);
        break;
      case "analyst.started": state.analyst = "active"; break;
      case "analyst.completed": state.analyst = data.fallback ? "failed" : "completed"; break;
      case "claims.started": state.extraction = "active"; break;
      case "claims.extracted": state.extraction = "completed"; break;
      case "verifier.started": state.verifier = "active"; break;
      case "verifier.completed": state.verifier = "completed"; break;
      case "reflection.started": state.reflection = "active"; break;
      case "reflection.completed": state.reflection = "completed"; break;
      case "budget.updated": usage = data as unknown as Usage; break;
      case "report.started": state.report = "active"; break;
      case "report.completed": state.report = "completed"; break;
      case "run.failed":
      case "run.completed":
        status = data.status as RunStatus;
        if (data.usage) usage = data.usage as Usage;
        settle();
        break;
    }
  }
  return {
    state, plan, usage, status, evidenceCount,
    academicCount: records.size ? [...records.values()].filter((source) => retrievalStage(source) === "academic").length : undefined,
    discoveredCount: records.size || undefined,
  };
}

export function eventStage(event: RunEvent): Stage | undefined {
  const prefix = event.event.split(".")[0];
  if (prefix === "retrieval" && event.data.source) return retrievalStage(String(event.data.source));
  if (prefix === "evidence") return "fusion";
  if (prefix === "claims") return "extraction";
  return stages.find((stage) => stage === prefix);
}

export function describeEvent(item: RunEvent) {
  const data = item.data;
  const n = (value: unknown) => typeof value === "number" ? value.toLocaleString() : "0";
  const source = String(data.source || "").replaceAll("_", " ");
  switch (item.event) {
    case "run.queued": return "Research request queued";
    case "run.started": return "Execution started";
    case "planner.started": return "Planner is analyzing the question";
    case "planner.completed": return `Research plan created · ${data.complexity ?? "unknown"} complexity`;
    case "retrieval.started": return `Retrieval started · ${n(Array.isArray(data.searches) ? data.searches.length : 0)} searches`;
    case "retrieval.completed": return data.error
      ? `${source} search ended · ${String(data.error).replaceAll("_", " ")}`
      : `${source} returned ${n(data.result_count)} records`;
    case "retrieval.error": return `${source} · ${String(data.code).replaceAll("_", " ")}`;
    case "evidence.discovered": return `${n(Array.isArray(data.evidence) ? data.evidence.length : 0)} evidence records discovered`;
    case "evidence.fusion.started": return "Evidence fusion started";
    case "evidence.fused": return `Evidence fused · ${n(data.unique_total)} unique records`;
    case "analyst.started": return data.round ? "Analyst is revising targeted claims" : "Analyst is drafting findings";
    case "analyst.completed": return data.round ? `${n(data.revisions)} claim revisions drafted` : `${n(data.statements)} statements drafted`;
    case "claims.started": return "Claim extraction started";
    case "claims.extracted": return `${n(data.claims)} claims extracted`;
    case "verifier.started": return data.round ? "Verifier is rechecking a claim" : "Verifier is checking cited evidence";
    case "verifier.completed": return data.round ? "Targeted verification completed" : `Verification completed · ${n(data.unsupported)} unsupported`;
    case "reflection.started": return `Reflection round ${n(data.round)} started`;
    case "reflection.completed": return `Reflection round ${n(data.round)} completed · ${n(data.evidence_added)} new or enriched records`;
    case "report.started": return "Report generation started";
    case "report.completed": return "Research report saved";
    case "run.completed": return data.status === "partial" ? "Research ended with a partial report" : "Research completed";
    case "run.failed": return "Research ended with an error";
    case "agent.warning": return String(data.message || "Agent reported a warning");
    case "budget.updated": return "Budget usage updated";
    default: return item.event.replaceAll(".", " ");
  }
}

export class EventStreamParser {
  private buffer = "";

  push(chunk: string): RunEvent[] {
    this.buffer += chunk;
    const blocks = this.buffer.split(/\r?\n\r?\n/);
    this.buffer = blocks.pop() || "";
    const events: RunEvent[] = [];
    for (const block of blocks) {
      const payload = block.split(/\r?\n/).filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).replace(/^ /, "")).join("\n");
      if (!payload) continue;
      try {
        const item = JSON.parse(payload) as RunEvent;
        if (Number.isSafeInteger(item.id) && item.id > 0 && typeof item.event === "string"
            && typeof item.run_id === "string" && item.data && typeof item.data === "object") events.push(item);
      } catch {
        // Ignore a malformed frame and keep processing the rest of the stream.
      }
    }
    return events;
  }
}
