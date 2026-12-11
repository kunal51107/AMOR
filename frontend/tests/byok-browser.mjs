import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { chromium } from "playwright";

const baseURL = process.env.AMOR_TEST_URL || "http://127.0.0.1:3000";
const output = path.join(process.cwd(), ".next", "browser-tests");
await fs.mkdir(output, { recursive: true });
const browser = await chromium.launch({
  ...(process.platform === "win32" ? { channel: "msedge" } : {}),
  ...(process.env.AMOR_BROWSER_CHANNEL ? { channel: process.env.AMOR_BROWSER_CHANNEL } : {}),
});
const context = await browser.newContext({ baseURL, viewport: { width: 1440, height: 940 },
  permissions: ["clipboard-read", "clipboard-write"], reducedMotion: "reduce", acceptDownloads: true });
const page = await context.newPage();
const email = `ui-${randomUUID()}@example.com`;
const password = randomUUID();
const errors = [];
page.on("pageerror", (error) => errors.push(error.message));

async function submit(query, onWorkspaceOpen) {
  await page.getByRole("textbox", { name: "Research question" }).fill(query);
  const submitted = page.waitForResponse((response) => response.request().method() === "POST" &&
    new URL(response.url()).pathname === "/backend/api/v1/research");
  await page.getByRole("button", { name: "Start research" }).click();
  const response = await submitted;
  assert.equal(response.status(), 202, await response.text());
  await page.waitForURL(/\/workspace\/[0-9a-f-]+$/);
  await onWorkspaceOpen?.();
  const record = await response.json();
  await page.getByText("Event history loaded", { exact: true }).waitFor({ timeout: 30000 });
  const run = await (await context.request.get(`/backend/api/v1/research/${record.id}`)).json();
  assert.equal(run.status, "completed");
  return record;
}

