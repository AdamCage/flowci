import { createHash } from "node:crypto";
import { mkdir, readFile, unlink, writeFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const sessionIdPattern = /^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$/;
const root = fileURLToPath(new URL("..", import.meta.url));
const vikunjaRead = ["projects_read", "tasks_read", "tasks_list", "task_comments_list"];
const bookstackRead = ["get_book", "get_page", "get_pages"];

class FlowError extends Error {}

function requireCondition(condition, message) {
  if (!condition) throw new FlowError(message);
}

function positiveInteger(value) {
  return Number.isSafeInteger(value) && value > 0;
}

function shortText(value, limit) {
  return typeof value === "string" && value.length <= limit && value.trim().length > 0;
}

function validateNote(note, config) {
  requireCondition(note && typeof note === "object" && typeof note.session_id === "string" &&
    sessionIdPattern.test(note.session_id), "session_id must contain 1–64 ASCII letters, digits, hyphens or underscores");
  requireCondition(typeof note.occurred_at === "string" &&
    /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)$/.test(note.occurred_at) &&
    Number.isFinite(Date.parse(note.occurred_at)), "occurred_at must be an RFC 3339 timestamp with offset");
  requireCondition(positiveInteger(note.task_id), "task_id must be a positive integer");
  requireCondition(positiveInteger(note.project_id) && note.project_id === config.projectId,
    "project_id must match FLOWCI_PROJECT_ID");
  requireCondition(Array.isArray(note.facts) && note.facts.length > 0 && note.facts.length <= 20 &&
    note.facts.every((fact) => shortText(fact, 1000)), "facts must contain 1–20 short nonempty strings");
  requireCondition(shortText(note.next_step, 2000), "next_step must be a nonempty string of up to 2000 characters");

  if (note.bookstack !== undefined) {
    const page = note.bookstack;
    requireCondition(config.bookstackWrite && positiveInteger(config.bookId) &&
      page && page.book_id === config.bookId, "BookStack write requires BOOKSTACK_ENABLE_WRITE=true and matching FLOWCI_BOOK_ID");
    requireCondition(shortText(page.title, 150) && !/[\r\n]/.test(page.title) &&
      shortText(page.markdown, 50000), "BookStack requires a one-line title and Markdown content");
  }

  if (note.move !== undefined) {
    requireCondition(note.move && positiveInteger(note.move.view_id) && positiveInteger(note.move.bucket_id),
      "move requires positive view_id and bucket_id");
  }

  // Canonicalize known fields so rearranging JSON keys preserves the session identity.
  return {
    session_id: note.session_id,
    occurred_at: note.occurred_at,
    task_id: note.task_id,
    project_id: note.project_id,
    facts: note.facts,
    next_step: note.next_step,
    ...(note.bookstack && {
      bookstack: { book_id: note.bookstack.book_id, title: note.bookstack.title, markdown: note.bookstack.markdown },
    }),
    ...(note.move && { move: { view_id: note.move.view_id, bucket_id: note.move.bucket_id } }),
  };
}

function endpoint(value, name) {
  let url;
  try {
    url = new URL(value);
  } catch {
    throw new FlowError(name + " must be an absolute HTTP(S) URL");
  }
  requireCondition(["http:", "https:"].includes(url.protocol) && !url.username && !url.password &&
    !url.search && !url.hash, name + " must be an HTTP(S) URL without credentials, query or fragment");
  return url.href.replace(/\/+$/, "");
}

function configuration(env) {
  for (const key of ["VIKUNJA_TOKEN", "BOOKSTACK_TOKEN_ID", "BOOKSTACK_TOKEN_SECRET"]) {
    requireCondition(Boolean(env[key]?.trim()), key + " is required");
  }
  requireCondition([undefined, "true", "false"].includes(env.BOOKSTACK_ENABLE_WRITE),
    "BOOKSTACK_ENABLE_WRITE must be true or false");
  return {
    vikunjaUrl: endpoint(env.VIKUNJA_URL, "VIKUNJA_URL"),
    vikunjaToken: env.VIKUNJA_TOKEN,
    bookstackUrl: endpoint(env.BOOKSTACK_BASE_URL, "BOOKSTACK_BASE_URL"),
    bookstackTokenId: env.BOOKSTACK_TOKEN_ID,
    bookstackTokenSecret: env.BOOKSTACK_TOKEN_SECRET,
    bookstackWrite: env.BOOKSTACK_ENABLE_WRITE === "true",
    projectId: Number(env.FLOWCI_PROJECT_ID),
    bookId: Number(env.FLOWCI_BOOK_ID),
  };
}

