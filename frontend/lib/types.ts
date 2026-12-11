export type UserPreferences = {
  reader_theme?: "light" | "sepia" | "dark";
  reader_font_size?: "sm" | "md" | "lg";
  reader_layout?: "parallel" | "vietnamese" | "original";
  target_language?: "Vietnamese" | "English";
  translation_tone?: "natural" | "academic" | "literal";
  always_cite_sources?: boolean;
  consistent_glossary?: boolean;
};
export type Profile = {
  id: string;
  email: string;
  display_name?: string | null;
  library_count: number;
  preferences?: UserPreferences;
};
export type Book = {
  id: string; title: string | null; author?: string | null; filename: string; status: string;
  source_format: string | null; extraction_status: string | null;
  source_language: string | null;
  canonical_version?: string | null;
  cover_url?: string | null;
  chapter_count: number; character_count: number; created_at: string;
  translation_progress?: number | null; translation_status?: string | null;
};
export type IngestionJob = {
  id: string; book_id: string; status: string; stage: string; source_format: string;
  expected_sections: number; processed_sections: number;
  expected_chunks: number; indexed_chunks: number; warnings: string[];
  error_code: string | null;
};
export type Chapter = {
  id: string; ordinal: number; title: string; unit_count: number;
  document_role?: string; structure_confidence?: string; hierarchy_level?: number;
  translations: { target_language: string; status: string }[];
};
export type ReaderUnit = {
  unit_id: string; ordinal: number; original: string; translated: string | null;
  revision: number | null; provider: string | null;
};
export type ReaderPage = {
  chapter_id: string; chapter_title: string; total_units: number;
  offset: number; limit: number; units: ReaderUnit[];
};
export type ReaderHighlight = {
  id: string; book_id: string; chapter_id: string; unit_id: string;
  color: string; note: string | null; created_at: string;
};
export type TranslationJob = {
  id: string; book_id: string; target_language: string; status: string;
  provider: string; model: string;
  completed_units: number; total_units: number; stale_units: number;
  requests_used: number; max_requests: number; tokens_used: number;
  max_tokens: number; error_code: string | null; error_detail?: string | null;
  cost_used_microusd?: number; max_cost_microusd?: number;
  retry_eligible?: boolean; next_attempt_at?: string | null;
  reported_tokens?: number; unknown_reserved_tokens?: number;
  remaining_requests?: number; remaining_tokens?: number;
  fallback_proposal?: {id: string; provider: string; model: string; expires_at: string} | null;
  provider_history?: {provider: string; model: string}[];
};
export type Glossary = {
  id: string; source_term: string; translation: string; target_language: string;
  approval: string; locked: boolean; version: number; provenance: string;
  known_from_chapter?: number | null;
};
export type Character = {
  id: string; character_name: string; fact_kind: string; fact_key: string;
  fact_value: string; approval: string; version: number; provenance: string;
  known_from_chapter?: number | null;
};
export type Proposal = {
  id: string; kind: string; status: string; payload: Record<string, unknown>;
  source_unit_ids: string[]; provider: string; model: string;
};
export type SearchHit = {
  source_id?: string;
  book_id: string; filename: string; text: string; score: number;
  chapter_id: string | null; source_unit_ids: string[]; source_locator: Record<string, unknown> | null;
  source_start?: number | null; source_end?: number | null; canonical_version?: string | null;
  excerpt?: string; evidence_text?: string;
  translated_excerpt?: string | null; translated_evidence_text?: string | null;
  evidence_start?: number | null; evidence_end?: number | null;
  precision?: "span" | "sentence" | "page";
};
export type ChatAnswer = {
  answer: string; status: string; citations: SearchHit[];
  grounding_level?: "verified" | "evidence_linked" | "partial" | "insufficient";
  locator_verified?: boolean;
  claim_supported?: boolean | null;
};
