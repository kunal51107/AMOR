import test from "node:test";
import assert from "node:assert/strict";
import { EventStreamParser, projectEvents } from "../lib/events.ts";

const event = (id, name, data = {}) => ({
  id, run_id: "fixture", event: name, timestamp: "2026-12-04T00:00:00Z", data,
});

test("parses split SSE frames with UTF-8, CRLF, replay IDs and heartbeats", () => {
  const first = event(3, "run.started", { text: "λ" });
  const second = event(8, "run.completed", { status: "partial" });
  const parser = new EventStreamParser();
  const frame = `id: 3\r\nevent: run.started\r\ndata: ${JSON.stringify(first)}\r\n\r\n`;
  assert.deepEqual(parser.push(frame.slice(0, -3)), []);
  assert.deepEqual(parser.push(frame.slice(-3) + ": heartbeat\n\ndata: invalid\n\n"), [first]);
  assert.deepEqual(parser.push(`data: ${JSON.stringify(second)}\n\n`), [second]);
});

test("derives completed and skipped nodes from the actual plan and terminal event", () => {
  const output = projectEvents([
    event(1, "run.started"), event(2, "planner.started"),
    event(4, "planner.completed", { retrieval_sources: [], verification_required: false, reflection_limit: 0 }),
    event(5, "analyst.started"), event(6, "analyst.completed"), event(7, "claims.extracted"),
    event(8, "report.completed"), event(10, "run.completed", { status: "completed" }),
  ]);
  assert.equal(output.state.planner, "completed");
  assert.equal(output.state.web, "skipped");
  assert.equal(output.state.verifier, "skipped");
  assert.equal(output.state.report, "completed");
  assert.equal(output.status, "completed");
  assert.equal(output.evidenceCount, undefined);
});

test("distinguishes retrieval failure and reflection re-verification", () => {
  const replay = [
    event(2, "planner.completed", { retrieval_sources: ["crossref", "tavily"], verification_required: true, reflection_limit: 2 }),
    event(3, "retrieval.started", { searches: [{ source: "crossref" }, { source: "tavily" }] }),
    event(4, "retrieval.completed", { source: "tavily", error: "quota_exhausted" }),
    event(5, "evidence.discovered", { evidence: [{ id: "one", source: "crossref" }] }),
    event(6, "retrieval.completed", { source: "crossref", result_count: 1 }),
    event(7, "evidence.fused", { unique_total: 1 }),
    event(8, "verifier.completed"), event(9, "reflection.started"),
    event(10, "verifier.started", { round: 1 }),
  ];
  const active = projectEvents(replay);
  assert.equal(active.state.web, "failed");
  assert.equal(active.state.academic, "completed");
  assert.equal(active.state.reflection, "active");
  assert.equal(active.state.verifier, "active");
  assert.equal(active.academicCount, 1);
  assert.equal(active.evidenceCount, 1);
  const complete = projectEvents([...replay, event(12, "verifier.completed"), event(14, "reflection.completed")]);
  assert.equal(complete.state.reflection, "completed");
  assert.equal(complete.state.verifier, "completed");
});