async function connect(transport, service) {
  const client = new Client({ name: "flowci-lean-mcp", version: "0.1.0" });
  try {
    await client.connect(transport, { timeout: 12000 });
  } catch {
    await client.close().catch(() => {});
    throw new FlowError("Unable to connect to " + service + " MCP");
  }
  return {
    async call(name, args) {
      try {
        const reply = await client.callTool({ name, arguments: args }, undefined, { timeout: 20000 });
        if (reply.isError) throw new Error("tool rejected request");
        if (reply.structuredContent !== undefined) return reply.structuredContent;
        return JSON.parse(reply.content.find((entry) => entry.type === "text").text);
      } catch {
        throw new FlowError(service + " MCP call failed: " + name);
      }
    },
    async tools() {
      const names = new Set();
      let cursor;
      do {
        let page;
        try {
          page = await client.listTools(cursor ? { cursor } : {}, { timeout: 12000 });
        } catch {
          throw new FlowError("Unable to enumerate " + service + " MCP tools");
        }
        for (const tool of page.tools) names.add(tool.name);
        cursor = page.nextCursor;
      } while (cursor);
      return names;
    },
    close: () => client.close(),
  };
}

function requireTools(names, expected) {
  for (const name of expected) requireCondition(names.has(name), "Required MCP tool unavailable: " + name);
}

async function readTask(vikunja, note, buckets = false) {
  const fields = ["id", "project_id", "done"];
  if (buckets) fields.push("buckets");
  const task = await vikunja.call("tasks_read", {
    task: note.task_id,
    fields,
    ...(buckets && { expand: ["buckets"] }),
  });
  requireCondition(task.id === note.task_id && task.project_id === note.project_id,
    "Vikunja task is outside the configured project");
  return task;
}

function escapeHtml(text) {
  return text.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;").replaceAll("'", "&#39;");
}

async function readMarkerComment(vikunja, note, marker, digest) {
  const found = [];
  let page = 1;
  let total;
  do {
    const result = await vikunja.call("task_comments_list", { task: note.task_id, page, per_page: 50 });
    requireCondition(Array.isArray(result.items) && Number.isSafeInteger(result.total_pages) &&
      result.total_pages >= 0, "Unexpected Vikunja comment listing");
    total = result.total_pages;
    for (const item of result.items) {
      if (typeof item.comment !== "string") continue;
      if (!item.comment.includes("<p>" + marker + "</p>")) continue;
      requireCondition(item.comment.includes("<p>" + digest + "</p>") && positiveInteger(item.id),
        "Vikunja session marker already exists with a different payload");
      found.push(item);
    }
    page += 1;
  } while (page <= total);
  requireCondition(found.length <= 1, "Multiple Vikunja comments carry this session marker");
  return found[0] && { id: found[0].id };
}

async function readMarkerPage(bookstack, note, name, marker, digest) {
  const found = [];
  let offset = 0;
  let total;
  do {
    const result = await bookstack.call("get_pages", {
      book_id: note.bookstack.book_id,
      filter: { name },
      count: 50,
      offset,
    });
    requireCondition(Array.isArray(result.data) && Number.isSafeInteger(result.total) && result.total >= 0 &&
      (result.data.length > 0 || offset >= result.total), "Unexpected BookStack page listing");
    total = result.total;
    for (const item of result.data) {
      if (item.name !== name || !positiveInteger(item.id)) continue;
      const page = await bookstack.call("get_page", { id: item.id, format: "markdown", limit: 51000 });
      requireCondition(page.id === item.id && page.book_id === note.bookstack.book_id &&
        typeof page.content === "string", "BookStack page does not match the configured book");
      const body = page.content.replaceAll("\r\n", "\n");
      requireCondition(body.startsWith(marker + "\n\n" + digest + "\n\n"),
        "BookStack page already exists with a different session payload");
      found.push(item);
    }
    offset += result.data.length;
  } while (offset < total);
  requireCondition(found.length <= 1, "Multiple BookStack pages carry this session marker");
  return found[0] && { id: found[0].id };
}

