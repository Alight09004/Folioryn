# Folioryn — AI Evaluation Report & Methodology

## 1. Scope & Fairness Rules
- All automated CI evaluations run with **deterministic mocked LLMs** (`pytest`) so results are reproducible at `$0` cost.
- Live Gemini evaluation is **opt-in only** under an explicit hard spending cap (`<= $2–$3`) and never mixes models when attributing memory/harness improvements.

## 2. Translation Quality Evaluation (`translation_eval_v1.json`)
Controlled 3-way comparison on identical source units and model configuration:
1. **Baseline A — Direct LLM:** Unit text only, no glossary, no character memory, no chapter recap.
2. **Baseline B — Glossary-Assisted:** Same model + approved locked glossary terms.
3. **Folioryn Full Harness:** Same model + locked glossary + character attributes/pronouns + chapter recap + prior unit continuity.

### Metrics
- **Deterministic:** Locked-term adherence rate, proper-name preservation, unit coverage (no omissions/duplications), JSON schema validity, latency & token usage.
- **Human Literary Rubric (1–5 scale, blind A/B/Full):** Vietnamese pronoun consistency (*xưng hô*), faithfulness to source meaning, literary naturalness, cross-chapter continuity.

## 3. Book RAG Evaluation (`rag_eval_v1.json`)
- **Regression Suite:** *The Last Leaf* (O. Henry) 4 core questions (factual, character synthesis, literary symbolism, counterfactual) + unanswerables + prompt-injection inside book text + cross-user isolation.
- **Metrics:** Retrieval presence/page provenance, answer completeness, citation support precision, abstention accuracy, and truncation detection (`incomplete_generation` never labeled `Grounded`).

## 4. Document Intelligence Evaluation
- **Formats:** `TXT`, `EPUB`, `DOCX`, native `PDF`, and selective OCR `PDF` (`test_phase_d1_parsers.py`, `test_phase_d11_ocr.py`).
- **Known Limitations (Honestly Documented):** Heavy skew (`>= 4°`) and multi-column scanned PDFs remain gated behind `needs_review`; long 300–500 page real scanned books require staging verification before claiming broad OCR accuracy.