try {
  await page.goto("/");
  await page.getByRole("button", { name: "Create an account" }).click();
  await page.getByLabel("Email address").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Create account", exact: true }).click();
  await page.getByRole("heading", { name: "Your research engine. Your intelligence." }).waitFor();
  assert.equal(await page.getByRole("button", { name: /Google Gemini|Claude|Grok|OpenAI/ }).count(), 4);
  await page.getByRole("button", { name: /^OpenAI/ }).click();
  await page.getByText(/billed separately from ChatGPT/).waitFor();
  await page.getByLabel("Model identifier").fill("fixture-custom-model");
  await page.getByLabel("OpenAI API key", { exact: true }).fill("fixture-only-bad-credentials");
  await page.getByRole("button", { name: "Show API key" }).click();
  assert.equal(await page.getByLabel("OpenAI API key", { exact: true }).getAttribute("type"), "text");
  await page.getByRole("button", { name: "Hide API key" }).click();
  await page.getByRole("button", { name: "Test and connect", exact: true }).click();
  await page.getByRole("alert").filter({ hasText: "rejected this key" }).waitFor();
  await page.getByLabel("OpenAI API key", { exact: true }).fill("fixture-only-good-model");
  await page.screenshot({ path: path.join(output, "onboarding.png"), fullPage: true });
  await page.getByRole("button", { name: "Test and connect", exact: true }).click();
  await page.getByLabel("Tavily API key", { exact: true }).fill("fixture-only-good-search");
  await page.getByRole("button", { name: "Test and connect Tavily" }).click();
  await page.getByRole("heading", { name: "Connection summary" }).waitFor();
  await page.getByText("Academic retrieval · Available", { exact: true }).waitFor();
  await page.getByRole("button", { name: "Launch AMOR Research Studio" }).click();
  await page.getByRole("heading", { name: "Follow the evidence." }).waitFor();
  assert.equal(await page.getByRole("combobox", { name: "Research mode" }).inputValue(), "live");
  const live = await submit("What is our name?");
  assert.equal(live.provider, "openai");
  await page.getByRole("link", { name: "Read report" }).click();
  await page.getByText(/Fixture received an isolated answer/).first().waitFor();

  await page.getByRole("link", { name: "Provider connections", exact: true }).click();
  await page.getByText("fixture-custom-model", { exact: true }).waitFor();
  assert.equal(await page.getByLabel("OpenAI API key", { exact: true }).inputValue(), "");
  await page.getByLabel("Model identifier").fill("fixture-revised-model");
  await page.getByRole("button", { name: "Validate and update model" }).click();
  await page.getByText("fixture-revised-model", { exact: true }).waitFor();
  await page.screenshot({ path: path.join(output, "connections.png"), fullPage: true });
  await page.getByRole("link", { name: "Research home", exact: true }).click();
  await page.getByRole("heading", { name: "Follow the evidence." }).waitFor();
  await page.getByRole("combobox", { name: "Research mode" }).selectOption("mock");
  await page.reload();
  await page.getByRole("heading", { name: "Follow the evidence." }).waitFor();
  assert.equal(await page.getByRole("combobox", { name: "Research mode" }).inputValue(), "mock");

  const cursorReplay = [];
  const streamPattern = /\/backend\/api\/v1\/research\/[^/]+\/events(?:\?|$)/;
  const detailsPattern = /\/backend\/api\/v1\/research\/[0-9a-f-]{36}$/;
  const firstStream = Promise.withResolvers();
  const runDetails = Promise.withResolvers();
  let streamReady = false;
  await page.route(detailsPattern, async (route) => {
    await runDetails.promise;
    await route.continue();
  });
  await page.route(streamPattern, async (route) => {
    await firstStream.promise;
    if (!streamReady) return route.fulfill({ status: 503, json: { detail: "Temporary event stream interruption" } });
    const last = route.request().headers()["last-event-id"];
    if (last) { cursorReplay.push(last); return route.continue(); }
    const stream = await route.fetch();
    const first = (await stream.text()).split("\n\n")[0];
    assert.match(first, /run\.queued/);
    await route.fulfill({ status: 200, contentType: "text/event-stream", body: first + "\n\n" });
  });
  const mock = await submit("Find research studies on lead-acid cycle life and energy density.", async () => {
    try {
      await page.getByText("Connecting to event stream", { exact: true }).waitFor();
      const graph = page.getByLabel("Research workflow graph");
      await graph.getByText("Planner", { exact: true }).waitFor();
      const initialGraph = await graph.elementHandle();
      firstStream.resolve();
      await page.getByRole("alert").filter({ hasText: "Temporary event stream interruption" }).waitFor();
      assert(await initialGraph.evaluate((element) => element.isConnected), "Temporary stream errors should keep the execution graph mounted");
    } finally {
      streamReady = true;
      firstStream.resolve();
      runDetails.resolve();
    }
  });
  await page.getByLabel("Research workflow graph").getByText("Planner", { exact: true }).waitFor();
  assert.equal(mock.provider, "mock");
  assert(cursorReplay.some((cursor) => Number(cursor) > 0));
  assert.equal(await page.getByText("Research request queued", { exact: true }).count(), 1);
  await page.unroute(streamPattern);
  await page.unroute(detailsPattern);
  await page.reload();
  await page.getByText("Event history loaded", { exact: true }).waitFor();
  await page.getByRole("link", { name: "Read report" }).click();
  await page.getByRole("button", { name: /^Citation / }).first().click();
  await page.getByRole("dialog", { name: "Evidence details" }).waitFor();
  await page.getByRole("link", { name: "Original source" }).waitFor();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: /^Inspect claim/ }).first().click();
  await page.getByRole("dialog", { name: "Claim details" }).waitFor();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Copy", exact: true }).click();
  assert.match(await page.evaluate(() => navigator.clipboard.readText()), /AMOR research report/);
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Markdown", exact: true }).click();
  assert((await download).suggestedFilename().endsWith(".md"));
  assert((await page.pdf({ path: path.join(output, "report.pdf") })).length > 3000);
  await page.getByRole("link", { name: "Open evidence explorer" }).click();
  await page.getByRole("textbox", { name: "Search evidence" }).fill("zzz-no-result");
  await page.getByText("No matching records", { exact: true }).waitFor();
  await page.getByRole("textbox", { name: "Search evidence" }).fill("");
  await page.getByRole("button", { name: "Relationships", exact: true }).click();
  await page.getByRole("heading", { name: "Evidence relationships" }).waitFor();
  await page.getByRole("link", { name: "History", exact: true }).click();
  await page.getByRole("link", { name: "What is our name?", exact: true }).waitFor();

  for (const width of [390, 768, 1024, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    for (const route of ["/", "/connections", "/settings", `/reports/${mock.id}`, `/evidence/${mock.id}`, `/workspace/${mock.id}`, "/history"]) {
      await page.goto(route);
      await page.getByRole("heading", { level: 1 }).waitFor();
      const actual = await page.evaluate(() => document.documentElement.scrollWidth);
      assert(actual <= width, `${route} overflows at ${width}px with content width ${actual}px`);
    }
  }
  await page.goto("/settings");
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await page.getByRole("heading", { name: "Sign in", exact: true }).waitFor();
  assert.equal((await context.request.get(`/backend/api/v1/research/${mock.id}`)).status(), 401);
  await page.getByLabel("Email address").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByRole("link", { name: "History", exact: true }).click();
  await page.getByRole("link", { name: "What is our name?", exact: true }).waitFor();
  assert.deepEqual(errors, []);
  console.log("Verified account onboarding, key masking and failure, AI/Tavily connections, model update, Live and Mock research, execution graph during SSE recovery, SSE replay, citations, exports, history, logout, and seven responsive views.");
} catch (error) {
  await page.screenshot({ path: path.join(output, "failure.png"), fullPage: true }).catch(() => {});
  throw error;
} finally {
  await browser.close();
}
