/**
 * tool: getDocument
 * description: Retrieve a document from Google Drive by ID.
 * input: JSON object with shape { documentId: string, fields?: string }
 * output: Document title and body content printed to stdout.
 *
 * example input:
 *   {"documentId": "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms"}
 *
 * example output:
 *   title: My Document
 *   body: Lorem ipsum...
 */

import * as fs from "fs";

interface Input {
  documentId: string;
  fields?: string;
}

async function main() {
  const raw = process.argv[2];
  if (!raw) {
    console.error("error: no input provided. pass JSON as first argument.");
    process.exit(1);
  }

  let input: Input;
  try {
    input = JSON.parse(raw);
  } catch {
    console.error("error: input must be valid JSON");
    process.exit(1);
  }

  if (!input.documentId) {
    console.error("error: documentId is required");
    process.exit(1);
  }

  // In a real tool this would call the Google Drive API.
  // Here we stub it so the wiring can be tested without credentials.
  console.log(`title: Stub Document (id: ${input.documentId})`);
  console.log(`body: This is a stub response. Wire up the Drive API here.`);
  if (input.fields) {
    console.log(`fields requested: ${input.fields}`);
  }
}

main();