async function verifyDestination(vikunja, note) {
  const catalog = await vikunja.call("find_action", { action: "task_bucket_update" });
  requireCondition(catalog.actions?.some(({ name }) => name === "task_bucket_update"),
    "Vikunja token lacks task_bucket_update");
  const { view_id, bucket_id } = note.move;
  for (let page = 1; ; page += 1) {
    const result = await vikunja.call("do_action", {
      action: "buckets_list",
      arguments: { project: note.project_id, view: view_id, page, per_page: 50, fields: ["id", "project_view_id"] },
    });
    requireCondition(Array.isArray(result.items) && Number.isSafeInteger(result.total_pages) &&
      result.total_pages >= 0, "Unexpected Vikunja bucket listing");
    if (result.items.some((bucket) => bucket.id === bucket_id && bucket.project_view_id === view_id)) return;
    if (page >= result.total_pages) break;
  }
  throw new FlowError("Vikunja destination bucket does not belong to the configured project and view");
}

async function readJson(path) {
  try {
    return JSON.parse(await readFile(path, "utf8"));
  } catch (error) {
    if (error.code === "ENOENT") return undefined;
    throw error;
  }
}

async function writeJson(path, value) {
  await writeFile(path, JSON.stringify(value) + "\n", { flag: "wx", mode: 0o600, flush: true });
}

async function confirmStep(dir, step, readBack, dispatch) {
  const receiptPath = join(dir, step + ".receipt.json");
  const receipt = await readJson(receiptPath);
  if (receipt) return { ...receipt, state: "already_verified" };
  const attemptPath = join(dir, step + ".attempt.json");
  const found = await readBack();
  if (found) {
    await writeJson(receiptPath, found);
    return { ...found, state: "verified" };
  }
  requireCondition(!(await readJson(attemptPath)), step + " pending: earlier write was not verified");
  await writeJson(attemptPath, { time: new Date().toISOString() });

  // A lost response can still leave a successful write. Always verify before deciding.
  await dispatch().catch(() => {});
  let result;
  try {
    result = await readBack();
  } catch {
    throw new FlowError(step + " pending: read-back failed after the write attempt");
  }
  requireCondition(result, step + " pending: write was not verified");
  await writeJson(receiptPath, result);
  return { ...result, state: "verified" };
}

export async function syncSession(rawNote, config, vikunja, bookstack, stateRoot) {
  const note = validateNote(rawNote, config);
  // Use one lock across case variants on case-insensitive and case-sensitive filesystems.
  const dir = join(stateRoot, "session-" + note.session_id.toLowerCase());
  await mkdir(dir, { recursive: true, mode: 0o700 });
  const lockPath = join(dir, "lock.json");
  try {
    await writeJson(lockPath, { pid: process.pid, time: new Date().toISOString() });
  } catch (error) {
    if (error.code === "EEXIST") throw new FlowError("Another sync owns this session lock");
    throw error;
  }

  const result = { session_id: note.session_id };
  try {
    const hash = createHash("sha256").update(JSON.stringify({
      note,
      vikunja: config.vikunjaUrl,
      ...(note.bookstack && { bookstack: config.bookstackUrl }),
    })).digest("hex");
    const bindingPath = join(dir, "binding.json");
    const binding = await readJson(bindingPath);
    requireCondition(!binding || binding.hash === hash, "This session_id is already bound to a different payload");

    const marker = "FlowCI session: " + note.session_id;
    const digest = "FlowCI SHA256: " + hash;
    requireTools(await vikunja.tools(), ["tasks_read", "task_comments_list", "task_comments_create",
      ...(note.move ? ["find_action", "do_action"] : [])]);
    if (note.bookstack) requireTools(await bookstack.tools(), ["get_book", "get_page", "get_pages", "create_page"]);

    await readTask(vikunja, note, Boolean(note.move));
    if (note.move && !(await readJson(join(dir, "move.receipt.json")))) {
      await verifyDestination(vikunja, note);
    }
    if (note.bookstack) {
      const book = await bookstack.call("get_book", { id: note.bookstack.book_id });
      requireCondition(book.id === note.bookstack.book_id, "BookStack book is unavailable");
    }
    if (!binding) await writeJson(bindingPath, { hash, project_id: note.project_id, task_id: note.task_id });

    const taskUrl = config.vikunjaUrl + "/tasks/" + note.task_id;
    if (note.bookstack) {
      const name = note.bookstack.title + " [FlowCI " + note.session_id + "]";
      const markdown = [marker, digest, "Vikunja: " + taskUrl, note.bookstack.markdown].join("\n\n");
      result.bookstack = await confirmStep(dir, "bookstack", () => readMarkerPage(bookstack, note, name, marker, digest),
        () => bookstack.call("create_page", { name, book_id: note.bookstack.book_id, markdown }));
    }

    const lines = [marker, digest, note.occurred_at, ...note.facts, "Следующий шаг: " + note.next_step];
    const paragraphs = lines.map((line) => "<p>" + escapeHtml(line) + "</p>");
    if (result.bookstack) {
      const href = escapeHtml(config.bookstackUrl + "/link/" + result.bookstack.id);
      paragraphs.push('<p><a href="' + href + '">BookStack</a></p>');
    }
    const comment = paragraphs.join("\n");
    result.vikunja = await confirmStep(dir, "vikunja", () => readMarkerComment(vikunja, note, marker, digest),
      () => vikunja.call("task_comments_create", { task: note.task_id, comment }));

    if (note.move) {
      const location = async () => {
        const task = await readTask(vikunja, note, true);
        const bucket = task.buckets?.find(({ id, project_view_id }) =>
          id === note.move.bucket_id && project_view_id === note.move.view_id);
        return bucket && { view_id: note.move.view_id, bucket_id: bucket.id, done: task.done };
      };
      result.move = await confirmStep(dir, "move", location, () => vikunja.call("do_action", {
        action: "task_bucket_update",
        arguments: {
          project: note.project_id,
          view: note.move.view_id,
          bucket: note.move.bucket_id,
          task_id: note.task_id,
        },
      }));
    }
    return result;
  } catch (error) {
    if (Object.keys(result).length > 1) error.partial = result;
    throw error;
  } finally {
    await unlink(lockPath);
  }
}

