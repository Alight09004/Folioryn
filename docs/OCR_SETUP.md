# D1.1 OCR: development setup and verification

This is a private development feature. Configure a verified `folioryn-dev` Neon endpoint, `STORAGE_BACKEND=local`, a separate `QDRANT_PATH`, and `LLM_PROVIDER=ollama` before any write. Do not run migration or smoke tests on Primary, production R2, or production Qdrant.

## System dependencies

The Windows pilot used [Tesseract 5.5.3](https://github.com/tesseract-ocr/tesseract/releases/tag/5.5.3) (Apache-2.0), obtained from its official Windows release. The installer SHA-256 was `BEE9E3434BD94FD65387D9BE28CD467A41F61B1275383B55B0F59A1331270AE4`, cross-checked against the [winget manifest](https://github.com/microsoft/winget-pkgs/blob/master/manifests/t/tesseract-ocr/tesseract/5.5.3/tesseract-ocr.tesseract.installer.yaml). It was extracted into ignored `backend/data/tools/` without running an installer or changing system PATH. Language data `eng`, `vie`, `fra`, `osd` came from pinned [tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast) commit `87416418657359cb625c412a48b6e1d6d41c29bd`. No full language pack was downloaded. OCR remains local; source images are not sent to an external service.

`pypdfium2==5.15.2` is pinned in `backend/requirements.txt` for rendering; [pypdfium2](https://github.com/pypdfium2-team/pypdfium2) distributes PDFium under Apache/BSD-compatible terms. `pdfplumber` remains the native-text extractor. Python 3.14.8 on Windows x64 passed the local pilot. Linux deployment requires its own package and resource validation.

Set `OCR_TESSERACT_EXE` and `OCR_TESSDATA_DIR` to absolute local paths in ignored `backend/.env`; see `backend/.env.example`. Do not put credentials in either path. Confirm `tesseract --version` and `--list-langs` using those explicit paths. The worker refuses OCR pages if the executable is unavailable; native-text PDFs can still be parsed. The default page render is 180 DPI with a 14-million-pixel and 6000-pixel-side cap, 24 MiB rendered PNG cap, 90-second OCR timeout, one OCR page at a time, and a 2 MiB checkpoint artifact cap. These are Dev resource guards rather than a secure PDF sandbox.

## Migration and startup

After verifying both database URL endpoint identities and the expected branch, apply `0008_page_extraction` through the repository Alembic guard on the **direct Dev endpoint only**. Primary is not part of this procedure. Migration 0008 creates `extraction_runs` and `extraction_pages`; it preserves all existing tables and translations. The existing 0006–0007 revisions must already be applied.

Open separate PowerShell terminals:

```powershell
cd D:\NovelMind-AI\backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

```powershell
cd D:\NovelMind-AI\backend
.\.venv\Scripts\python.exe -m app.ingestion_worker
```

```powershell
cd D:\NovelMind-AI\backend
.\.venv\Scripts\python.exe -m app.worker
```

```powershell
cd D:\NovelMind-AI\frontend
npm.cmd run dev -- --hostname 127.0.0.1 --port 3000
```

Ollama must be running locally with the configured model for translation/chat. Open `http://127.0.0.1:3000`; API health is `http://127.0.0.1:8000/health`. A previously blocked owner-scoped PDF with no canonical source can use `POST /ingestion/jobs/{job_id}/retry`. The retry checks ownership, state, attempt budget, and absence of existing source before queuing. It does not create another Book or remove original data.

## Quality, recovery, and tests

Each PDF page is classified independently. Native text is kept when usable; scanned or meaningful image regions are OCRed; uncertain overlap, low confidence, or empty OCR output is flagged. OCR TSV confidence is a signal, not a correctness measure. A page with unresolved extraction uncertainty cannot reach READY through free-text review acceptance. Checkpoint rows and private JSON artifacts are hashed and reused after worker restart. Lease fencing rejects a stale worker; canonical source and Qdrant indexing start only after page coverage is complete. Page content cannot be promoted over an already active canonical/translated book in D1.1.

Default unit/regression tests use mocked OCR/provider behavior. `python tests/benchmark_phase_d11_ocr.py --real-pdf <private-local-path>` runs a read-only parser/OCR benchmark; omit `--real-pdf` for synthetic fixtures only. `tests/smoke_phase_d11_dev.py` is opt-in via `FOLIORYN_D11_LIVE=1`; it creates unique test-owned Dev records, private objects, vectors and a bounded local Ollama job. It intentionally does not delete those artifacts. No browser rendering is established by the API smoke test.

Only simple synthetic English, Vietnamese, French, serif-style and rotated samples reached CER/WER 0 in the pilot. A real 56-page Maurice PDF required OCR on two pages and retained native text on 54 pages. Historical degraded scans, CJK, complex tables, and 300–500-page scanned books remain unverified. Human review is still required for reading order and source fidelity in difficult documents. `docs/PROJECT_STATE.md` records measured evidence and open gates.

Provisional evaluation gates for a larger licensed corpus: clean English/French/Vietnamese scans should reach CER <= 2% and WER <= 5% against human transcriptions; rotated clean pages should meet the same gate after orientation detection. Historical serif scans start with a looser CER <= 5% and WER <= 10%, and must also pass human reading-order review. Hybrid pages require all manually marked text regions and no duplicated native/OCR passages; OCR confidence alone cannot pass this gate. A document with missing pages, unverified image text, unresolved overlap, or uncertain reading order stays out of READY. These thresholds are **pilot targets**, not measured production capability. Real books need representative ground truth before any support claim.

## Final acceptance evaluation and limits

Run `python tests/benchmark_phase_d11_final.py` from `backend` to reproduce synthetic PDF CER/WER. The generated fixtures cover small low-resolution type, seeded noise and blur, 6-degree skew, English/Vietnamese and French diacritics, two visual columns, and separate native/image text on one page. Results on the Windows pilot host: low-resolution English CER 1.43%/WER 8.33%; noise/blur English 0.68%/4.17%; skew English 35.14%/50%; mixed Vietnamese/English 0/0; French 0/0; two-column reading order 36.59%/40%. The skew and two-column pages are now explicitly `needs_review` despite OCR confidence; hybrid content preserved both regions and requires order review. These results are **synthetic**, and the column fixture is a simple proxy, not a real complex book layout. The low-resolution sample exceeded the provisional WER target and remains a quality limitation. CER/WER is measured against known text and is independent of Tesseract's confidence score.

New OCR canonical versions include a fingerprint of the extraction configuration and immutable page-artifact hashes. New OCR translation units and retrieval chunks stop at PDF page or extraction-method boundaries, so a page citation cannot silently span adjacent pages. Existing ready canonical versions and translations are deliberately unchanged. For older OCR books with cross-page chunks, the read APIs now derive a page range from persisted DocumentBlocks and remove the misleading single-page claim; the Reader displays that range. This is a read-only mitigation, not an exact page reconstruction. Re-extraction/promotion of active books requires a separate reviewed migration path.

The 120-page generated scanned PDF Dev run used 11,365,002 input bytes and completed 120/120 OCR checkpoints, 36/36 indexed chunks, and READY in 211.13 seconds (0.568 pages/s). The benchmark process reached 1,012.74 MiB parent RSS, with a sampled Tesseract child peak of 105.69 MiB; combined sampled peak was 1,012.74 MiB. The temporary ingestion directory peaked at 10.91 MiB. This is an end-to-end generated scan with sparse page text, not a representative historic or full-density book; the source-to-page citation defect discovered in its old canonical output was fixed for subsequent OCR versions. The test-owned records and private artifacts remain for reconciliation.

A separate generated 300-page scanned PDF (21,447,613 bytes) completed on the same guarded Dev branch in 507.23 seconds (0.591 pages/s), with 300/300 OCR page records, 92/92 indexed vectors, 70,618 canonical characters and 3 chapters. Isolated Qdrant reported exactly 92 owner/book-filtered points, and all deterministic point IDs were present. The pre-fix canonical chunk locator for the last window was page 297 even though the source extended to page 300; this is the concrete regression that motivated page-bounded new OCR chunks. The existing Dev worker claimed this job before the benchmark process, so its process RSS and peak temporary disk were **not measured** for the 300-page run. Neither synthetic book approximates the word density or typography of a 300-page historical scan.

The OCR subprocess uses an argument list without shell expansion, a page timeout, bounded input PNG and a private temporary output file, with a 16 MiB TSV size check before reading it into memory. The temporary file is closed on normal completion or exception. Its disk growth is **not** capped during subprocess execution. Native PDF parsing, PDF rendering and OCR still process untrusted content in the worker's OS context. Before public uploads, run this workload as an unprivileged, network-restricted process/container with OS-enforced CPU, memory, PID, file-size and disk quotas, a read-only image, a private scratch volume, patched dependencies and monitored failures. A timeout or Python size check is not a security sandbox.

## V2 optional layout and recovery

The default remains native/Tesseract. Install `requirements-document-layout.txt` only in a separate Python runtime, point `DOCUMENT_LAYOUT_PYTHON` to that interpreter, and set `DOCUMENT_LAYOUT_ENGINE=docling` after pre-caching its layout model and measuring memory. `DOCUMENT_LAYOUT_ENGINE=surya` additionally requires `DOCUMENT_SURYA_ENABLED=1` and a loopback `DOCUMENT_SURYA_URL` for a separately licensed OpenAI-compatible server; no Surya weights are installed by the standard requirements. Both engines are lazy and bounded by `DOCUMENT_LAYOUT_TIMEOUT_SECONDS`. If unavailable, the worker retains the standard page evidence and warning. See [Document Intelligence V2](DOCUMENT_INTELLIGENCE_V2.md) for licensing and actual Alice measurements.

For a read-only regression, run `python tests/benchmark_document_v2.py <private-pdf> --alice`. This is parser/structure timing only. Do not run the isolated Dev smoke with auto-translation enabled: `AUTO_TRANSLATE_ON_INGESTION=0` must be set on the API and all ingestion workers before test uploads. The V2 migration head is `0017_extraction_review_decisions`, applied only to verified Neon Dev; never use this procedure on Primary.
