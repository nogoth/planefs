/**
 * tool: getDocument
 * description: Retrieve a document from Google Drive by ID.
 * interface:
 *   getDocument <documentId> [--fields <fields>]
 * output: Document title and body content printed to stdout.
 *
 * example:
 *   getDocument 1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms
 *   getDocument 1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms --fields title,body
 */

import { Command } from "commander";

const program = new Command();

program
  .name("getDocument")
  .description("Retrieve a document from Google Drive by ID.")
  .argument("<documentId>", "The Google Drive document ID")
  .option("--fields <fields>", "Comma-separated list of fields to return")
  .action(async (documentId: string, options: { fields?: string }) => {
    // In a real tool this would call the Google Drive API.
    // Here we stub it so the wiring can be tested without credentials.
    console.log(`title: Stub Document (id: ${documentId})`);
    console.log(`body: This is a stub response. Wire up the Drive API here.`);
    if (options.fields) {
      console.log(`fields requested: ${options.fields}`);
    }
  });

program.parse();