async function check(config, vikunja, bookstack) {
  const vikunjaTools = await vikunja.tools();
  const bookstackTools = await bookstack.tools();
  requireTools(vikunjaTools, vikunjaRead);
  requireTools(bookstackTools, bookstackRead);
  if (config.bookstackWrite) requireTools(bookstackTools, ["create_page"]);
  if (positiveInteger(config.projectId)) {
    const project = await vikunja.call("projects_read", { id: config.projectId, fields: ["id"] });
    requireCondition(project.id === config.projectId, "Vikunja project is unavailable");
    await vikunja.call("tasks_list", { per_page: 1, page: 1, fields: ["id", "project_id"],
      filter: "project_id = " + config.projectId });
  }
  if (positiveInteger(config.bookId)) {
    const book = await bookstack.call("get_book", { id: config.bookId });
    requireCondition(book.id === config.bookId, "BookStack book is unavailable");
  } else {
    await bookstack.call("get_books", { count: 1, offset: 0 });
  }
  return {
    vikunja: { connected: true, tools: [...vikunjaTools].sort() },
    bookstack: { connected: true, tools: [...bookstackTools].sort() },
  };
}

async function main() {
  const [action, path, ...extra] = process.argv.slice(2);
  requireCondition(extra.length === 0 && ((action === "check" && !path) || (action === "sync" && path)),
    "Usage: flowci-mcp.mjs check | sync <note.json>");
  const config = configuration(process.env);
  let note;
  if (action === "sync") {
    try {
      note = JSON.parse((await readFile(path, "utf8")).replace(/^\uFEFF/, ""));
    } catch {
      throw new FlowError("Unable to read session JSON");
    }
    note = validateNote(note, config);
  }

  let vikunja;
  let bookstack;
  try {
    vikunja = await connect(new StreamableHTTPClientTransport(new URL(config.vikunjaUrl + "/api/v2/mcp"), {
      requestInit: { headers: { Authorization: "Bearer " + config.vikunjaToken }, redirect: "error" },
    }), "Vikunja");
    bookstack = await connect(new StdioClientTransport({
      command: process.execPath,
      args: [join(root, "node_modules", "bookstack-mcp", "dist", "index.js")],
      env: {
        BOOKSTACK_BASE_URL: config.bookstackUrl,
        BOOKSTACK_TOKEN_ID: config.bookstackTokenId,
        BOOKSTACK_TOKEN_SECRET: config.bookstackTokenSecret,
        BOOKSTACK_ENABLE_WRITE: String(config.bookstackWrite),
      },
      stderr: "ignore",
    }), "BookStack");

    const result = action === "check"
      ? await check(config, vikunja, bookstack)
      : await syncSession(note, config, vikunja, bookstack, resolve(".flowci/lean-mcp"));
    console.log(JSON.stringify(result, null, 2));
  } finally {
    await Promise.allSettled([vikunja?.close(), bookstack?.close()]);
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch((error) => {
    if (error.partial) console.log(JSON.stringify({ ...error.partial, state: "incomplete" }, null, 2));
    console.error(error instanceof FlowError ? error.message : "FlowCI stopped because of a local or MCP error");
    process.exitCode = 1;
  });
}
