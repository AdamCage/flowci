import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";

import { syncSession } from "../scripts/flowci-mcp.mjs";

const config = {
  projectId: 3,
  bookId: 5,
  vikunjaUrl: "http://localhost:3458",
  bookstackUrl: "http://localhost:6877",
  bookstackWrite: true,
};

const note = {
  session_id: "test-session",
  task_id: 7,
  project_id: 3,
  occurred_at: "2026-11-30T10:00:00+03:00",
  facts: ["Review complete <without HTML>."],
  next_step: "Read the evidence.",
  bookstack: { book_id: 5, title: "Evidence", markdown: "Confirmed." },
  move: { view_id: 11, bucket_id: 17 },
};

async function fixture(t, options = {}) {
  const dir = await mkdtemp(join(tmpdir(), "flowci-sync-"));
  t.after(() => rm(dir, { force: true, recursive: true }));

  const comments = [];
  const pages = [];
  let moved = false;
  const calls = [];
  const vikunja = {
    async tools() {
      return new Set(["tasks_read", "task_comments_list", "task_comments_create", "find_action", "do_action"]);
    },
    async call(tool, args) {
      calls.push(tool === "do_action" ? args.action : tool);
      switch (tool) {
        case "tasks_read":
          return { id: 7, project_id: options.foreignProject ? 2 : 3, done: false,
            buckets: moved ? [{ id: 17, project_view_id: 11 }] : [] };
        case "find_action":
          return { actions: options.noMove ? [] : [{ name: "task_bucket_update" }] };
        case "task_comments_list":
          if (options.extraCommentPage) {
            return args.page === 1 ? { items: [{ comment: "Older" }], total_pages: 2 }
              : { items: comments, total_pages: 2 };
          }
          return { items: comments, total_pages: 1 };
        case "task_comments_create":
          if (options.commentCloses) await options.commentCloses;
          if (!options.commentRejected) comments.push({ id: 19, comment: args.comment });
          if (options.commentRejected || options.lostCommentResponse) throw new Error("write response lost");
          return comments[0];
        case "do_action":
          if (args.action === "buckets_list") {
            assert.equal(args.arguments.project, 3);
            assert.equal(args.arguments.view, 11);
            return { items: options.foreignBucket ? [] : [{ id: 17, project_view_id: 11 }], total_pages: 1 };
          }
          assert.equal(args.action, "task_bucket_update");
          assert.deepEqual(args.arguments, { project: 3, view: 11, bucket: 17, task_id: 7 });
          moved = true;
          return {};
        default:
          throw new Error("Unexpected Vikunja tool " + tool);
      }
    },
  };

  const bookstack = {
    async tools() {
      return new Set(["get_book", "get_page", "get_pages", "create_page"]);
    },
    async call(tool, args) {
      calls.push(tool === "do_action" ? args.action : tool);
      switch (tool) {
        case "get_book": return { id: 5 };
        case "get_pages": return { data: pages.filter((page) => page.name === args.filter.name),
          total: pages.length };
        case "get_page": return pages.find((page) => page.id === args.id);
        case "create_page":
          pages.push({ id: 31, book_id: args.book_id, name: args.name, content: args.markdown });
          return pages[0];
        default:
          throw new Error("Unexpected BookStack tool " + tool);
      }
    },
  };

  return { sync: (input = note, profile = config) => syncSession(input, profile, vikunja, bookstack, dir),
    vikunja, bookstack, calls, comments, pages };
}

test("scoped page, comment and move verify by read-back and replay without writes", async (t) => {
  const f = await fixture(t, { extraCommentPage: true });
  const first = await f.sync();
  assert.deepEqual(first, {
    session_id: note.session_id, bookstack: { id: 31, state: "verified" },
    vikunja: { id: 19, state: "verified" },
    move: { view_id: 11, bucket_id: 17, done: false, state: "verified" },
  });
  assert.match(f.comments[0].comment, /&lt;without HTML&gt;/);
  assert.match(f.comments[0].comment, /href="http:\/\/localhost:6877\/link\/31"/);
  assert.match(f.pages[0].content, /http:\/\/localhost:3458\/tasks\/7/);
  const replay = await f.sync();
  for (const step of ["bookstack", "vikunja", "move"]) assert.equal(replay[step].state, "already_verified");
  for (const tool of ["create_page", "task_comments_create", "task_bucket_update"]) {
    assert.equal(f.calls.filter((entry) => entry === tool).length, 1);
  }
  await assert.rejects(f.sync({ ...note, next_step: "Changed" }), /different payload/);
});

test("lost response verifies the existing comment without creating another", async (t) => {
  const f = await fixture(t, { lostCommentResponse: true, extraCommentPage: true });
  const result = await f.sync();
  assert.equal(result.vikunja.id, 19);
  await f.sync();
  assert.equal(f.comments.length, 1);
});

test("inconclusive comment preserves the verified page and prevents a second dispatch", async (t) => {
  const f = await fixture(t, { commentRejected: true });
  for (let i = 0; i < 2; i++) {
    await assert.rejects(f.sync(), (error) => {
      assert.match(error.message, /vikunja pending/);
      assert.equal(error.partial.bookstack.id, 31);
      return true;
    });
  }
  assert.equal(f.calls.filter((entry) => entry === "task_comments_create").length, 1);
  assert.equal(f.calls.filter((entry) => entry === "task_bucket_update").length, 0);
  assert.equal(f.pages.length, 1);
});

test("wrong project, missing move scope and BookStack reader reject before writes", async (t) => {
  const foreign = await fixture(t, { foreignProject: true });
  await assert.rejects(foreign.sync(), /outside the configured project/);
  const noMove = await fixture(t, { noMove: true });
  await assert.rejects(noMove.sync(), /lacks task_bucket_update/);
  const reader = await fixture(t);
  await assert.rejects(reader.sync(note, { ...config, bookstackWrite: false }), /BOOKSTACK_ENABLE_WRITE=true/);
  const foreignBucket = await fixture(t, { foreignBucket: true });
  await assert.rejects(foreignBucket.sync(), /destination bucket does not belong/);
  for (const f of [foreign, noMove, reader, foreignBucket]) {
    assert.equal(f.comments.length, 0);
    assert.equal(f.pages.length, 0);
  }
});

test("concurrent runs use the same session lock", async (t) => {
  let release;
  const f = await fixture(t, { commentCloses: new Promise((resolve) => { release = resolve; }) });
  const original = f.vikunja.call;
  let entered;
  const writing = new Promise((resolve) => { entered = resolve; });
  f.vikunja.call = (tool, args) => {
    if (tool === "task_comments_create") entered();
    return original(tool, args);
  };
  const started = f.sync();
  await writing;
  try {
    await assert.rejects(f.sync(), /owns this session lock/);
  } finally {
    release();
    await started;
  }
  assert.equal(f.comments.length, 1);
});
