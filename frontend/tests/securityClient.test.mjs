import "./ts-loader.mjs";
import assert from "node:assert/strict";
import test from "node:test";

const { extractApiErrorMessage, extractFilenameFromContentDisposition } = await import(
  "@/lib/api/client"
);

test("extractFilenameFromContentDisposition strips path traversal and unsafe chars", () => {
  assert.equal(
    extractFilenameFromContentDisposition('attachment; filename="../../etc/passwd"', "fallback.pdf"),
    "passwd",
  );
  assert.equal(
    extractFilenameFromContentDisposition('attachment; filename="..\\..\\evil.pdf"', "fallback.pdf"),
    "evil.pdf",
  );
  assert.equal(
    extractFilenameFromContentDisposition("attachment; filename*=UTF-8''..%2F..%2Fsecret.pdf", "fallback.pdf"),
    "secret.pdf",
  );
  assert.equal(
    extractFilenameFromContentDisposition('attachment; filename=".."', "fallback.pdf"),
    "fallback.pdf",
  );
  assert.equal(
    extractFilenameFromContentDisposition('attachment; filename="INFY_2026-12-08.pdf"', "fallback.pdf"),
    "INFY_2026-12-08.pdf",
  );
});

test("extractApiErrorMessage handles opaque 500 and structured 422 payloads safely", () => {
  assert.equal(
    extractApiErrorMessage({ detail: "Internal server error." }, 500),
    "Internal server error.",
  );
  assert.equal(extractApiErrorMessage(null, 502), "Request failed with HTTP 502");
});
