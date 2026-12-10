import assert from "node:assert/strict";
import {
  buildUnitAlignment,
  displayChapterHeading,
  parseReaderBlocks,
} from "../components/book/readerBlocks.ts";

const PERRAULT_FR = [
  "Charles Perrault",
  "",
  "Le petit chaperon rouge",
  "",
  "Il était une fois une petite fille de village.",
  "",
  '- Demeure-t-elle bien loin ? lui dit le Loup.',
  "",
  '- Oh oui, dit le Petit Chaperon rouge.',
].join("\n");

// Intentionally has 4 blocks instead of 5 (unequal paragraph count!)
const PERRAULT_VI_MERGED = [
  "Charles Perrault",
  "",
  "Cô Bé Quàng Khăn Đỏ",
  "",
  "Ngày xửa ngày xưa có một cô bé ở làng nọ.",
  "",
  '- Bà ngoại cháu ở có xa không? - Sói hỏi. - Ồ có chứ ạ, Cô bé đáp.',
].join("\n");

const PERRAULT_VI_MATCHED = [
  "Charles Perrault",
  "",
  "Cô Bé Quàng Khăn Đỏ",
  "",
  "Ngày xửa ngày xưa có một cô bé ở làng nọ.",
  "",
  "- Bà ngoại cháu ở có xa không? - Sói hỏi.",
  "",
  "- Ồ có chứ ạ, Cô bé đáp.",
].join("\n");

// 1. Metadata, title, dialogue preservation
const origBlocks = parseReaderBlocks(PERRAULT_FR, "u1:orig");
assert.equal(origBlocks.length, 5);
assert.equal(origBlocks[0].kind, "heading");
assert.equal(origBlocks[0].text, "Charles Perrault");
assert.equal(origBlocks[1].kind, "heading");
assert.equal(origBlocks[1].text, "Le petit chaperon rouge");
assert.equal(origBlocks[2].kind, "paragraph");
assert.equal(origBlocks[3].kind, "dialogue");
assert.equal(origBlocks[4].kind, "dialogue");

// 2. Unequal paragraph counts in Parallel mode MUST NOT collapse into a single joined paragraph
const unequalParallel = buildUnitAlignment("u1", PERRAULT_FR, PERRAULT_VI_MERGED, "parallel");
assert.equal(unequalParallel.alignedBy, "unit");
assert.equal(unequalParallel.rows.length, 1);
assert.equal(unequalParallel.rows[0].origBlocks.length, 5);
assert.equal(unequalParallel.rows[0].transBlocks.length, 4);
assert.equal(unequalParallel.rows[0].origBlocks[0].text, "Charles Perrault");
assert.equal(unequalParallel.rows[0].transBlocks[1].text, "Cô Bé Quàng Khăn Đỏ");

// 3. Equal paragraph counts in Parallel mode align 1-to-1 by paragraph
const matchedParallel = buildUnitAlignment("u1", PERRAULT_FR, PERRAULT_VI_MATCHED, "parallel");
assert.equal(matchedParallel.alignedBy, "paragraph");
assert.equal(matchedParallel.rows.length, 5);
assert.equal(matchedParallel.rows[1].origBlocks[0].text, "Le petit chaperon rouge");
assert.equal(matchedParallel.rows[1].transBlocks[0].text, "Cô Bé Quàng Khăn Đỏ");

// 4. Mode switching preserves exact same blocks
const origMode = buildUnitAlignment("u1", PERRAULT_FR, PERRAULT_VI_MERGED, "original");
const viMode = buildUnitAlignment("u1", PERRAULT_FR, PERRAULT_VI_MERGED, "vietnamese");
assert.deepEqual(origMode.rows[0].origBlocks.map((b) => b.text), unequalParallel.rows[0].origBlocks.map((b) => b.text));
assert.deepEqual(viMode.rows[0].transBlocks.map((b) => b.text), unequalParallel.rows[0].transBlocks.map((b) => b.text));

// 5. Generic "Section 1" heading falls back to verified book title
assert.equal(displayChapterHeading("Section 1", "Le petit chaperon rouge", 1), "Le petit chaperon rouge");
assert.equal(displayChapterHeading("Chương 2: Khu rừng", "Le petit chaperon rouge", 3), "Chương 2: Khu rừng");

console.log("readerBlocks.test.mjs: all assertions passed");
