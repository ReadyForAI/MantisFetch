#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["markitdown[pdf,docx,pptx,xlsx,xls]", "pymupdf", "google-genai", "Pillow", "fastapi", "uvicorn", "python-multipart", "paddleocr", "paddlepaddle"]
# ///

from __future__ import annotations

import asyncio
import codecs
import contextlib
import contextvars
import functools
import hashlib
import inspect
import json
import logging
import math
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import weakref
import zipfile
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, TypeAdapter, ValidationError, WithJsonSchema

from i18n import init_locale, t, tmpl_for_locale
from mantisfetch_common import __version__
from mantisfetch_common.actor import (
    Actor,
    actor_from_headers,
    actor_label,
    owner_scoped_discovery_enabled,
)
from mantisfetch_common.atomic import _write_json, _write_text
from mantisfetch_common.http_headers import content_disposition
from mantisfetch_common.paths import _mask_path
from mantisfetch_common.storage import (
    DEFAULT_DOCS_DIR,
    _doc_storage_dir,
    _doc_storage_rel_path,
    _get_docs_dir,
    _normalize_content_type,
)

from .images import (
    _convert_vector_image_to_png as _convert_vector_image_to_png,
)
from .images import (
    _extract_image_context_keywords as _extract_image_context_keywords,
)
from .images import (
    _image_average_hash as _image_average_hash,
)
from .images import (
    _image_dimensions as _image_dimensions,
)
from .images import (
    _inventory_hints_for_image as _inventory_hints_for_image,
)
from .images import (
    _ocr_embedded_image as _ocr_embedded_image,
)
from .images import (
    _populate_embedded_image_inventory as _populate_embedded_image_inventory,
)
from .images import (
    _render_embedded_image as _render_embedded_image,
)
from .images import (
    _render_raster_image_to_png as _render_raster_image_to_png,
)
from .models import (
    OCR_BLOCKS_COORDINATE_SYSTEM,
    OCR_BLOCKS_SIDECAR_PATH,
    OCR_BLOCKS_SIDECAR_VERSION,
    EmbeddedImage,
    OCRBlocksSidecar,
    ParsedDocument,
    Section,
)

# Profile-domain model classes used by profiles.py, kept on the facade so
# `from mantisfetch_docreader import FieldGroup, ...` keeps resolving.
from .models import (
    CachePolicy as CachePolicy,
)
from .models import (
    ClassificationPolicy as ClassificationPolicy,
)
from .models import (
    DocumentProfile as DocumentProfile,
)
from .models import (
    FieldCrop as FieldCrop,
)
from .models import (
    FieldGroup as FieldGroup,
)
from .models import (
    FieldRule as FieldRule,
)

# Models the parsers (now in pdf.py/word.py/tabular.py) construct; __init__ no
# longer references them itself but they stay on the facade for importers/tests.
from .models import (
    OCRPageBlocks as OCRPageBlocks,
)
from .models import (
    OCRTextBlock as OCRTextBlock,
)
from .models import (
    PageContent as PageContent,
)
from .models import (
    ProcessingPolicy as ProcessingPolicy,
)
from .models import (
    QualityPolicy as QualityPolicy,
)
from .models import (
    SectionPolicy as SectionPolicy,
)
from .models import (
    SummaryPolicy as SummaryPolicy,
)
from .models import (
    UpgradePolicy as UpgradePolicy,
)
from .models import (
    _normalize_layout_bbox as _normalize_layout_bbox,
)
from .ocr.engines import (
    LOCAL_OCR_ENABLED,
    _get_local_ocr_worker,
    _local_ocr_worker_initializing,
    _local_ocr_worker_lock,
    _local_ocr_worker_ready,
)

# OCR engine entry points + cache helpers used by the parsers (pdf.py); __init__
# no longer references them itself. `gemini_ocr` / `local_ocr_with_layout` are
# also facade-patched by tests, so they must stay reachable off the facade.
from .ocr.engines import (
    _is_ocr_failed_text as _is_ocr_failed_text,
)
from .ocr.engines import (
    _ocr_cache_key as _ocr_cache_key,
)
from .ocr.engines import (
    _ocr_cache_path as _ocr_cache_path,
)
from .ocr.engines import (
    _ocr_cache_variant_path as _ocr_cache_variant_path,
)
from .ocr.engines import _stop_local_ocr_worker as _stop_local_ocr_worker
from .ocr.engines import (
    gemini_ocr as gemini_ocr,
)
from .ocr.engines import (
    local_ocr as local_ocr,
)
from .ocr.engines import (
    local_ocr_with_layout as local_ocr_with_layout,
)
from .ocr.tables import (
    _apply_table_continuation_links,
    _detect_table_candidates_from_ocr_blocks,
    _markdown_from_structured_table,
    _markdown_table_dimensions,
    _reconstruct_table_from_candidate,
)

# Used by the tabular/word parsers (and the markdown-table tests via the facade);
# __init__ no longer references them directly, so keep them as explicit re-exports.
from .ocr.tables import (
    _count_markdown_tables as _count_markdown_tables,
)
from .ocr.tables import (
    _extract_markdown_table_blocks as _extract_markdown_table_blocks,
)
from .ocr.tables import _is_markdown_table_separator as _is_markdown_table_separator

# OCR/PDF text post-processing: noise cleanup, table detection + extraction,
# document normalization. Re-exported so parse_pdf and the sectioning/profiles/
# images submodules' function-level `from . import` calls keep resolving, with
# no behavior change.
from .ocr_text import (
    _TABLE_FOOTER_TERMS as _TABLE_FOOTER_TERMS,
)
from .ocr_text import (
    _TABLE_HEADER_TERMS as _TABLE_HEADER_TERMS,
)
from .ocr_text import (
    _cleanup_ocr_text as _cleanup_ocr_text,
)
from .ocr_text import (
    _extract_pdf_page_tables as _extract_pdf_page_tables,
)
from .ocr_text import (
    _extract_tables_from_ocr_text as _extract_tables_from_ocr_text,
)
from .ocr_text import (
    _is_markdown_table_delimiter as _is_markdown_table_delimiter,
)
from .ocr_text import (
    _looks_like_bracket_noise as _looks_like_bracket_noise,
)
from .ocr_text import (
    _looks_like_markdown_table_row as _looks_like_markdown_table_row,
)
from .ocr_text import (
    _looks_like_page_footer as _looks_like_page_footer,
)
from .ocr_text import (
    _looks_like_plain_table_footer as _looks_like_plain_table_footer,
)
from .ocr_text import (
    _looks_like_plain_table_header as _looks_like_plain_table_header,
)
from .ocr_text import (
    _looks_like_plain_table_row as _looks_like_plain_table_row,
)
from .ocr_text import (
    _normalize_document_text as _normalize_document_text,
)
from .ocr_text import (
    _remove_footer_page_number as _remove_footer_page_number,
)
from .ocr_text import (
    _strip_text_in_table_bboxes as _strip_text_in_table_bboxes,
)

# PDF parser + its PDF-only OCR config constants. Re-exported so the /doc/parse
# dispatch and endpoint (which pass OCR_THRESHOLD to parse_pdf) keep resolving.
from .pdf import (
    LOCAL_OCR_CONCURRENCY as LOCAL_OCR_CONCURRENCY,
)
from .pdf import (
    OCR_THRESHOLD as OCR_THRESHOLD,
)
from .pdf import (
    parse_pdf as parse_pdf,
)

# PDF OCR planning (page analysis, render-scale capping, OCR plan). Re-exported
# so parse_pdf's function-level imports, the /doc/parse endpoint, and the
# planning tests keep resolving these off the facade.
from .pdf_planning import (
    _assess_contract_quality as _assess_contract_quality,
)
from .pdf_planning import (
    _classify_contract_text as _classify_contract_text,
)
from .pdf_planning import (
    _metadata_page_range_spec as _metadata_page_range_spec,
)
from .pdf_planning import (
    _page_blank_signal as _page_blank_signal,
)
from .pdf_planning import (
    _page_render_pixels as _page_render_pixels,
)
from .pdf_planning import (
    _parse_page_range as _parse_page_range,
)
from .pdf_planning import (
    _plan_pdf_ocr as _plan_pdf_ocr,
)
from .pdf_planning import (
    _resolve_ocr_render_scale as _resolve_ocr_render_scale,
)
from .pdf_planning import (
    _resolve_pdf_parse_mode as _resolve_pdf_parse_mode,
)
from .pdf_planning import (
    _should_ocr as _should_ocr,
)
from .pdf_planning import (
    _should_prewarm_local_ocr_for_pdf as _should_prewarm_local_ocr_for_pdf,
)

# Document-profile loading + profile-driven field extraction. Re-exported so
# parse_pdf, the /doc/parse endpoint, and `from mantisfetch_docreader import X`
# tests keep resolving these names off the facade with no behavior change.
from .profiles import (
    _DOCUMENT_PROFILE_ALIASES as _DOCUMENT_PROFILE_ALIASES,
)
from .profiles import (
    DOCUMENT_PROFILE_CONFIG_DIR as DOCUMENT_PROFILE_CONFIG_DIR,
)
from .profiles import (
    FIELD_OCR_CONFIG_DIR as FIELD_OCR_CONFIG_DIR,
)
from .profiles import (
    FIELD_OCR_RENDER_SCALE as FIELD_OCR_RENDER_SCALE,
)
from .profiles import (
    _apply_field_focused_ocr as _apply_field_focused_ocr,
)
from .profiles import (
    _blob_has_alias as _blob_has_alias,
)
from .profiles import (
    _extract_profile_fields as _extract_profile_fields,
)
from .profiles import (
    _field_value_quality as _field_value_quality,
)
from .profiles import (
    _load_document_profile as _load_document_profile,
)
from .profiles import (
    _normalize_cover_label_lines as _normalize_cover_label_lines,
)
from .profiles import (
    _page_blob as _page_blob,
)
from .profiles import (
    _prepend_source_contract_no_if_missing as _prepend_source_contract_no_if_missing,
)
from .profiles import (
    _replace_blob_segment as _replace_blob_segment,
)
from .profiles import (
    _set_page_blob as _set_page_blob,
)
from .profiles import (
    _source_filename_contract_no as _source_filename_contract_no,
)
from .regions import (
    CROP_ARTIFACT_DIR as CROP_ARTIFACT_DIR,
)
from .regions import (
    REGION_OCR_ARTIFACT_DIR as REGION_OCR_ARTIFACT_DIR,
)
from .regions import (
    VISUAL_DEBUG_ARTIFACT_DIR,
)
from .regions import (
    _crop_clip_rect as _crop_clip_rect,
)
from .regions import (
    _debug_bbox_to_pixels as _debug_bbox_to_pixels,
)
from .regions import (
    _ensure_bbox_inside_bounds as _ensure_bbox_inside_bounds,
)
from .regions import (
    _load_manifest_dict as _load_manifest_dict,
)
from .regions import (
    _load_ocr_debug_overlays as _load_ocr_debug_overlays,
)
from .regions import (
    _load_table_debug_overlays as _load_table_debug_overlays,
)
from .regions import (
    _normalize_crop_bbox as _normalize_crop_bbox,
)
from .regions import (
    _normalize_region_ocr_backend as _normalize_region_ocr_backend,
)
from .regions import (
    _ocr_page_dimensions as _ocr_page_dimensions,
)
from .regions import (
    _resolve_doc_source_file as _resolve_doc_source_file,
)
from .regions import (
    _safe_artifact_id as _safe_artifact_id,
)
from .regions import (
    export_pdf_region_crop as export_pdf_region_crop,
)
from .regions import (
    generate_visual_debug_artifacts as generate_visual_debug_artifacts,
)
from .regions import (
    rerun_region_ocr as rerun_region_ocr,
)
from .sectioning import (
    _compact_toc_for_section_boundaries as _compact_toc_for_section_boundaries,
)
from .sectioning import (
    _demote_toc_stub_sections as _demote_toc_stub_sections,
)
from .sectioning import (
    _detect_markdown_section_level as _detect_markdown_section_level,
)
from .sectioning import (
    _is_arabic_numbered_heading_candidate as _is_arabic_numbered_heading_candidate,
)
from .sectioning import (
    _is_heading as _is_heading,
)
from .sectioning import (
    _line_index_for_toc_title as _line_index_for_toc_title,
)
from .sectioning import (
    _looks_like_numeric_identifier_heading as _looks_like_numeric_identifier_heading,
)
from .sectioning import (
    _looks_like_numeric_table_value as _looks_like_numeric_table_value,
)
from .sectioning import (
    _looks_like_ocr_chrome_heading as _looks_like_ocr_chrome_heading,
)
from .sectioning import (
    _looks_like_polluted_heading_text as _looks_like_polluted_heading_text,
)
from .sectioning import (
    _looks_like_toc_stub_body as _looks_like_toc_stub_body,
)
from .sectioning import (
    _markdown_heading_level as _markdown_heading_level,
)
from .sectioning import (
    _merge_short_ocr_sections as _merge_short_ocr_sections,
)
from .sectioning import (
    _merge_short_sections as _merge_short_sections,
)
from .sectioning import (
    _normalize_heading_key as _normalize_heading_key,
)
from .sectioning import (
    _numeric_heading_level as _numeric_heading_level,
)
from .sectioning import (
    _numeric_heading_prefix as _numeric_heading_prefix,
)
from .sectioning import (
    _prefers_formal_chinese_sectioning as _prefers_formal_chinese_sectioning,
)
from .sectioning import (
    _prepare_toc_section_boundaries as _prepare_toc_section_boundaries,
)
from .sectioning import (
    _promote_parent_sections_to_first_child as _promote_parent_sections_to_first_child,
)
from .sectioning import (
    _renumber_sections as _renumber_sections,
)
from .sectioning import (
    _split_leading_toc_lines as _split_leading_toc_lines,
)
from .sectioning import (
    _split_sections as _split_sections,
)
from .sectioning import (
    _split_sections_from_toc as _split_sections_from_toc,
)
from .sectioning import (
    _strip_heading_markup as _strip_heading_markup,
)
from .sectioning import (
    _toc_chapter_prefix as _toc_chapter_prefix,
)
from .sectioning import (
    _toc_has_dense_same_page_entries as _toc_has_dense_same_page_entries,
)
from .sectioning import (
    _toc_parent_for_child as _toc_parent_for_child,
)

# Docreader-side storage: doc_id reservation, doc-index read/write, doc-dir
# resolution. Re-exported as shared references (locks/WeakValueDictionary are
# mutated in place) so endpoints and `from mantisfetch_docreader import X` keep
# working with no behavior change.
from .storage import (
    _DOC_ID_RE as _DOC_ID_RE,
)
from .storage import (
    _delete_doc as _delete_doc,
)
from .storage import (
    _doc_content_type as _doc_content_type,
)
from .storage import (
    _doc_counter_lock as _doc_counter_lock,
)
from .storage import (
    _doc_entry_from_manifest as _doc_entry_from_manifest,
)
from .storage import (
    _doc_exists_anywhere as _doc_exists_anywhere,
)
from .storage import (
    _doc_id_parse_locks as _doc_id_parse_locks,
)
from .storage import (
    _doc_id_parse_locks_guard as _doc_id_parse_locks_guard,
)
from .storage import (
    _doc_id_strategy as _doc_id_strategy,
)
from .storage import (
    _doc_index_lock as _doc_index_lock,
)
from .storage import (
    _find_doc_index_entry as _find_doc_index_entry,
)
from .storage import (
    _finish_interrupted_deletes as _finish_interrupted_deletes,
)
from .storage import (
    _indexable_metadata as _indexable_metadata,
)
from .storage import (
    _load_doc_index as _load_doc_index,
)
from .storage import (
    _load_doc_tags as _load_doc_tags,
)
from .storage import (
    _next_doc_id as _next_doc_id,
)
from .storage import (
    _next_filename_doc_id as _next_filename_doc_id,
)
from .storage import (
    _optional_doc_id_lock as _optional_doc_id_lock,
)
from .storage import (
    _patch_doc_index as _patch_doc_index,
)
from .storage import (
    _patch_doc_index_many as _patch_doc_index_many,
)
from .storage import (
    _resolve_doc_dir as _resolve_doc_dir,
)
from .storage import (
    _resolve_doc_id as _resolve_doc_id,
)
from .storage import (
    _resolve_index_storage_path as _resolve_index_storage_path,
)
from .storage import (
    _sanitize_doc_id_candidate as _sanitize_doc_id_candidate,
)
from .storage import (
    _update_doc_index as _update_doc_index,
)
from .storage import (
    _validate_doc_id as _validate_doc_id,
)

# Three-tier summary generation (per-section → brief → digest) + the LLM
# summarize wrapper. Re-exported so write_output / the deferred-summary thread /
# the endpoint and the summary tests (which monkeypatch gemini_summarize off the
# facade) keep resolving these.
from .summaries import (
    SUMMARY_BATCH_CONCURRENCY as SUMMARY_BATCH_CONCURRENCY,
)
from .summaries import (
    SUMMARY_BRIEF_MAX_INPUT_CHARS as SUMMARY_BRIEF_MAX_INPUT_CHARS,
)
from .summaries import (
    SUMMARY_BRIEF_SECTION_EXCERPT_CHARS as SUMMARY_BRIEF_SECTION_EXCERPT_CHARS,
)
from .summaries import (
    SUMMARY_MAX_CHARS as SUMMARY_MAX_CHARS,
)
from .summaries import (
    SUMMARY_REQUEST_MIN_INTERVAL_SEC as SUMMARY_REQUEST_MIN_INTERVAL_SEC,
)
from .summaries import (
    SUMMARY_SECTION_DETAIL_LIMIT as SUMMARY_SECTION_DETAIL_LIMIT,
)
from .summaries import (
    _classify_summary_error as _classify_summary_error,
)
from .summaries import (
    _compress_sections_for_brief as _compress_sections_for_brief,
)
from .summaries import (
    _current_summary_attempts as _current_summary_attempts,
)
from .summaries import (
    _local_section_preview as _local_section_preview,
)
from .summaries import (
    _resolve_summary_mode as _resolve_summary_mode,
)
from .summaries import (
    _sections_overview_for_brief as _sections_overview_for_brief,
)
from .summaries import (
    _sections_overview_from_text as _sections_overview_from_text,
)
from .summaries import (
    _set_summary_metadata as _set_summary_metadata,
)
from .summaries import (
    _should_skip_section_summaries as _should_skip_section_summaries,
)
from .summaries import (
    _summarize_batch as _summarize_batch,
)
from .summaries import (
    _summary_failed_text as _summary_failed_text,
)
from .summaries import (
    _summary_llm_lock as _summary_llm_lock,
)
from .summaries import (
    _summary_placeholder_text as _summary_placeholder_text,
)
from .summaries import (
    gemini_summarize as gemini_summarize,
)
from .summaries import (
    generate_summaries as generate_summaries,
)

# Tabular + generic MarkItDown-backed parsers. Re-exported so the /doc/parse
# dispatch and the xlsx/csv parse tests keep resolving these off the facade.
from .tabular import (
    _check_xlsx_row_budget as _check_xlsx_row_budget,
)
from .tabular import (
    parse_csv as parse_csv,
)
from .tabular import (
    parse_generic as parse_generic,
)
from .tabular import (
    parse_xlsx as parse_xlsx,
)
from .text_utils import (
    _amount_to_uppercase_rmb as _amount_to_uppercase_rmb,
)
from .text_utils import (
    _apply_company_name_replacements as _apply_company_name_replacements,
)
from .text_utils import (
    _build_company_name_replacements as _build_company_name_replacements,
)
from .text_utils import (
    _cleanup_extracted_text_noise as _cleanup_extracted_text_noise,
)
from .text_utils import (
    _collect_company_names as _collect_company_names,
)
from .text_utils import (
    _looks_like_signature_watermark_line as _looks_like_signature_watermark_line,
)
from .text_utils import (
    _normalize_amount_phrases as _normalize_amount_phrases,
)
from .text_utils import (
    _split_company_name as _split_company_name,
)
from .word import (
    _IMAGE_MIME_BY_EXT as _IMAGE_MIME_BY_EXT,
)

# Word (.docx) parser + embedded-image extraction. Re-exported so the /doc/parse
# endpoint, parse dispatch, and the word-image tests' `docreader.parse_word` /
# `docreader._extract_word_embedded_images` facade calls keep resolving.
from .word import (
    WORD_XML_NS as WORD_XML_NS,
)
from .word import (
    _anchor_word_images_to_sections as _anchor_word_images_to_sections,
)
from .word import (
    _check_ooxml_unzip_budget as _check_ooxml_unzip_budget,
)
from .word import (
    _count_word_embedded_image_references as _count_word_embedded_image_references,
)
from .word import (
    _extract_word_embedded_images as _extract_word_embedded_images,
)
from .word import (
    _word_heading_level as _word_heading_level,
)
from .word import (
    _word_image_context_text as _word_image_context_text,
)
from .word import (
    _word_image_relationships as _word_image_relationships,
)
from .word import (
    _word_paragraph_image_rel_ids as _word_paragraph_image_rel_ids,
)
from .word import (
    _word_paragraph_style as _word_paragraph_style,
)
from .word import (
    _word_paragraph_text as _word_paragraph_text,
)
from .word import (
    _word_rel_target_to_package_path as _word_rel_target_to_package_path,
)
from .word import (
    parse_word as parse_word,
)

init_locale()

logger = logging.getLogger("mantisfetch_docreader")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")

# ═══════════════════════════════════════════
# Config
# ═══════════════════════════════════════════
MAX_PARSE_ROWS = int(os.environ.get("MANTISFETCH_MAX_PARSE_ROWS", "100000"))
#: The same bound across columns: an XLSX sheet counts as its rows times its
#: widest column, because conversion fills in every cell between. The default
#: is the grid the row default was sized around — 100,000 rows x 10 columns,
#: measured at about 2 GB RSS.
MAX_PARSE_CELLS = int(os.environ.get("MANTISFETCH_MAX_PARSE_CELLS", "1000000"))
_MAX_CONCURRENT_PARSE = int(os.environ.get("MANTISFETCH_MAX_CONCURRENT_PARSE", "2"))
_parse_sem = asyncio.Semaphore(_MAX_CONCURRENT_PARSE)

# Bound concurrent copies of a received upload into its scratch file. It cannot
# bound what is received: Starlette has spooled the whole body before the
# handler reaches this gate. That is _UploadAdmission's job, which admits by
# size before the body is read. The doc_id reservation and `_parse_sem` are
# deliberately downstream.
_MAX_CONCURRENT_UPLOAD = int(
    os.environ.get("MANTISFETCH_MAX_CONCURRENT_UPLOAD", str(_MAX_CONCURRENT_PARSE))
)
# Bytes of staged upload held by requests that are parsing or waiting to parse.
# A queued request keeps its scratch file, so disk — not request count — is what
# a queue actually consumes, and what has to bound it. (Refusing never bounded
# it: the upload is staged before the gate is consulted, so a burst of six
# against a gate of 2 wrote all six files and then discarded four.)
#
# 10x the per-upload cap, against a design that already permitted 2 uploading
# plus 2 parsing.
def _parse_queue_max_bytes() -> int:
    """Read per call: MAX_UPLOAD_BYTES is defined further down, and the other
    tunables in this file are read per call too."""
    raw = os.environ.get("MANTISFETCH_PARSE_QUEUE_MAX_BYTES")
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            pass
    return 10 * MAX_UPLOAD_BYTES
_scratch_bytes_held = 0

# A caller that declared no budget is saying it can wait, and the queue honours
# that. It is not saying it can wait forever: two wedged OCR jobs would hold the
# gate indefinitely. 600s is the ceiling SharedSpecs IRP 20260801 puts on a
# client request timeout, so the number is borrowed rather than invented. This
# refuses "ten minutes and never got a slot", not "this parse is slow" — the
# latter is what the budget preflight is for, and it still never refuses a
# caller who declared no budget.
#
# It is also the bound on an abandoned request. Uploads run detached, so a
# client that disconnects mid-queue is not noticed; this caps what one such
# request can hold to 600s of a slot, and the byte cap above caps what all of
# them together can hold of the disk.
_DEFAULT_PARSE_QUEUE_MAX_WAIT_SEC = 600.0


def _parse_queue_max_wait_sec() -> float:
    raw = os.environ.get(
        "MANTISFETCH_PARSE_QUEUE_MAX_WAIT_SEC", str(_DEFAULT_PARSE_QUEUE_MAX_WAIT_SEC)
    )
    try:
        return max(0.0, float(raw))
    except ValueError:
        return _DEFAULT_PARSE_QUEUE_MAX_WAIT_SEC


@contextlib.asynccontextmanager
async def _parse_slot(
    *,
    budget_seconds: float | None,
    t_entry: float,
    estimate: dict[str, Any] | None,
    queued_since: float | None = None,
) -> AsyncGenerator[None, None]:
    """Hold a parse slot, waiting for one within whatever time the caller has.

    Concurrency buys nothing here, which is why waiting is the right answer
    rather than a bigger gate. Measured on the delivery image: text parsing is
    GIL-bound (8 concurrent parses used 105% of a 16-core box) and OCR is
    already internally parallel (one document alone drew 1066%). Throughput was
    flat or slightly worse at every level from 1 to 16. A refused caller
    therefore gains nothing by retrying sooner than a queued one would have
    finished — it just pays an LLM round trip to find that out.

    A caller that declared budget_seconds gets its wait charged against that
    budget, minus what the parse itself is estimated to need, so the answer
    arrives inside the window the caller said it had. One that declared none
    waits up to the queue ceiling.
    """
    if budget_seconds is not None and budget_seconds > 0:
        spent = time.monotonic() - t_entry
        reserve = float(estimate["estimated_seconds"]) if estimate else 0.0
        remaining = budget_seconds - spent - reserve
        if remaining <= 0:
            # Out of budget to *wait* with — but a free slot costs no waiting,
            # and refusing one would break the older contract that a caller
            # whose cost could not be estimated is never turned away on a guess
            # (test_unknown_cost_is_never_refused). The budget bounds the queue,
            # it does not deny an open gate. Safe to check then acquire: a
            # semaphore that is not full acquires on a fast path that never
            # suspends, so nothing can take the slot in between.
            if _parse_sem.locked():
                raise HTTPException(422, _budget_refusal(budget_seconds, spent, estimate, 0.0))
            await _parse_sem.acquire()
        else:
            try:
                await asyncio.wait_for(_parse_sem.acquire(), timeout=remaining)
            except TimeoutError:
                raise HTTPException(
                    422, _budget_refusal(budget_seconds, spent, estimate, remaining)
                ) from None
    else:
        ceiling = _parse_queue_max_wait_sec()
        # One deadline for the whole queue: time already spent waiting for this
        # doc_id's lock comes out of the same ceiling.
        left = ceiling if queued_since is None else ceiling - (time.monotonic() - queued_since)
        if ceiling <= 0 or left <= 0:
            if _parse_sem.locked():
                raise HTTPException(
                    429,
                    "too many concurrent parse requests",
                    headers={"Retry-After": "30"},
                )
            await _parse_sem.acquire()
            try:
                yield
            finally:
                _parse_sem.release()
            return
        try:
            await asyncio.wait_for(_parse_sem.acquire(), timeout=left)
        except TimeoutError:
            raise HTTPException(
                429,
                f"too many concurrent parse requests: no slot freed within {ceiling:g}s",
                headers={"Retry-After": str(math.ceil(min(ceiling, 300)))},
            ) from None
    try:
        yield
    finally:
        _parse_sem.release()


_WAITING_FOR_SAME_DOC = "another parse of this doc_id to finish"


@contextlib.asynccontextmanager
async def _doc_id_lock_within(
    lock: asyncio.Lock,
    *,
    budget_seconds: float | None,
    t_entry: float,
    estimate: dict[str, Any] | None,
) -> AsyncGenerator[float, None]:
    """Hold this doc_id's parse lock, waiting no longer than the caller can.

    The lock was taken with a bare ``async with``, ahead of the parse slot and
    its budget: a call that declared ``budget_seconds`` while an earlier parse
    of the same doc_id was running waited for that parse however long it took,
    and then started its own with the budget already gone. The same rules as
    `_parse_slot` apply, against the same clock — a declared budget bounds the
    wait (minus what the parse is estimated to need), none means the queue
    ceiling, and a free lock is never refused on a guess.

    Yields the moment queueing began, so the slot wait after it shares one
    ceiling instead of starting a second.
    """
    queued_since = time.monotonic()
    if budget_seconds is not None and budget_seconds > 0:
        spent = queued_since - t_entry
        reserve = float(estimate["estimated_seconds"]) if estimate else 0.0
        remaining = budget_seconds - spent - reserve
        if remaining <= 0:
            # An unlocked asyncio.Lock acquires without suspending, so the
            # check and the acquire cannot be split by another task.
            if lock.locked():
                raise HTTPException(
                    422,
                    _budget_refusal(budget_seconds, spent, estimate, 0.0, _WAITING_FOR_SAME_DOC),
                )
            await lock.acquire()
        else:
            try:
                await asyncio.wait_for(lock.acquire(), timeout=remaining)
            except TimeoutError:
                raise HTTPException(
                    422,
                    _budget_refusal(
                        budget_seconds, spent, estimate, remaining, _WAITING_FOR_SAME_DOC
                    ),
                ) from None
    else:
        ceiling = _parse_queue_max_wait_sec()
        if ceiling <= 0:
            if lock.locked():
                raise HTTPException(
                    429,
                    "this doc_id is already being parsed",
                    headers={"Retry-After": "30"},
                )
            await lock.acquire()
        else:
            try:
                await asyncio.wait_for(lock.acquire(), timeout=ceiling)
            except TimeoutError:
                raise HTTPException(
                    429,
                    f"this doc_id is still being parsed by an earlier request after {ceiling:g}s",
                    headers={"Retry-After": str(math.ceil(min(ceiling, 300)))},
                ) from None
    try:
        yield queued_since
    finally:
        lock.release()


def _budget_refusal(
    budget_seconds: float,
    spent: float,
    estimate: dict[str, Any] | None,
    queued: float,
    waiting_for: str = "a parse slot",
) -> dict[str, Any]:
    """The 422 body, saying which half of the budget ran out.

    Same error code and shape as the pre-parse estimate refusal — the remedy is
    the same, ingest it somewhere that can wait — but the diagnosis differs, and
    a caller tuning its budget needs to know whether the document was too slow
    or the queue was too long."""
    body: dict[str, Any] = {
        "error": "parse_budget_exceeded",
        "message": (
            f"waited {queued:.1f}s for {waiting_for} without getting it, inside the "
            f"{budget_seconds}s budget this call declared ({spent:.1f}s already spent). "
            f"The document was not parsed. Ingest it through a path that can wait for it."
        ),
        "budget_seconds": budget_seconds,
        "queued_seconds": round(queued, 1),
    }
    if estimate:
        body.update(estimate)
    return body
_upload_sem = asyncio.Semaphore(_MAX_CONCURRENT_UPLOAD)


SUPPORTED_FORMATS = [
    "pdf",
    "doc",
    "docx",
    "ppt",
    "pptx",
    "xls",
    "xlsx",
    "csv",
    "html",
    "htm",
    "txt",
    "text",
    "json",
    "jsonl",
    "xml",
]
SUPPORTED_EXTENSIONS = {f".{fmt}" for fmt in SUPPORTED_FORMATS}

# The raw channel (SharedSpecs 20260708 amendment-1): formats stored as the
# original file with no parse products at all. Reaching it needs store_only=true
# on /parse; nothing here is ever parsed, and nothing in SUPPORTED_FORMATS is
# ever stored raw.
RAW_FORMATS = ["md", "png", "jpg", "jpeg", "gif", "webp"]
RAW_EXTENSIONS = {f".{fmt}" for fmt in RAW_FORMATS}
#: Recorded in the manifest at ingest so the byte face can answer with the media
#: type the document was admitted as, rather than re-guessing from its name.
RAW_MEDIA_TYPES = {
    ".md": "text/markdown",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
#: Which raw formats have a text window on the byte face; the rest are binary.
RAW_TEXT_EXTENSIONS = {".md"}
# HarnessServer decides between its `stored` and `ok` terminal states on the
# strength of these two sets not overlapping (amendment-1 M3): a format in both
# could be admitted by either channel, and an older MantisFetch would answer
# 2xx-parsed where the caller expected 2xx-raw. Both sets are MantisFetch's to
# change, which makes this the one invariant no other product can defend.
if RAW_EXTENSIONS & SUPPORTED_EXTENSIONS:
    raise RuntimeError(
        "raw and parsed formats must not overlap (SharedSpecs 20260708 amd-1 M3); "
        f"both claim: {sorted(RAW_EXTENSIONS & SUPPORTED_EXTENSIONS)}"
    )
#: OOXML containers — zip archives, unlike the legacy OLE2 .doc/.ppt/.xls.
_OOXML_SUFFIXES = frozenset({".docx", ".xlsx", ".pptx"})
# Backward-compat: tender_cn was renamed to bid_cn to match the Bid storage directory.

# Lazy-initialized MarkItDown converter
_md_converter = None
_md_converter_lock = threading.Lock()


def _get_converter():
    """Return a lazily-initialized MarkItDown converter (thread-safe)."""
    global _md_converter
    if _md_converter is None:
        with _md_converter_lock:
            if _md_converter is None:
                from markitdown import MarkItDown

                _md_converter = MarkItDown()
    return _md_converter


# The formats MarkItDown reads as text rather than as a container. For these it
# has to decide an encoding, and with no hint it asks charset-normalizer to
# guess from the bytes.
#
# Derived by subtraction rather than listed, so a format added to
# SUPPORTED_FORMATS is covered by default. Getting that wrong in this direction
# is the cheaper mistake: a container that slipped in here wastes a read and
# declares nothing (its bytes will not decode as UTF-8), while a text format
# left out silently goes back to being guessed at.
_CONTAINER_SUFFIXES = frozenset({".pdf", ".doc", ".ppt", ".xls"}) | _OOXML_SUFFIXES
_TEXT_FAMILY_SUFFIXES = SUPPORTED_EXTENSIONS - _CONTAINER_SUFFIXES


def _utf8_charset_hint(filepath: Path) -> str | None:
    """The charset to declare when the file is valid UTF-8, else None.

    Guessing is what breaks here. charset-normalizer is asked to name an
    encoding from the bytes alone, and on a short file carrying a little CJK it
    has very little to go on: a 117-byte JSON probe holding 口足目JSON探针 was
    read as cp1251 and stored as еЏЈи¶із›®JSONжЋўй’€. Silent, and in the
    document that reaches every reader afterwards.

    Worse, the guess is not stable. The same bytes through the same MarkItDown
    read correctly under charset-normalizer 3.4.9 and as Cyrillic under 3.5.1,
    which is what the image ships — so a library upgrade can corrupt documents
    that parsed fine the week before, with nothing in the request to say so.

    There is no need to guess when the bytes answer the question. UTF-8 is
    self-validating: a byte sequence that decodes cleanly under it is UTF-8 in
    all but contrived cases, because a wrong multi-byte lead is a decode error
    rather than a different character. So decode strictly first and declare it;
    only a file that fails goes to the detector, which is where a genuine GBK or
    Shift-JIS upload still gets read correctly.

    Decoding runs incrementally so a large upload is not held in memory twice.
    """
    decoder = codecs.getincrementaldecoder("utf-8")()
    try:
        with filepath.open("rb") as fh:
            first = fh.read(1024 * 1024)
            # A UTF-8 BOM decodes to a stray ﻿ that would otherwise lead
            # the extracted text, so name the encoding that consumes it.
            charset = "utf-8-sig" if first.startswith(codecs.BOM_UTF8) else "utf-8"
            chunk = first
            while chunk:
                decoder.decode(chunk)
                chunk = fh.read(1024 * 1024)
            decoder.decode(b"", final=True)
    except (UnicodeDecodeError, OSError):
        return None
    return charset


def _convert_to_markdown(filepath: Path) -> str:
    """Convert a document to Markdown text via MarkItDown."""
    stream_info = None
    if filepath.suffix.lower() in _TEXT_FAMILY_SUFFIXES:
        charset = _utf8_charset_hint(filepath)
        if charset is not None:
            from markitdown import StreamInfo

            stream_info = StreamInfo(charset=charset)
    try:
        result = _get_converter().convert(
            str(filepath),
            stream_info=stream_info,
            # markdownify, which MarkItDown uses for the HTML-shaped formats
            # (html, docx, xlsx), escapes _ and * by default. A DOCX cell
            # holding MFPARSE_DOCX_TABLE_W4 was stored as
            # MFPARSE\_DOCX\_TABLE\_W4, so searching the library for the string
            # that is in the document returned nothing — the index holds the
            # escaped form. PDF, CSV, TXT and PPTX do not go through
            # markdownify and were never affected, which is why the same search
            # worked there.
            #
            # Search is only half of it. What agents read is full.md, and an
            # identifier quoted out of it carried the backslashes into whatever
            # they did next.
            #
            # Nothing renders this markdown, so the escapes buy nothing: the
            # text is chunked, searched and handed to a model. Turning them off
            # is what makes the stored text the document's own.
            escape_underscores=False,
            escape_asterisks=False,
        )
        return result.text_content or ""
    except Exception as e:
        raise RuntimeError(t("file_open_failed", path=str(filepath))) from e


def _office_converter_binary() -> str:
    binary = shutil.which("soffice") or shutil.which("libreoffice")
    if not binary:
        raise RuntimeError(t("office_converter_missing"))
    return binary


def _convert_legacy_office(filepath: Path, target_ext: str) -> Path:
    """Convert legacy binary Office files (.doc/.ppt) to modern OOXML files."""
    target_ext = target_ext.lower().lstrip(".")
    out_dir = filepath.parent / f"{filepath.stem}.{target_ext}.converted"
    out_dir.mkdir(parents=True, exist_ok=True)
    user_install = filepath.parent / "libreoffice-profile"
    user_install.mkdir(parents=True, exist_ok=True)
    timeout = int(os.environ.get("MANTISFETCH_OFFICE_CONVERT_TIMEOUT_SEC", "120"))
    cmd = [
        _office_converter_binary(),
        "--headless",
        "--nologo",
        "--nofirststartwizard",
        f"-env:UserInstallation=file://{user_install}",
        "--convert-to",
        target_ext,
        "--outdir",
        str(out_dir),
        str(filepath),
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    converted = out_dir / f"{filepath.stem}.{target_ext}"
    if proc.returncode != 0 or not converted.exists():
        details = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(
            t("office_conversion_failed", src=filepath.suffix, dst=target_ext, err=details)
        )
    return converted


def _detect_text_locale(text: str) -> str:
    sample = text[:20000]
    cjk = sum(1 for ch in sample if "\u4e00" <= ch <= "\u9fff")
    alpha = sum(1 for ch in sample if ch.isascii() and ch.isalpha())
    return "zh" if cjk >= 20 or cjk > alpha else "en"


def _parsed_document_locale(parsed: ParsedDocument) -> str:
    value = str(
        parsed.metadata.get("summary_locale") or parsed.metadata.get("language") or ""
    ).strip()
    if value.startswith(("zh", "en")):
        return value[:2]
    sample_parts = [parsed.filename]
    sample_parts.extend(sec.title for sec in parsed.sections[:5])
    sample_parts.extend(sec.text[:1000] for sec in parsed.sections[:5])
    locale = _detect_text_locale("\n".join(sample_parts))
    parsed.metadata["summary_locale"] = locale
    return locale


# ═══════════════════════════════════════════
# LLM provider wrapper
# ═══════════════════════════════════════════


# ═══════════════════════════════════════════
# Token estimation
# ═══════════════════════════════════════════


def _estimate_tokens(text: str) -> int:
    """Rough token estimate. CJK ~2.5 chars/tok, Latin ~4 chars/tok."""
    if not text:
        return 0
    cjk_count = sum(1 for c in text if "\u4e00" <= c <= "\u9fff")
    ratio = cjk_count / max(len(text), 1)
    chars_per_token = 2.5 * ratio + 4.0 * (1 - ratio)
    return int(len(text) / chars_per_token)


# ═══════════════════════════════════════════
# Smart OCR detection
# ═══════════════════════════════════════════

OCR_RENDER_SCALE = float(os.environ.get("MANTISFETCH_OCR_RENDER_SCALE", "3.0"))
LOCAL_OCR_RENDER_SCALE = float(os.environ.get("MANTISFETCH_LOCAL_OCR_RENDER_SCALE", "2.0"))
DEFERRED_SUMMARY_MAX_CONCURRENT = max(
    1,
    int(os.environ.get("MANTISFETCH_DEFERRED_SUMMARY_MAX_CONCURRENT", "1")),
)
DEFERRED_SUMMARY_TIMEOUT_SEC = max(
    10.0,
    float(os.environ.get("MANTISFETCH_DEFERRED_SUMMARY_TIMEOUT_SEC", "180")),
)
DEFERRED_SUMMARY_MAX_ATTEMPTS = max(
    1,
    int(os.environ.get("MANTISFETCH_DEFERRED_SUMMARY_MAX_ATTEMPTS", "3")),
)
WORD_IMAGE_OCR_MAX_IMAGES = max(
    0,
    int(os.environ.get("MANTISFETCH_WORD_IMAGE_OCR_MAX_IMAGES", "80")),
)


#: How many documents may be *waiting* for a summary slot.
#:
#: The concurrency above bounds how many summaries run; nothing bounded how many
#: were queued behind them, and each one waits as a thread holding its whole
#: ParsedDocument. One MantisFetch serves several NodalOS instances and every
#: agent on them, and every MCP ingest defers its summary (the tool always
#: declares a budget, and a declared budget defers) — so the arrival rate is a
#: fan-in while the drain rate is this one process making section-by-section LLM
#: calls. A stalled provider takes the drain rate to zero without slowing the
#: arrivals at all.
#:
#: 64 queued documents is ~21 MiB of retained text at the measured ~333 KiB per
#: 100-page document. Past that a caller is told so instead of joining a queue
#: nobody can see.
DEFERRED_SUMMARY_MAX_QUEUED = max(
    1,
    int(os.environ.get("MANTISFETCH_DEFERRED_SUMMARY_MAX_QUEUED", "64")),
)

_deferred_summary_sem = threading.BoundedSemaphore(DEFERRED_SUMMARY_MAX_CONCURRENT)
_deferred_summary_waiting = 0
_deferred_summary_waiting_lock = threading.Lock()


@contextlib.contextmanager
def _deferred_summary_slot():
    """Take a summary slot, or say the queue is full.

    Yields True once the slot is held and False when the wait was refused. The
    slot is *not* released here: the timeout path hands ownership to the worker
    thread that is still inside the LLM call, which is what keeps a hung backend
    from piling up more work than the concurrency allows.
    """
    global _deferred_summary_waiting

    if _deferred_summary_sem.acquire(blocking=False):
        yield True
        return
    with _deferred_summary_waiting_lock:
        admitted = _deferred_summary_waiting < DEFERRED_SUMMARY_MAX_QUEUED
        if admitted:
            _deferred_summary_waiting += 1
    if not admitted:
        # Outside the lock: what the caller does with a refusal is a full
        # extraction rewrite under document locks, and holding the admission
        # lock across it would park every other arrival *outside* the counted
        # queue — still holding its ParsedDocument, which is the memory this
        # bound exists to cap.
        yield False
        return
    try:
        _deferred_summary_sem.acquire()
    finally:
        with _deferred_summary_waiting_lock:
            _deferred_summary_waiting -= 1
    yield True
DEFERRED_SUMMARY_LOCAL_OCR_WAIT_SEC = float(
    os.environ.get("MANTISFETCH_DEFERRED_SUMMARY_LOCAL_OCR_WAIT_SEC", "30")
)


# ═══════════════════════════════════════════
# Section stable ID
# ═══════════════════════════════════════════


def _section_sid(title: str, text: str) -> str:
    raw = (title + text[:200]).encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:12]


# ═══════════════════════════════════════════
# Summary generation
# ═══════════════════════════════════════════


# ═══════════════════════════════════════════
# Output file writing
# ═══════════════════════════════════════════


def _reset_generated_output_dirs(doc_dir: Path, include_extracted: bool = True) -> None:
    dirs = ["sections"]
    files = ["sections.json"]
    if include_extracted:
        dirs += ["tables", "images"]
        files += ["tables.json", "images.json", OCR_BLOCKS_SIDECAR_PATH]
    for child in dirs:
        path = doc_dir / child
        if path.exists():
            shutil.rmtree(path)
    for child in files:
        path = doc_dir / child
        if path.exists():
            path.unlink()


#: Artifacts a rewrite deletes before regenerating — the same set
#: _reset_generated_output_dirs clears, so they can be moved aside instead.
_REGENERATED_TREES = ("sections",)
_REGENERATED_FILES = ("sections.json",)
_EXTRACTED_TREES = ("tables", "images")
_EXTRACTED_FILES = ("tables.json", "images.json", OCR_BLOCKS_SIDECAR_PATH)

#: Artifacts a rewrite overwrites in place. They stay readable during the
#: rewrite — preserve_extracted reads the prior manifest — so these are copied
#: rather than moved. All small text files.
_OVERWRITTEN_FILES = (
    "full.md",
    "digest.md",
    "brief.md",
    "manifest.json",
    ".meta.json",
    # The lowercased search caches live under .cache/ next to the OCR caches, but
    # unlike those they are derived from the text this rewrite is replacing. Left
    # behind, doc_search would match the new document's words against the old
    # one's content.
    ".cache/search_full.lower.txt",
    ".cache/search_sections.lower.json",
)

_ROLLBACK_DIR = ".rollback"

#: Where the source a replacement is about to overwrite waits. Separate from
#: _ROLLBACK_DIR because it is taken earlier and outlives the writer's own
#: transaction — see _stash_source.
_SOURCE_ROLLBACK_DIR = ".rollback-source"

#: Written once a rewrite's index commit has landed, removed when the last of
#: its scaffolding is gone. A process that dies in between leaves a directory
#: that looks the same either way — a stashed source and no `.rollback` is both
#: "staged, never committed" and "committed, stash not yet dropped" — and this
#: is what tells the startup sweep which of the two it is looking at.
_REWRITE_COMMITTED = ".rewrite-committed"

#: Inside `.rollback/`: what the rewrite staged, and the text that was indexed
#: before it started. In-process rollback keeps both in memory; a sweep running
#: in the next process has only the directory, so they are written down.
#: `.staged.json` appears only once staging has finished — its absence means
#: staging was interrupted and the untouched artifacts are still in place.
_STAGED_MANIFEST = ".staged.json"
_FTS_BEFORE = ".fts-before.txt"
_INDEX_BEFORE = ".index-before.json"


def _settle_leftovers_locked(docs_dir: Path, doc_id: str, doc_dir: Path) -> list[str]:
    """Settle leftovers as the startup sweep would; return what is still there.

    The caller holds the writer lock, so nothing found can be a rewrite in
    flight. Checked under that same hold rather than trusted from the return
    value: a committed settle reports "committed" even when dropping the stash
    failed and left the marker in place.
    """
    _settle_interrupted_rewrite(doc_dir, docs_dir=docs_dir, doc_id=doc_id, include_stash=True)
    return [
        name
        for name in (_ROLLBACK_DIR, _SOURCE_ROLLBACK_DIR, _REWRITE_COMMITTED)
        if (doc_dir / name).exists()
    ]


def _settle_before_replacing(docs_dir: Path, doc_id: str, doc_dir: Path) -> None:
    """Settle whatever an earlier rewrite of this document left, or refuse.

    `_stash_source` opens by deleting the stash it finds, and staging starts
    from whatever marker and backup are lying around, so leftovers have to be
    dealt with before a replacement touches anything. Held under the writer
    lock, nothing else is rewriting this document — a deferred summary writes
    its marker and backup only while holding it — so anything found here is a
    leftover, and it is settled exactly as the startup sweep would settle it:
    a committed rewrite finishes cleaning up, an uncommitted one is rolled
    back. A refusal used to be all this did; the leftover a cleanup failure
    most often leaves (marker plus stash: committed, stash not yet dropped) is
    perfectly decidable.

    Whatever is still here afterwards refuses the replacement, without the
    document having been touched. Callers run this outside their failure
    recorders, which move the stash themselves.
    """
    with _document_writer_lock(docs_dir, doc_id):
        remaining = _settle_leftovers_locked(docs_dir, doc_id, doc_dir)
    if remaining:
        raise HTTPException(
            500,
            f"document directory {doc_dir.name} still holds {', '.join(remaining)} from a "
            "rewrite that could not be settled; resolve it (see the log) before "
            "replacing it again",
        )


def _stash_source(doc_dir: Path, *, docs_dir: Path, doc_id: str) -> None:
    """Move the stored source aside so a failed replacement can put it back.

    The upload is persisted before the writer runs — the writer needs the record
    it returns, and the temp file it is copied from is gone by then — so by the
    time a rewrite can roll itself back, source/ already holds the replacement's
    bytes. Left there after a failure the caller is told the replace failed while
    downloading the source hands back the new file, and the restored manifest's
    source_sha256 describes one that is no longer on disk (#212).

    Moved rather than copied: it is a rename, so a large upload costs nothing,
    and the replacement is written into a fresh directory either way.
    """
    source = doc_dir / "source"
    stash = doc_dir / _SOURCE_ROLLBACK_DIR
    # The caller holds the writer lock. _settle_before_replacing ran under it
    # too, but in an earlier hold, and a deferred summary of this document can
    # finish in between and leave its scaffolding — a marker that would not
    # unlink, a backup half deleted. Nothing but this function creates a
    # stash and same-id replacements are serialized, so that is all that can
    # appear. Settled again here, in the same hold as the stash: deleting the
    # marker on its own would throw away the only evidence a summary whose
    # backup had already lost its index snapshot ever committed.
    remaining = _settle_leftovers_locked(docs_dir, doc_id, doc_dir)
    if remaining:
        raise RuntimeError(
            f"{doc_dir.name} still holds {', '.join(remaining)} that could not be "
            "settled; refusing to stage a replacement under it"
        )
    shutil.rmtree(stash, ignore_errors=True)
    if source.exists():
        shutil.move(str(source), str(stash))


def _stash_source_locked(docs_dir: Path, doc_id: str, doc_dir: Path) -> None:
    """`_stash_source` for a caller that does not already hold the writer lock."""
    with _document_writer_lock(docs_dir, doc_id):
        _stash_source(doc_dir, docs_dir=docs_dir, doc_id=doc_id)


def _restore_stashed_source(doc_dir: Path) -> None:
    """Put back the source a failed replacement overwrote."""
    stash = doc_dir / _SOURCE_ROLLBACK_DIR
    if not stash.exists():
        return
    source = doc_dir / "source"
    shutil.rmtree(source, ignore_errors=True)
    shutil.move(str(stash), str(source))


def _discard_stashed_source_locked(docs_dir: Path, doc_id: str, doc_dir: Path) -> None:
    """`_discard_stashed_source` under the document's writer lock."""
    with _document_writer_lock(docs_dir, doc_id):
        _discard_stashed_source(doc_dir)


def _discard_stashed_source(doc_dir: Path) -> None:
    """Drop the stash once the replacement has committed.

    An upload whose stored filename differs from the one it replaces does not
    overwrite it, and did not before this stash existed either, so those files
    go back rather than disappearing with the stash.

    Runs after the replacement has committed, so nothing here is worth failing
    the request over — the document is already correct without it.
    """
    stash = doc_dir / _SOURCE_ROLLBACK_DIR
    if stash.exists():
        try:
            source = doc_dir / "source"
            source.mkdir(parents=True, exist_ok=True)
            for kept in stash.iterdir():
                if not (source / kept.name).exists():
                    shutil.move(str(kept), str(source / kept.name))
        except OSError as exc:
            logger.warning("Could not clear the source stash in %s: %s", doc_dir, exc)
            return  # the files are still in it: never rmtree it out from under them
        if not _gone(stash):
            return  # still there to settle, so the marker has to stay
    if (doc_dir / _ROLLBACK_DIR).exists():
        # Cleanup that did not finish. Without the marker the next start reads
        # that backup as a rewrite which never committed, and puts the version
        # this one replaced back over it. Checked here rather than left to the
        # caller, because the two upload paths call this directly.
        return
    # The last step of the rewrite: with the stash gone there is nothing left
    # for a sweep to have to decide about.
    with contextlib.suppress(OSError):
        (doc_dir / _REWRITE_COMMITTED).unlink(missing_ok=True)


def _gone(path: Path) -> bool:
    """Remove a tree and say whether it is actually gone.

    `rmtree(..., ignore_errors=True)` hides a failure, and every caller here
    uses "the scaffolding is gone" to decide that a rewrite needs no further
    settling. A backup left behind with the commit marker already removed reads
    as an uncommitted rewrite on the next start.
    """
    shutil.rmtree(path, ignore_errors=True)
    return not path.exists()


def _forget_staging_then_remove(backup: Path) -> None:
    """Delete a finished rollback's backup, staging record first.

    The tree goes in whatever order rmtree walks it. Die after the search-text
    snapshot is gone but with `.staged.json` still there, and the next sweep
    reads "staging finished, no snapshot" as "this document had no indexed
    text" — and deletes the row it has just put back. With the record gone
    first, an interrupted delete reads as an unfinished staging instead, which
    puts back nothing that is already in place and leaves the search text
    alone.
    """
    with contextlib.suppress(OSError):
        (backup / _STAGED_MANIFEST).unlink(missing_ok=True)
    _gone(backup)


def _put_back_staged(doc_dir: Path, backup: Path, names: list[str]) -> None:
    """Undo one rewrite's staging: every staged name back the way it was.

    Every staged name was in the directory before the rewrite — that is what
    being staged means — so a name with nothing behind it in the backup has
    already been put back. Skipping it rather than deleting the target is what
    makes this safe to resume: a restore interrupted halfway leaves names on
    the list whose only remaining copy is the one it just restored.
    """
    for name in names:
        source = backup / name
        if not source.exists():
            continue
        target = doc_dir / name
        if target.exists():
            shutil.rmtree(target) if target.is_dir() else target.unlink()
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(target))


def _restore_indexed_text(backup: Path, docs_dir: Path | None, doc_id: str | None) -> bool:
    """Put the staged document's indexed text back; False if it did not happen.

    Unlike the in-process rollback, which can only log and carry on, a sweep
    that cannot write the search table has somewhere to put the problem: it
    leaves the backup alone and the next start tries again. A snapshot that
    cannot be read is the same answer — reading nothing as "there was no text"
    would delete the row this is supposed to be restoring.
    """
    fts_path = backup / _FTS_BEFORE
    try:
        body = fts_path.read_text(encoding="utf-8") if fts_path.exists() else None
    except OSError:
        return False
    if not docs_dir or not doc_id:
        return True  # nothing to restore it into
    try:
        from mantisfetch_common.doc_index_store import upsert_fts  # noqa: PLC0415

        upsert_fts(docs_dir, doc_id, body or "")
    except Exception as exc:  # noqa: BLE001 - reported, not raised: one bad
        logger.warning("Could not restore the search index for %s: %s", doc_id, exc)
        return False
    return True


def _rewrite_committed(
    doc_dir: Path, backup: Path, docs_dir: Path | None, doc_id: str | None
) -> bool:
    """Did the interrupted rewrite's index commit land? Ask the index.

    The marker is written just after the commit, and "just after" still has the
    whole JSON export in it — so a process can die with the row committed and
    no marker on disk. The backup holds the index row as it was before the
    rewrite started, and every commit stamps a new `write_id`: a row still
    carrying the one in the snapshot is a commit that never landed.

    The write id rather than the content: a raw replacement's content_hash is
    empty, and a rewrite that only redoes the summary leaves it unchanged, so
    content would read those two as uncommitted however late they died. The id
    alone rather than the whole row: a web capture's summary status lands on
    the same row without being a rewrite, and must not be mistaken for one.

    Answers False whenever it cannot tell, because the two mistakes are not
    equal. Rolling back a committed rewrite leaves the index describing a
    version that is not on disk, which is repairable. Finishing one that never
    committed deletes the only copy of the previous version.
    """
    if docs_dir is None or doc_id is None:
        return False
    try:
        snapshot = json.loads((backup / _INDEX_BEFORE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(snapshot, dict) or snapshot == _INDEX_UNKNOWN:
        return False
    try:
        from mantisfetch_common.doc_index_store import get_document  # noqa: PLC0415

        entry = get_document(docs_dir, doc_id)
    except Exception as exc:  # noqa: BLE001 - an unreadable index decides nothing
        logger.warning("Could not read the index while settling %s: %s", doc_id, exc)
        return False
    if entry is None:
        return False
    # A row predating this field has none on either side, which is the same
    # answer: the rewrite that would have stamped one never committed.
    return entry.get("write_id") != snapshot.get("write_id")


def _settle_interrupted_rewrite(
    doc_dir: Path,
    *,
    docs_dir: Path | None = None,
    doc_id: str | None = None,
    include_stash: bool = True,
) -> str | None:
    """Finish or undo a rewrite a previous process died inside.

    `_restore_on_failure` recovers from exceptions; a SIGKILL, an OOM or a power
    cut is not one, and what it leaves behind is a document whose products have
    been moved into `.rollback/` while its manifest and index still describe
    them. Nothing read them back: the next rewrite started by deleting the
    scaffolding, which could be the only copy of the previous version left.

    The marker written at commit time is what makes the two cases
    distinguishable, so this never guesses:

    - marker present — the index commit landed. Finish the cleanup: drop the
      backup, fold the stash back in, remove the marker.
    - no marker — it did not. Put the staged artifacts, the stashed source and
      the indexed text back, so the document is the one it was before.

    Idempotent, and the caller holds the document's writer lock.

    `include_stash=False` leaves `.rollback-source` alone, for the one caller
    that cannot tell a leftover from its own: a replacement stashes the source
    before the rewrite starts, so by the time `_restore_on_failure` runs, the
    stash it would find is the live one. Only the startup sweep, which runs
    before any request, sees a stash that can only be a leftover.

    Returns "committed", "rolled_back", "incomplete" — settled as far as it
    safely could, evidence kept for the next attempt — or None when there was
    nothing to do.
    """
    backup = doc_dir / _ROLLBACK_DIR
    stash = doc_dir / _SOURCE_ROLLBACK_DIR
    marker = doc_dir / _REWRITE_COMMITTED
    if not (backup.exists() or (include_stash and stash.exists()) or marker.exists()):
        return None

    if marker.exists() or _rewrite_committed(doc_dir, backup, docs_dir, doc_id):
        if not marker.exists():
            # Write the verdict down before deleting what it was read from:
            # the backup holds the snapshot it was read from, and once that is
            # gone a stash left behind is all the next start would see.
            with contextlib.suppress(OSError):
                marker.touch()
            if not marker.exists():
                logger.warning("Left %s staged: its commit could not be recorded", doc_dir)
                return "incomplete"
        _gone(backup)
        if include_stash:
            # Removes the marker itself, and only once nothing is left for it
            # to speak for.
            _discard_stashed_source(doc_dir)
        else:
            # The caller is about to stage a new rewrite, so the previous one's
            # marker has to be gone first — left here, it would make the new
            # backup look committed. Either one that will not go means the old
            # rewrite is not settled, and the new one must not start.
            if not backup.exists():
                with contextlib.suppress(OSError):
                    marker.unlink(missing_ok=True)
            if backup.exists() or marker.exists():
                logger.warning("Left %s staged: the previous commit would not clear", doc_dir)
                return "incomplete"
        return "committed"

    if backup.exists():
        staged: list[str] | None = None
        manifest_path = backup / _STAGED_MANIFEST
        if manifest_path.exists():
            try:
                recorded = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                # There and unreadable is not the same as never written. Taking
                # it for an interrupted staging would restore only the moved
                # artifacts, leave the copied ones from the replacement in
                # place, and then delete the backup holding the rest.
                logger.warning(
                    "Left %s staged: its staging record could not be read: %s", doc_dir, exc
                )
                return "incomplete"
            if isinstance(recorded, dict) and isinstance(recorded.get("staged"), list):
                staged = [n for n in recorded["staged"] if isinstance(n, str)]
            else:
                logger.warning("Left %s staged: its staging record is not usable", doc_dir)
                return "incomplete"
        staging_finished = staged is not None
        if staged is None:
            # Staging never finished, so nothing new has been written yet.
            # Only the moved names can be missing from the directory — the
            # overwritten ones are copied, leaving the originals in place —
            # and restoring a copied name wholesale would take `.cache/` with
            # it, which also holds OCR pages this rewrite never staged.
            staged = [
                name
                for name in (
                    list(_REGENERATED_TREES)
                    + list(_REGENERATED_FILES)
                    + list(_EXTRACTED_TREES)
                    + list(_EXTRACTED_FILES)
                )
                if (backup / name).exists()
            ]
        _put_back_staged(doc_dir, backup, staged)
        if staging_finished and not _restore_indexed_text(backup, docs_dir, doc_id):
            # The text on disk is the old one and the search table still holds
            # the replacement's. Keeping the backup is what makes that fixable:
            # the next sweep finds the same scaffolding, skips the artifacts it
            # already put back, and retries this.
            logger.warning("Left %s staged: its indexed text could not be put back", doc_dir)
            return "incomplete"
        _forget_staging_then_remove(backup)
    if include_stash:
        _restore_stashed_source(doc_dir)
    return "rolled_back"


@contextlib.contextmanager
def _restore_on_failure(
    doc_dir: Path,
    *,
    include_extracted: bool,
    docs_dir: Path | None = None,
    doc_id: str | None = None,
):
    """Put the document back the way it was if this rewrite does not finish.

    Rewrites replace in place: the generated directories are deleted before the
    new ones are written, and the manifest lands before the index is updated. A
    failure anywhere in between left a document that was part old and part new —
    reported to the caller as a failed replace while what is on disk had already
    changed (#212).

    The artifacts that would be deleted move aside, so the rewrite still starts
    from a clean directory; the ones that are overwritten in place are copied,
    because the rewrite reads some of them back (preserve_extracted carries the
    prior manifest's table and image entries forward).

    The document's searchable text is part of the same state even though it is
    not a file in this directory: the writer pushes it into the library-wide FTS
    table before the manifest lands, so a rollback that stopped at the filesystem
    would leave the old text on disk and the replacement's words matching this
    doc_id. The indexed body is kept and put back verbatim — re-deriving it from
    the restored full.md would drop the section titles that also go into it.

    Staging can fail too — a move can succeed and the copy after it hit a full
    disk — so it runs under the same recovery: whatever was already set aside
    goes back, and nothing is left in .rollback/.
    """
    backup = doc_dir / _ROLLBACK_DIR
    # Not a blind rmtree: scaffolding already here belongs to a rewrite an
    # earlier process did not finish, and it may be the only copy of the
    # document's previous version. Settle it first, then start.
    if (
        _settle_interrupted_rewrite(doc_dir, docs_dir=docs_dir, doc_id=doc_id, include_stash=False)
        == "incomplete"
    ):
        # Settling kept the backup because something it needed would not read
        # or would not write. Staging over it would delete that evidence and
        # leave nothing to repair the document from, so this rewrite is the
        # one that gives way: a refused write is recoverable, a lost previous
        # version is not.
        raise RuntimeError(
            f"{doc_dir} still holds a rewrite that could not be settled; "
            "resolve it before writing this document again"
        )
    shutil.rmtree(backup, ignore_errors=True)
    moved: list[str] = []
    copied: list[str] = []
    fts_before = _read_search_index(docs_dir, doc_id)
    index_before = _read_index_entry(docs_dir, doc_id)

    def _put_back() -> None:
        _put_back_staged(doc_dir, backup, moved + copied)
        # The text before the backup goes, and the backup goes staging record
        # first (see _forget_staging_then_remove). If the restore below fails
        # — it only logs — the row keeps the replacement's text, and a later
        # sweep leaves it rather than deleting it: a stale entry is repairable
        # by the next write, a missing one is not noticed by anyone.
        _restore_search_index(docs_dir, doc_id, fts_before)
        _forget_staging_then_remove(backup)

    try:
        if doc_dir.exists():
            backup.mkdir(parents=True, exist_ok=True)
            if fts_before is not None:
                (backup / _FTS_BEFORE).write_text(fts_before, encoding="utf-8")
            # Written even when there was no row: "this document had no index
            # entry" is an answer, and a first write that commits and then dies
            # before its marker has to be recognisable as committed. Absent and
            # empty are different things here.
            _write_json(backup / _INDEX_BEFORE, index_before)
            names = list(_REGENERATED_TREES) + list(_REGENERATED_FILES)
            if include_extracted:
                names += list(_EXTRACTED_TREES) + list(_EXTRACTED_FILES)
            for name in names:
                current = doc_dir / name
                if current.exists():
                    shutil.move(str(current), str(backup / name))
                    moved.append(name)
            for name in _OVERWRITTEN_FILES:
                current = doc_dir / name
                if current.exists():
                    (backup / name).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(current, backup / name)
                    copied.append(name)
            # Written last, so its presence means the staging above finished.
            # Until then a sweep must put back only what it finds and delete
            # nothing: the artifacts not yet moved are still the live ones.
            _write_json(backup / _STAGED_MANIFEST, {"staged": moved + copied})
    except BaseException:
        _put_back()
        raise

    try:
        yield
    except BaseException:
        _put_back()
        raise
    # The index commit has landed. Say so before removing the evidence of the
    # rewrite, so a process that dies in the next few milliseconds is not read
    # as one that never committed.
    marker = doc_dir / _REWRITE_COMMITTED
    if doc_dir.exists():
        with contextlib.suppress(OSError):
            marker.touch()
        if not marker.exists():
            # Same rule the sweep follows: the backup carries the snapshot that
            # says this committed, so it outlives a verdict that would not
            # write. Left here, the next start settles it.
            logger.warning("Could not record the commit for %s; leaving it staged", doc_dir)
            return
    if _gone(backup) and not (doc_dir / _SOURCE_ROLLBACK_DIR).exists():
        # Nothing left that a sweep could misread, so the marker would only be
        # litter. A backup that would not go keeps it: without the marker the
        # next start reads that backup as a rewrite that never committed.
        with contextlib.suppress(OSError):
            (doc_dir / _REWRITE_COMMITTED).unlink(missing_ok=True)


#: What the staging snapshot says when the index could not be read at all.
#: Distinct from `{}`, which says the document had no row — a snapshot that
#: cannot be compared must not be read as one that compared equal.
_INDEX_UNKNOWN = {"snapshot": "unavailable"}


def _read_index_entry(docs_dir: Path | None, doc_id: str | None) -> dict[str, Any]:
    """The document's index row, `{}` for no row, or `_INDEX_UNKNOWN` if unread.

    The three are different answers and the recovery decision turns on which
    one it got: a row that still carries the snapshot's write_id is a commit
    that never landed, no row at all is a first write, and a read that failed
    settles nothing — the only safe reading of it is to roll back.
    """
    if not docs_dir or not doc_id:
        return {}
    try:
        from mantisfetch_common.doc_index_store import get_document  # noqa: PLC0415

        return get_document(docs_dir, doc_id) or {}
    except Exception as exc:  # noqa: BLE001 - recorded as unknown, not as absent
        logger.warning("Could not read the index entry for %s: %s", doc_id, exc)
        return dict(_INDEX_UNKNOWN)


def _read_search_index(docs_dir: Path | None, doc_id: str | None) -> str | None:
    """The document's currently indexed text, or None if it has none."""
    if not docs_dir or not doc_id:
        return None
    try:
        from mantisfetch_common.doc_index_store import read_fts  # noqa: PLC0415

        return read_fts(docs_dir, doc_id)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("Could not read the search index for %s: %s", doc_id, exc)
        return None


def _restore_search_index(docs_dir: Path | None, doc_id: str | None, body: str | None) -> None:
    """Put back the text that was indexed before this rewrite started.

    Only the FTS row: an empty body deletes it and writes nothing back, which is
    what "there was no indexed text before" means. Reaching for delete_document
    here would also drop the document's entry from the library index — a document
    can legitimately have an index entry and no FTS row (an empty parse, or an
    FTS read this rollback could not complete), and a failed replacement of one
    would have deleted it from the library.
    """
    if not docs_dir or not doc_id:
        return
    try:
        from mantisfetch_common.doc_index_store import upsert_fts  # noqa: PLC0415

        upsert_fts(docs_dir, doc_id, body or "")
    except Exception as exc:  # pragma: no cover - never mask the original failure
        logger.warning("Could not restore the search index for %s: %s", doc_id, exc)


def _clear_search_index(docs_dir: Path, doc_id: str) -> None:
    """Drop the document's indexed text.

    An empty body deletes the row rather than storing emptiness — see
    _restore_search_index, which relies on the same behaviour. Never raises: a
    stale FTS row is worth a warning, not the loss of a write that succeeded.
    """
    try:
        from mantisfetch_common.doc_index_store import upsert_fts  # noqa: PLC0415

        upsert_fts(docs_dir, doc_id, "")
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("Could not clear the search index for %s: %s", doc_id, exc)


def _resolve_extracted_outputs(
    doc_dir: Path, doc_id: str, parsed: ParsedDocument, preserve_extracted: bool
) -> tuple[int, int, list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Write tables/images/ocr-blocks from `parsed`, or keep the existing on-disk
    artifacts and carry their manifest metadata forward when preserving.

    The summary-retry path reconstructs `parsed` from storage with no
    pages/tables/images/ocr_blocks; regenerating would wipe those artifacts, so
    preserve_extracted keeps them untouched and reuses the prior manifest's
    table/image/layout entries. Returns
    (table_count, image_count, table_entries, image_entries, layout_entry).
    """
    if preserve_extracted:
        prior: dict[str, Any] = {}
        manifest_path = doc_dir / "manifest.json"
        if manifest_path.exists():
            try:
                prior = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                prior = {}
        table_entries = prior.get("tables") if isinstance(prior.get("tables"), list) else []
        image_entries = prior.get("images") if isinstance(prior.get("images"), list) else []
        layout_entry = (
            prior.get("layout")
            if isinstance(prior.get("layout"), dict)
            else _build_layout_manifest_entry(available=False)
        )
        # Prefer counting the carried-forward entries so documents written before
        # the count fix self-heal on a summary rewrite; fall back to the prior
        # count for legacy manifests that had a count but no entries list.
        prior_table_count = (
            len(table_entries) if table_entries else int(prior.get("table_count") or 0)
        )
        parsed.table_count = prior_table_count
        return (
            prior_table_count,
            int(prior.get("image_count") or 0),
            table_entries,
            image_entries,
            layout_entry,
        )

    table_entries = _write_tables(doc_dir, parsed)
    if table_entries:
        _write_json(doc_dir / "tables.json", table_entries)
    image_entries = _write_images(doc_dir, parsed)
    if image_entries:
        _write_json(doc_dir / "images.json", image_entries)
    layout_entry = _build_layout_manifest_entry(available=False)
    if parsed.ocr_blocks is not None:
        layout_entry = _write_ocr_blocks_sidecar(
            doc_dir,
            OCRBlocksSidecar(
                doc_id=doc_id,
                pages=parsed.ocr_blocks.pages,
                version=parsed.ocr_blocks.version,
                coordinate_system=parsed.ocr_blocks.coordinate_system,
            ),
        )
    # Count what was actually materialized on disk. parsed.table_count only sees
    # parse-time tables (native PDF + OCR-text markdown); the geometry-reconstructed
    # "layout" tables are built HERE from ocr_blocks by _write_tables — and for a
    # scanned document those are all of its tables, so the parse-time count is
    # structurally 0 (observed: table_count=0 while tables.json held 125 tables).
    # Sync parsed.table_count so the parse response (built from parsed after
    # persist) agrees with the manifest.
    table_count = len(table_entries)
    parsed.table_count = table_count
    return (table_count, len(parsed.images), table_entries, image_entries, layout_entry)


def _build_doc_meta(
    doc_id: str,
    parsed: ParsedDocument,
    *,
    table_count: int,
    image_count: int,
    metadata: dict[str, Any] | None,
    source_record: dict[str, Any] | None,
    content_type: str | None,
    storage_path: str,
) -> dict[str, Any]:
    """Build the .meta.json dict shared by write_output / write_output_extract_only."""
    return {
        "doc_id": doc_id,
        "filename": parsed.filename,
        "file_type": parsed.file_type,
        "total_pages": parsed.total_pages,
        "section_count": len(parsed.sections),
        "ocr_page_count": parsed.ocr_page_count,
        "ocr_failed_page_count": len(parsed.ocr_failed_pages),
        "ocr_failed_pages": list(parsed.ocr_failed_pages),
        "table_count": table_count,
        "image_count": image_count,
        "created_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "metadata": metadata or {},
        "parse_metadata": parsed.metadata or {},
        "source_file": source_record or {},
        "content_type": content_type or "General",
        "storage_path": storage_path,
        "sections": [
            {
                "index": sec.index,
                "sid": sec.sid,
                "title": sec.title,
                "page_range": sec.page_range,
                "page_start": _page_bounds(sec.page_range)[0],
                "page_end": _page_bounds(sec.page_range)[1],
                "char_count": len(sec.text),
                "image_refs": list(sec.image_refs),
            }
            for sec in parsed.sections
        ],
    }


def _content_hash_of(parsed: ParsedDocument) -> str:
    full_text = "\n".join(sec.text for sec in parsed.sections)
    return "sha256:" + hashlib.sha256(full_text.encode("utf-8", errors="ignore")).hexdigest()


def _generation_token(
    parsed: ParsedDocument,
    tags: list[str] | None,
    metadata: dict[str, Any] | None,
    source_record: dict[str, Any] | None,
) -> str:
    """A per-parse identity that changes on every replace.

    Includes the section text plus the caller-supplied filename/tags/metadata/
    source_record — the fields a replace=true re-parse can change even when the
    extracted text is byte-identical. Deliberately excludes ``parsed.metadata``
    (summary status), which _set_summary_metadata mutates on every write, so the
    token stays stable across a single worker's pending→running→completed writes.
    """
    payload = json.dumps(
        {
            "content_hash": _content_hash_of(parsed),
            "filename": parsed.filename,
            "tags": sorted(tags) if tags else [],
            "metadata": metadata or {},
            "source": source_record or {},
        },
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    )
    return "sha256:" + hashlib.sha256(payload.encode("utf-8", errors="ignore")).hexdigest()


def _manifest_generation(doc_dir: Path) -> str | None:
    """Read the generation token recorded in an existing manifest, or None if absent."""
    try:
        with (doc_dir / "manifest.json").open(encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    prov = data.get("provenance")
    if isinstance(prov, dict):
        value = prov.get("generation")
        if isinstance(value, str) and value:
            return value
    return None


def _skip_stale_generation(doc_id: str, doc_dir: Path, generation: str) -> bool:
    """B1: a background deferred-summary thread holds a snapshot of `parsed`. If the
    same doc_id was re-parsed (replace=true) while the LLM ran, the on-disk manifest
    now carries a different generation token; any write here (success, running, or
    failed placeholder) would roll the doc back to the stale parse. Detect that and
    skip. Must run before any disk mutation (e.g. _reset_generated_output_dirs).

    Also skip when the manifest is gone: every guarded write is a deferred-summary
    update of a doc whose parse already wrote the manifest synchronously (see the
    un-guarded write_output_extract_only before the deferred thread is spawned), so
    a missing manifest here means the doc was deleted (DELETE /library/{doc_id})
    mid-flight — writing would resurrect it after the delete reported success. A
    manifest that exists but carries no generation token (legacy) is not a deletion.
    """
    if not (doc_dir / "manifest.json").exists():
        logger.warning(
            "Skipping deferred write for %s: doc was deleted while its summary ran", doc_id
        )
        return True
    existing = _manifest_generation(doc_dir)
    if existing is not None and existing != generation:
        logger.warning(
            "Skipping stale deferred write for %s: on-disk generation %s != "
            "expected %s (a newer parse replaced this doc)",
            doc_id,
            existing,
            generation,
        )
        return True
    return False


class _WriterLock:
    """A threading lock that a WeakValueDictionary can hold — locks themselves
    cannot be weak-referenced."""

    __slots__ = ("lock", "__weakref__")

    def __init__(self) -> None:
        self.lock = threading.Lock()


_document_writer_locks: weakref.WeakValueDictionary[str, _WriterLock] = (
    weakref.WeakValueDictionary()
)
_document_writer_locks_guard = threading.Lock()


@contextlib.contextmanager
def _document_writer_lock(docs_dir: Path, doc_id: str):
    """Serialize everything that rewrites or removes one document, across threads.

    Keyed by doc_id rather than by product directory: a document is one document
    whichever content-type directory it currently sits in, and a delete clears
    every candidate layout at once, so a per-directory key would let a writer and
    a delete hold different locks for the same document. Scoped to the library so
    two of them never contend over a shared id.

    Weak values so a document nothing is touching holds nothing; a caller keeps
    the entry alive for as long as it needs it, which is exactly as long as
    anything else could collide with it.
    """
    key = f"{docs_dir}\\0{doc_id}"
    with _document_writer_locks_guard:
        holder = _document_writer_locks.get(key)
        if holder is None:
            holder = _WriterLock()
            _document_writer_locks[key] = holder
    with holder.lock:
        yield


def _delete_doc_serialized(docs_dir: Path, doc_id: str) -> bool:
    """_delete_doc, held against any writer working on the same document."""
    with _document_writer_lock(docs_dir, doc_id):
        return _delete_doc(docs_dir, doc_id)


def _read_manifest_actor(doc_dir: Path) -> Actor:
    """``(created_by, created_via)`` from a document's manifest, or two Nones."""
    try:
        manifest = json.loads((doc_dir / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return (None, None)
    provenance = manifest.get("provenance") if isinstance(manifest, dict) else None
    if not isinstance(provenance, dict):
        return (None, None)
    return (provenance.get("created_by"), provenance.get("created_via"))


def _actor_provenance(doc_dir: Path, actor: Actor | None) -> dict[str, str | None]:
    """The two ownership fields for a manifest being (re)written.

    SharedSpecs IRP 20260908 P1. A writer that was not handed an actor is
    rewriting a document that already has one — the deferred-summary write-back
    re-runs these same writers once the LLM answers — so it carries the recorded
    values forward instead of blanking them. Only a write that arrived over the
    wire has anything new to say, and it says it through ``actor``.
    """
    created_by, created_via = actor if actor is not None else _read_manifest_actor(doc_dir)
    return {"created_by": created_by, "created_via": created_via}


def _shared_for_rewrite(doc_dir: Path, shared: bool | None) -> bool:
    """The sharing flag a rewrite should persist.

    An upload says so explicitly. A summary rewrite passes None and must
    keep whatever the manifest says now: the owner may have cancelled
    sharing while the summary was in flight, and defaulting to false would
    drop a share the upload set. Read under the document writer lock, which
    the rewrite already holds, so a PUT cannot land between this read and
    the write.
    """
    if shared is not None:
        return bool(shared)
    try:
        manifest = json.loads((doc_dir / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(manifest, dict) and manifest.get("shared") is True


def _row_discoverable(entry: dict[str, Any], actor: Actor | None) -> bool:
    """Whether a library search may return this index row.

    Switch off: everything. Switch on (IRP 20261003 D2): a web capture is
    public; a shared document is visible to every caller; anything else is
    visible only to the ``human:`` identity that uploaded it, compared as
    the stored string. An empty ``created_by`` is not a match.
    """
    if not owner_scoped_discovery_enabled():
        return True
    if entry.get("file_type") == "web_capture":
        return True
    if entry.get("shared") is True:
        return True
    caller = actor[0] if actor else None
    created_by = entry.get("created_by")
    return isinstance(caller, str) and isinstance(created_by, str) and caller == created_by


def _visible_documents(
    documents: list[dict[str, Any]], actor: Actor | None
) -> list[dict[str, Any]]:
    if not owner_scoped_discovery_enabled():
        return documents
    return [entry for entry in documents if _row_discoverable(entry, actor)]


def _ownership_kwargs(entry: dict[str, Any]) -> dict[str, Any]:
    created_by = entry.get("created_by")
    return {
        "created_by": created_by if isinstance(created_by, str) and created_by else None,
        "shared": entry.get("shared") is True,
    }


def _reject_unowned_replace(docs_dir: Path, doc_id: str, actor: Actor | None) -> None:
    """403 unless this caller is the recorded owner. No-op when the switch is off.

    An empty ``created_by`` has no owner, so nobody may replace it. Delete
    is a different rule and is not checked here.
    """
    if not owner_scoped_discovery_enabled():
        return
    try:
        doc_dir = _resolve_doc_dir(docs_dir, doc_id)
    except HTTPException:
        return
    created_by, _ = _read_manifest_actor(doc_dir)
    caller = actor[0] if actor else None
    if not isinstance(caller, str) or caller != created_by:
        raise HTTPException(403, "only the document owner can replace it")


#: How long a deferred write waits for an in-flight replacement of its document
#: to settle before giving up, and how often it looks. A replacement holds its
#: stash for as long as its parse and any synchronous summary take; one that
#: never settles is a leftover the startup sweep could not finish.
_DEFERRED_WRITE_REPLACEMENT_WAIT_SEC = 1800.0
_DEFERRED_WRITE_POLL_SEC = 0.5

#: Set on a deferred-summary thread around the writes it makes while holding a
#: summary slot. Those skip instead of waiting: the slot is shared by every
#: document, and holding it through a wait on one document's replacement would
#: stall all the others with no LLM call running.
_deferred_write_mode = threading.local()


@contextlib.contextmanager
def _skip_rather_than_wait(enabled: bool = True):
    previous = getattr(_deferred_write_mode, "skip", False)
    _deferred_write_mode.skip = enabled or previous
    try:
        yield
    finally:
        _deferred_write_mode.skip = previous


def _reversible_rewrite(impl):
    """Give a writer all-or-nothing semantics against the document on disk.

    Both writers resolve the document directory from the same arguments, so the
    wrapper can work it out without the writer handing it over — and wrapping
    rather than restructuring keeps the writers' bodies exactly as they were. The
    arguments are read back through the writer's own signature, so a caller that
    passes them positionally is understood the same way the writer understands
    it; reading kwargs alone would silently back up the wrong directory.

    The stale-generation guard runs here rather than inside the writer. Staging is
    a disk mutation like any other — it moves sections/ aside — and a writer that
    then declines to write leaves through the success path, which drops the
    holdings along with the newer parse's sections. The check has to come first,
    for the same reason it already had to come before _reset_generated_output_dirs.

    Check and rewrite run under a per-document lock shared by every writer. The
    guard reads the on-disk generation and then acts on it, so without one a
    deferred-summary writer could pass the check, have a replacement land while
    it worked, and roll the document back to the parse it was summarising —
    exactly the case the guard exists to prevent. The parse handler's own per-doc
    lock cannot cover this: it is an asyncio.Lock held by the request coroutine,
    and the deferred writer is a plain thread that can never take it. This one is
    a threading lock and both writers reach it, whichever arrives first.
    """
    signature = inspect.signature(impl)

    @functools.wraps(impl)
    def wrapper(*args, **kwargs):
        bound = signature.bind(*args, **kwargs)
        bound.apply_defaults()
        a = bound.arguments
        doc_id, output_dir, content_type = a["doc_id"], a["output_dir"], a["content_type"]
        doc_dir = output_dir / _doc_storage_rel_path(
            doc_id, _normalize_content_type(content_type) if content_type else None
        )
        guarded = a["guard_stale_generation"]
        waited_since: float | None = None
        while True:
            with _document_writer_lock(output_dir, doc_id):
                if guarded and _skip_stale_generation(
                    doc_id,
                    doc_dir,
                    _generation_token(a["parsed"], a["tags"], a["metadata"], a["source_record"]),
                ):
                    return None
                if not (guarded and (doc_dir / _SOURCE_ROLLBACK_DIR).exists()):
                    with _restore_on_failure(
                        doc_dir,
                        include_extracted=not a.get("preserve_extracted", False),
                        docs_dir=output_dir,
                        doc_id=doc_id,
                    ):
                        return impl(*args, **kwargs)
                # A replacement has stashed the source and not committed yet —
                # the generation check above still passes, because the manifest
                # it reads is the one being replaced. A background write that
                # committed now would leave a commit marker beside a stash it
                # does not own, and the startup sweep would read that marker as
                # the replacement's commit and throw the old source away (#309).
                # Everything else that writes is serialized behind the doc_id
                # lock the replacement holds; this is the one that is not.
                #
                # So it waits, outside the lock, for the replacement to settle,
                # and then asks again: committed, and the generation check skips
                # it as stale; rolled back, and it lands on the version it was
                # computed for — which is what happened before the wait existed.
                # Only guarded writes come here, and they all run on deferred-
                # summary daemon threads, never on the event loop.
                if getattr(_deferred_write_mode, "skip", False):
                    logger.info(
                        "Skipping deferred placeholder write for %s: a replacement is "
                        "in flight and this thread holds a summary slot",
                        doc_id,
                    )
                    return None
                now = time.monotonic()
                if waited_since is None:
                    waited_since = now
                    logger.info(
                        "Deferred write for %s waiting for an in-flight replacement", doc_id
                    )
                elif now - waited_since >= _DEFERRED_WRITE_REPLACEMENT_WAIT_SEC:
                    logger.warning(
                        "Giving up deferred write for %s: %s still present after %.0fs — "
                        "an incomplete replacement is waiting to be settled",
                        doc_id,
                        _SOURCE_ROLLBACK_DIR,
                        now - waited_since,
                    )
                    return None
            time.sleep(_DEFERRED_WRITE_POLL_SEC)

    return wrapper


@_reversible_rewrite
def _write_output_impl(
    doc_id: str,
    parsed: ParsedDocument,
    digest: str,
    brief: str,
    output_dir: Path,
    tags: list[str] | None = None,
    source: str = "upload",
    original_path: str | None = None,
    metadata: dict[str, Any] | None = None,
    source_record: dict[str, Any] | None = None,
    content_type: str | None = None,
    preserve_extracted: bool = False,
    guard_stale_generation: bool = False,
    actor: Actor | None = None,
    shared: bool | None = None,
):
    normalized_content_type = _normalize_content_type(content_type) if content_type else None
    storage_path = _doc_storage_rel_path(doc_id, normalized_content_type)
    doc_dir = output_dir / storage_path
    sections_dir = doc_dir / "sections"

    content_hash = _content_hash_of(parsed)
    # guard_stale_generation is consumed by _reversible_rewrite, which has to run
    # the check before it stages the rollback; the token is recomputed here only
    # because the manifest carries it.
    generation = _generation_token(parsed, tags, metadata, source_record)

    doc_dir.mkdir(parents=True, exist_ok=True)
    _reset_generated_output_dirs(doc_dir, include_extracted=not preserve_extracted)
    sections_dir.mkdir(exist_ok=True)
    output_locale = _parsed_document_locale(parsed)

    table_count, image_count, table_entries, image_entries, layout_entry = (
        _resolve_extracted_outputs(doc_dir, doc_id, parsed, preserve_extracted)
    )

    meta = _build_doc_meta(
        doc_id,
        parsed,
        table_count=table_count,
        image_count=image_count,
        metadata=metadata,
        source_record=source_record,
        content_type=normalized_content_type,
        storage_path=storage_path,
    )
    _write_json(doc_dir / ".meta.json", meta)
    logger.info(".meta.json written")

    _write_text(doc_dir / "digest.md", f"# {doc_id}: {parsed.filename}\n\n{digest}\n")
    logger.info("digest.md written")

    brief_header = tmpl_for_locale(
        output_locale,
        "brief_header",
        doc_id=doc_id,
        filename=parsed.filename,
        pages=parsed.total_pages,
        sections=len(parsed.sections),
        ocr_pages=parsed.ocr_page_count,
    )
    _write_text(doc_dir / "brief.md", brief_header + brief + "\n")
    logger.info("brief.md written")

    full_parts = [
        f"{'#' * min(sec.level + 1, 4)} {sec.title}\n\n{sec.text}" for sec in parsed.sections
    ]
    full_body = f"# {parsed.filename}\n\n" + "\n\n---\n\n".join(full_parts) + "\n"
    _write_text(doc_dir / "full.md", full_body)
    logger.info("full.md written")

    section_cache_rows: list[dict] = []
    for sec in parsed.sections:
        sec_filename = f"{sec.index:02d}-{sec.sid}-{_safe_filename(sec.title)}.md"
        sec_content = tmpl_for_locale(
            output_locale,
            "section_header",
            title=sec.title,
            index=sec.index,
            sid=sec.sid,
            page_range=sec.page_range,
        )
        if sec.summary:
            sec_content += tmpl_for_locale(
                output_locale, "section_summary_line", summary=sec.summary
            )
        sec_content += sec.text + "\n"
        _write_text(sections_dir / sec_filename, sec_content)
        # Cache the full on-disk section body (header + summary + text) so
        # search_text matches the same strings the live file scan used to.
        section_cache_rows.append(
            {
                "sid": sec.sid,
                "title": sec.title,
                "text": sec_content,
                "file": f"sections/{sec_filename}",
                "page_range": sec.page_range,
            }
        )
    logger.info(f"sections/ ({len(parsed.sections)} files)")
    # B2: lowercase search cache so /library/search_text does not re-scan raw files.
    try:
        from mantisfetch_common.search_cache import write_search_cache

        write_search_cache(
            doc_dir,
            full_text=full_body,
            sections=section_cache_rows,
            doc_id=doc_id,
            docs_dir=output_dir,
        )
    except Exception:  # noqa: BLE001 — cache is best-effort
        logger.warning("search text cache write failed for %s", doc_id, exc_info=True)
        # Drop any half-written / prior cache so search falls back to live files.
        try:
            from mantisfetch_common.search_cache import invalidate_search_cache

            invalidate_search_cache(doc_dir)
        except Exception:  # noqa: BLE001
            pass

    # manifest.json + v3 provenance (content_hash computed at function top)
    recorded_shared = _shared_for_rewrite(doc_dir, shared)
    ownership = _actor_provenance(doc_dir, actor)
    manifest = {
        "doc_id": doc_id,
        "filename": parsed.filename,
        "file_type": parsed.file_type,
        "source": source,
        "content_type": normalized_content_type or "General",
        "storage_path": storage_path,
        "shared": recorded_shared,
        "tags": list(tags) if tags else [],
        "total_pages": parsed.total_pages,
        "section_count": len(parsed.sections),
        "table_count": table_count,
        "image_count": image_count,
        "ocr_page_count": parsed.ocr_page_count,
        "ocr_failed_page_count": len(parsed.ocr_failed_pages),
        "ocr_failed_pages": list(parsed.ocr_failed_pages),
        "metadata": metadata or {},
        "parse_metadata": parsed.metadata or {},
        "source_file": source_record or {},
        "paths": {
            "digest": "digest.md",
            "brief": "brief.md",
            "full": "full.md",
            "sections_dir": "sections/",
            "sections": "sections.json",
            "tables_dir": "tables/",
            "tables": "tables.json",
            "images_dir": "images/",
            "images": "images.json",
            "ocr_blocks": layout_entry["ocr_blocks_path"],
        },
        "sections": [
            _build_section_entry(
                sec,
                summary_preview=(sec.summary[:120] + "...") if len(sec.summary) > 120 else sec.summary,
            )
            for sec in parsed.sections
        ],
        "tables": table_entries,
        "images": image_entries,
        "layout": layout_entry,
        "provenance": {
            "source": source,
            "source_url": original_path or str(parsed.filename),
            "created_at": meta["created_at"],
            **ownership,
            "content_hash": content_hash,
            "generation": generation,
            "source_kind": (source_record or {}).get("kind", ""),
            "source_filename": (source_record or {}).get("filename", ""),
            "source_ref": (source_record or {}).get("ref", ""),
            "source_sha256": (source_record or {}).get("sha256", ""),
            "source_size_bytes": (source_record or {}).get("size_bytes", 0),
        },
    }
    _attach_table_refs(manifest["sections"], table_entries)
    _write_json(doc_dir / "sections.json", manifest["sections"])
    _write_json(doc_dir / "manifest.json", manifest)
    logger.info("manifest.json written")

    _update_doc_index(
        output_dir,
        meta,
        digest,
        tags=tags,
        source=source,
        source_url=original_path or str(parsed.filename),
        content_hash=content_hash,
        metadata=metadata,
        source_record=source_record,
        content_type=normalized_content_type,
        storage_path=storage_path,
        created_by=ownership["created_by"],
        created_via=ownership["created_via"],
        shared=recorded_shared,
    )


@_reversible_rewrite
def _write_output_extract_only_impl(
    doc_id: str,
    parsed: ParsedDocument,
    output_dir: Path,
    tags: list[str] | None = None,
    source: str = "upload",
    metadata: dict[str, Any] | None = None,
    source_record: dict[str, Any] | None = None,
    summary_placeholder: str | None = None,
    content_type: str | None = None,
    preserve_extracted: bool = False,
    guard_stale_generation: bool = False,
    actor: Actor | None = None,
    shared: bool | None = None,
):
    normalized_content_type = _normalize_content_type(content_type) if content_type else None
    storage_path = _doc_storage_rel_path(doc_id, normalized_content_type)
    doc_dir = output_dir / storage_path
    sections_dir = doc_dir / "sections"

    content_hash = _content_hash_of(parsed)
    # See the note in _write_output_impl: the guard itself lives in the decorator.
    generation = _generation_token(parsed, tags, metadata, source_record)

    doc_dir.mkdir(parents=True, exist_ok=True)
    _reset_generated_output_dirs(doc_dir, include_extracted=not preserve_extracted)
    sections_dir.mkdir(exist_ok=True)
    output_locale = _parsed_document_locale(parsed)

    table_count, image_count, table_entries, image_entries, layout_entry = (
        _resolve_extracted_outputs(doc_dir, doc_id, parsed, preserve_extracted)
    )

    meta = _build_doc_meta(
        doc_id,
        parsed,
        table_count=table_count,
        image_count=image_count,
        metadata=metadata,
        source_record=source_record,
        content_type=normalized_content_type,
        storage_path=storage_path,
    )
    _write_json(doc_dir / ".meta.json", meta)

    full_parts = [
        f"{'#' * min(sec.level + 1, 4)} {sec.title}\n\n{sec.text}" for sec in parsed.sections
    ]
    full_body = f"# {parsed.filename}\n\n" + "\n\n---\n\n".join(full_parts) + "\n"
    _write_text(doc_dir / "full.md", full_body)

    section_cache_rows: list[dict] = []
    for sec in parsed.sections:
        fn = f"{sec.index:02d}-{sec.sid}-{_safe_filename(sec.title)}.md"
        _write_text(sections_dir / fn, f"# {sec.title}\n\n{sec.text}\n")
        section_cache_rows.append(
            {
                "sid": sec.sid,
                "title": sec.title,
                "text": f"# {sec.title}\n\n{sec.text}\n",
                "file": f"sections/{fn}",
                "page_range": sec.page_range,
            }
        )
    try:
        from mantisfetch_common.search_cache import write_search_cache

        write_search_cache(
            doc_dir,
            full_text=full_body,
            sections=section_cache_rows,
            doc_id=doc_id,
            docs_dir=output_dir,
        )
    except Exception:  # noqa: BLE001
        logger.warning("search text cache write failed for %s", doc_id, exc_info=True)
        try:
            from mantisfetch_common.search_cache import invalidate_search_cache

            invalidate_search_cache(doc_dir)
        except Exception:  # noqa: BLE001
            pass

    # The status the document actually recorded, not a guess: an ingest with
    # generate_summary=false writes `disabled`, and a placeholder that says
    # "pending" would have the file contradict the manifest beside it.
    summary_meta = parsed.metadata.get("summary") if isinstance(parsed.metadata, dict) else None
    recorded_status = summary_meta.get("status") if isinstance(summary_meta, dict) else None
    placeholder = summary_placeholder or _summary_placeholder_text(
        recorded_status or "pending", locale=output_locale
    )
    _write_text(
        doc_dir / "digest.md",
        f"{tmpl_for_locale(output_locale, 'digest_title', doc_id=doc_id, filename=parsed.filename)}\n\n{placeholder}\n",
    )
    _write_text(
        doc_dir / "brief.md",
        f"{tmpl_for_locale(output_locale, 'digest_title', doc_id=doc_id, filename=parsed.filename)}\n\n{placeholder}\n",
    )

    recorded_shared = _shared_for_rewrite(doc_dir, shared)
    ownership = _actor_provenance(doc_dir, actor)
    manifest = {
        "doc_id": doc_id,
        "filename": parsed.filename,
        "file_type": parsed.file_type,
        "source": source,
        "content_type": normalized_content_type or "General",
        "storage_path": storage_path,
        "shared": recorded_shared,
        "tags": list(tags) if tags else [],
        "total_pages": parsed.total_pages,
        "section_count": len(parsed.sections),
        "table_count": table_count,
        "image_count": image_count,
        "ocr_page_count": parsed.ocr_page_count,
        "ocr_failed_page_count": len(parsed.ocr_failed_pages),
        "ocr_failed_pages": list(parsed.ocr_failed_pages),
        "metadata": metadata or {},
        "parse_metadata": parsed.metadata or {},
        "source_file": source_record or {},
        "paths": {
            "digest": "digest.md",
            "brief": "brief.md",
            "full": "full.md",
            "sections_dir": "sections/",
            "sections": "sections.json",
            "tables_dir": "tables/",
            "tables": "tables.json",
            "images_dir": "images/",
            "images": "images.json",
            "ocr_blocks": layout_entry["ocr_blocks_path"],
        },
        "sections": [_build_section_entry(sec, summary_preview="") for sec in parsed.sections],
        "tables": table_entries,
        "images": image_entries,
        "layout": layout_entry,
        "provenance": {
            "source": source,
            "source_url": str(parsed.filename),
            "created_at": meta["created_at"],
            **ownership,
            "content_hash": content_hash,
            "generation": generation,
            "source_kind": (source_record or {}).get("kind", ""),
            "source_filename": (source_record or {}).get("filename", ""),
            "source_ref": (source_record or {}).get("ref", ""),
            "source_sha256": (source_record or {}).get("sha256", ""),
            "source_size_bytes": (source_record or {}).get("size_bytes", 0),
        },
    }
    _attach_table_refs(manifest["sections"], table_entries)
    _write_json(doc_dir / "sections.json", manifest["sections"])
    _write_json(doc_dir / "manifest.json", manifest)
    _update_doc_index(
        output_dir,
        meta,
        placeholder,
        tags=tags,
        source=source,
        source_url=str(parsed.filename),
        content_hash=content_hash,
        metadata=metadata,
        source_record=source_record,
        content_type=normalized_content_type,
        storage_path=storage_path,
        created_by=ownership["created_by"],
        created_via=ownership["created_via"],
        shared=recorded_shared,
    )
    logger.info(f"Text extraction complete (no summary): {doc_dir}")


def _generate_deferred_summary(
    doc_id: str,
    parsed: ParsedDocument,
    output_dir: Path,
    concurrency: int,
    tags: list[str] | None,
    metadata: dict[str, Any] | None,
    source_record: dict[str, Any] | None,
    content_type: str | None = None,
    preserve_extracted: bool = False,
) -> None:
    logger.info("Deferred summary thread started: %s", doc_id)
    attempts = _current_summary_attempts(parsed) + 1
    acquired = False
    try:
        if attempts > DEFERRED_SUMMARY_MAX_ATTEMPTS:
            raise RuntimeError(f"summary attempt limit reached ({DEFERRED_SUMMARY_MAX_ATTEMPTS})")
        if _local_ocr_worker_initializing.is_set() and DEFERRED_SUMMARY_LOCAL_OCR_WAIT_SEC > 0:
            logger.info(
                "Deferred summary waiting for local OCR init: %s (timeout=%ss)",
                doc_id,
                DEFERRED_SUMMARY_LOCAL_OCR_WAIT_SEC,
            )
            _local_ocr_worker_ready.wait(timeout=DEFERRED_SUMMARY_LOCAL_OCR_WAIT_SEC)
        with _deferred_summary_slot() as got_slot:
            if not got_slot:
                # The extraction is on disk and correct; only the summary did not
                # happen. Saying so beats joining an unbounded queue, where the
                # caller reads "pending" from a document nobody is working on —
                # and, after a restart, forever.
                logger.warning(
                    "Deferred summary not queued for %s: %d already waiting",
                    doc_id,
                    DEFERRED_SUMMARY_MAX_QUEUED,
                )
                _set_summary_metadata(
                    parsed,
                    mode="defer",
                    status="not_queued",
                    error=f"summary queue is full ({DEFERRED_SUMMARY_MAX_QUEUED} waiting)",
                    error_code="summary_not_queued",
                    attempts=attempts - 1,
                )
                write_output_extract_only(
                    doc_id,
                    parsed,
                    output_dir,
                    tags=tags,
                    source="upload",
                    metadata=metadata,
                    source_record=source_record,
                    content_type=content_type,
                    preserve_extracted=preserve_extracted,
                    summary_placeholder=_summary_placeholder_text(
                        "pending", locale=_parsed_document_locale(parsed)
                    ),
                    guard_stale_generation=True,
                )
                return
        acquired = True
        _set_summary_metadata(parsed, mode="defer", status="running", attempts=attempts)
        # Holding a summary slot: skip rather than wait if a replacement is in
        # flight. It is only the "running" placeholder; the result written
        # below, after the slot has gone back, still waits.
        with _skip_rather_than_wait():
            write_output_extract_only(
                doc_id,
                parsed,
                output_dir,
                tags=tags,
                source="upload",
                metadata=metadata,
                source_record=source_record,
                content_type=content_type,
                preserve_extracted=preserve_extracted,
                summary_placeholder=_summary_placeholder_text(
                    "running", locale=_parsed_document_locale(parsed)
                ),
                guard_stale_generation=True,
            )
        # Bound the wall-clock wait with a daemon worker instead of future.result
        # on a ThreadPoolExecutor: the executor's threads are non-daemon and its
        # atexit join would let a hung LLM backend block process shutdown. The
        # daemon worker owns releasing the concurrency slot when it truly finishes,
        # so on timeout we return promptly to write the status while the slot stays
        # held until the (non-cancellable) call ends — a hung backend can neither
        # pile deferred jobs past DEFERRED_SUMMARY_MAX_CONCURRENT nor keep the
        # process alive (A3 + the report's "信号量语义要重新审视" note).
        summary_result: dict[str, Any] = {}
        summary_done = threading.Event()

        def _run_summary() -> None:
            try:
                summary_result["value"] = generate_summaries(parsed, concurrency, False)
            except Exception as exc:  # noqa: BLE001 - surfaced on the caller thread
                summary_result["error"] = exc
            finally:
                summary_done.set()
                try:
                    _deferred_summary_sem.release()
                except ValueError:
                    pass

        threading.Thread(
            target=_run_summary, name=f"deferred-summary-{doc_id}", daemon=True
        ).start()
        acquired = False  # the worker thread now owns releasing the concurrency slot
        if not summary_done.wait(timeout=DEFERRED_SUMMARY_TIMEOUT_SEC):
            raise TimeoutError(f"summary timed out after {DEFERRED_SUMMARY_TIMEOUT_SEC}s")
        if "error" in summary_result:
            raise summary_result["error"]
        if "value" not in summary_result:
            raise RuntimeError("deferred summary worker produced no result")
        digest_text, brief_text, _ = summary_result["value"]
        _set_summary_metadata(parsed, mode="defer", status="completed", attempts=attempts)
        write_output(
            doc_id,
            parsed,
            digest_text,
            brief_text,
            output_dir,
            tags=tags,
            source="upload",
            original_path=str(parsed.filename),
            metadata=metadata,
            source_record=source_record,
            content_type=content_type,
            preserve_extracted=preserve_extracted,
            guard_stale_generation=True,
        )
        logger.info("Deferred summary complete: %s", doc_id)
    except Exception as exc:
        error_code, error_message = _classify_summary_error(exc)
        logger.exception("Deferred summary failed for %s [%s]: %s", doc_id, error_code, exc)
        _set_summary_metadata(
            parsed,
            mode="defer",
            status="failed",
            error=error_message,
            error_code=error_code,
            attempts=attempts,
        )
        with _skip_rather_than_wait(acquired):
            write_output_extract_only(
                doc_id,
                parsed,
                output_dir,
                tags=tags,
                source="upload",
                metadata=metadata,
                source_record=source_record,
                content_type=content_type,
                preserve_extracted=preserve_extracted,
                summary_placeholder=_summary_placeholder_text(
                    "failed", error_message, locale=_parsed_document_locale(parsed)
                ),
                guard_stale_generation=True,
            )
    finally:
        if acquired:
            try:
                _deferred_summary_sem.release()
            except ValueError:
                pass


# ═══════════════════════════════════════════
# Utility functions
# ═══════════════════════════════════════════


def _build_layout_manifest_entry(
    *,
    available: bool,
    ocr_blocks_path: str = OCR_BLOCKS_SIDECAR_PATH,
    coordinate_system: str = OCR_BLOCKS_COORDINATE_SYSTEM,
    version: int = OCR_BLOCKS_SIDECAR_VERSION,
) -> dict[str, Any]:
    """Build low-token manifest metadata for layout sidecars."""
    return {
        "available": bool(available),
        "ocr_blocks_path": ocr_blocks_path if available else "",
        "version": int(version),
        "coordinate_system": coordinate_system,
    }


def _write_ocr_blocks_sidecar(doc_dir: Path, sidecar: OCRBlocksSidecar) -> dict[str, Any]:
    """Write the OCR geometry sidecar and return manifest metadata for discovery."""
    _write_json(doc_dir / OCR_BLOCKS_SIDECAR_PATH, sidecar.to_dict())
    return _build_layout_manifest_entry(
        available=True,
        ocr_blocks_path=OCR_BLOCKS_SIDECAR_PATH,
        coordinate_system=sidecar.coordinate_system,
        version=sidecar.version,
    )


def _safe_filename(title: str, max_len: int = 40) -> str:
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", title)
    safe = safe.strip().replace(" ", "-")
    return (safe[:max_len] if len(safe) > max_len else safe) or "untitled"


# ═══════════════════════════════════════════
# HTTP API（FastAPI）
# ═══════════════════════════════════════════

MAX_UPLOAD_BYTES = int(os.environ.get("MANTISFETCH_MAX_UPLOAD_MB", "200")) * 1024 * 1024


def _max_request_bytes() -> int:
    """The largest request body the upload surface will read.

    The per-file limit plus slack for the multipart envelope — boundaries and
    the other form fields — around a file that is itself at the limit. One
    formula for the unified server's body ceiling and doc_app's admission.
    """
    return MAX_UPLOAD_BYTES + 1024 * 1024

SEARCH_LIMIT_MAX = int(os.environ.get("MANTISFETCH_SEARCH_LIMIT_MAX", "200"))
# What /library/search_text accepts for `scope`. Named so the MCP tool can
# advertise the same set instead of a bare string (#277).
SEARCH_TEXT_SCOPES = ("all", "full", "section")
STORE_SOURCE_FILES = os.environ.get("MANTISFETCH_STORE_SOURCE_FILES", "true").lower() not in {
    "0",
    "false",
    "no",
}


def _raw_max_bytes(suffix: str) -> int:
    """Per-type ceiling for the raw channel, in MiB like every other _MB key here.

    Two keys rather than one because the two kinds of raw file have nothing to do
    with each other: markdown goes into a model's context as text (2 MiB is
    already ~500k tokens), while an image is a base64 attachment on one turn.

    The numbers are a contract, not a local preference — AULO refuses oversize
    uploads client-side against the same two: md 2,097,152 and image 8,388,608
    bytes (SharedSpecs 20260708 amendment-1 M3). Read per call so a deployment
    can lower them without a restart, like the other tunables in this file.
    """
    key = (
        "MANTISFETCH_RAW_MAX_MD_MB"
        if suffix in RAW_TEXT_EXTENSIONS
        else "MANTISFETCH_RAW_MAX_IMAGE_MB"
    )
    default = "2" if suffix in RAW_TEXT_EXTENSIONS else "8"
    try:
        mib = int(os.environ.get(key, default))
    except ValueError:
        logger.warning("%s is not an integer; using the default %s MiB", key, default)
        mib = int(default)
    return max(1, mib) * 1024 * 1024


_TABLE_ID_RE = re.compile(r"^(table-)?\d+$")
_IMAGE_ID_RE = re.compile(r"^(IMG-)?\d{1,6}$", re.IGNORECASE)


def _validate_table_id(table_id: str) -> None:
    """Reject table_id values that could cause path traversal."""
    if not _TABLE_ID_RE.match(table_id):
        raise HTTPException(400, f"invalid table_id: {table_id!r}")


def _validate_image_id(image_id: str) -> None:
    """Reject image_id values that could cause path traversal."""
    if not _IMAGE_ID_RE.match(image_id):
        raise HTTPException(400, f"invalid image_id: {image_id!r}")


def _normalize_image_id(image_id: str) -> str:
    _validate_image_id(image_id)
    value = image_id.upper()
    if value.startswith("IMG-"):
        number = int(value.split("-", 1)[1])
    else:
        number = int(value)
    return f"IMG-{number:03d}"


# ---- Pydantic Models ----


class ParseResponse(BaseModel):
    doc_id: str
    content_type: str = "General"
    storage_path: str = ""
    filename: str
    file_type: str
    total_pages: int
    section_count: int
    table_count: int
    image_count: int = 0
    # ocr_page_count counts pages where OCR actually produced usable text;
    # planned pages where every backend failed are listed separately so callers
    # can tell a degraded ingest from a complete one.
    ocr_page_count: int
    ocr_failed_page_count: int = 0
    ocr_failed_pages: list[int] = Field(default_factory=list)
    digest: str
    manifest_path: str
    processing_time_sec: float
    source_ref: str | None = None
    # Which channel produced this document. Only "raw" means "the original file
    # is all there is"; a caller that does not know the field, or reads
    # "parsed", is right to expect sections. Never null — the whole point of a
    # discriminator is that reading it cannot fail (#238).
    kind: str = "parsed"
    # "miss"     — new document, no collision
    # "replaced" — explicit doc_id collided and replace=true allowed overwrite
    # "hit"      — these exact bytes are already in the library under another
    #              doc_id (raw channel only). Advisory: the document asked for
    #              was still created under the doc_id asked for, and
    #              existing_doc_id names the other one. "replaced" wins the
    #              field when both apply; existing_doc_id is set either way, so
    #              the fact does not depend on which state won.
    dedup: str = "miss"
    existing_doc_id: str | None = None


class SectionInfo(BaseModel):
    sid: str
    index: int
    title: str
    page_range: str
    char_count: int
    summary_preview: str = ""


class ManifestResponse(BaseModel):
    doc_id: str
    filename: str
    file_type: str | None = None
    source: str | None = None
    paths: dict[str, str]
    sections: list[dict[str, Any]]
    provenance: dict[str, Any] | None = None


class SearchResult(BaseModel):
    doc_id: str
    filename: str
    file_type: str
    # Set by library_search, where a hit can be a raw document and the caller
    # needs to know before reaching for a digest that does not exist. The other
    # constructors return parsed documents by construction — full-text search
    # reads full.md and sections, which a raw document has neither of.
    kind: str = "parsed"
    content_type: str = "General"
    storage_path: str | None = None
    digest: str
    tags: list[str] = []
    source: str = "upload"
    created_at: str | None = None
    # Who uploaded it, and whether discovery treats it as shared. Absent on
    # rows written before the index carried the fields; a search still
    # returns them (shared defaults to false). By-id reads do not use these.
    created_by: str | None = None
    shared: bool = False
    score: float = 1.0
    metadata: dict[str, Any] = Field(default_factory=dict)
    source_ref: str | None = None
    source_filename: str | None = None
    source_available: bool = False
    summary_mode: str | None = None
    summary_status: str | None = None
    summary_error_code: str | None = None
    # Web captures only: how much prose and table markdown the document holds,
    # so a caller can tell an article from a page that distilled into nothing
    # but navigation without fetching it back. None for uploads, and for
    # captures made before the fields existed.
    body_chars: int | None = None
    table_chars: int | None = None
    sid: str | None = None
    section_title: str | None = None
    page_range: str | None = None
    page_start: int | None = None
    page_end: int | None = None
    snippet: str | None = None
    content: str | None = None


class SearchResponse(BaseModel):
    results: list[SearchResult]
    total: int
    # Set only when a search returned nothing and the reason is likely to be the
    # endpoint rather than the library. Absent on every hit.
    hint: str | None = None
    # Documents a library-wide scan could not read. Defaults to 0, so a caller
    # that ignores it is unaffected — but a search that quietly returns less than
    # it should is worse than one that says how much it skipped.
    skipped: int = 0


class SectionSearchRequest(BaseModel):
    q: str
    limit: int = Field(default=20, ge=1, le=200)
    include_content: bool = False
    case_sensitive: bool = False


class ChunkRequest(BaseModel):
    max_tokens_per_chunk: int = Field(default=4000, ge=200, le=50000)
    overlap_tokens: int = Field(default=200, ge=0, le=5000)
    merge_short_sections: bool = True
    merge_threshold_tokens: int = Field(default=500, ge=0, le=10000)
    include_text: bool = True


class SectionBatchRequest(BaseModel):
    # Length is validated in the handler (HTTPException 422) rather than via Field
    # min_length/max_length: those are Pydantic-v2-only on list fields and raise at
    # import under Pydantic v1, which FastAPI's dependency range still permits.
    sids: list[str]


# ---- FastAPI app ----


# ── library retention (SharedSpecs IRP 20260908 D4) ───────────────────────────
# Days a document lives, by created_at; 0 = off. The library is a working set,
# not a knowledge base: Agents' captures and AULO's direct ingests have no writer
# that sweeps them, so with this off they accumulate for ever. Harness sweeps its
# own chat attachments regardless — the two coexist because both go through the
# same idempotent delete. Deployment rule (decision §4a): set this >= every
# writer's own retention, so their finer policy runs first.
# ``or "0"``: an exported-but-empty variable reads as unset, it does not crash.
LIBRARY_RETENTION_DAYS = int(os.environ.get("MANTISFETCH_LIBRARY_RETENTION_DAYS", "0") or "0")
_RETENTION_SWEEP_INTERVAL_SEC = 3600.0
_MANIFEST_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def _expired_doc_ids(docs_dir: Path, cutoff: datetime) -> list[str]:
    """Ids of documents created before ``cutoff``.

    Anything that cannot be dated is kept: a missing or unparseable created_at
    is a reason not to delete, never a reason to.
    """
    from mantisfetch_common import doc_index_store as dis  # noqa: PLC0415

    expired: list[str] = []
    for entry in dis.list_documents(docs_dir):
        doc_id, raw = entry.get("id"), entry.get("created_at")
        if not doc_id or not raw:
            continue
        try:
            created = datetime.strptime(str(raw), _MANIFEST_TIME_FORMAT).replace(tzinfo=UTC)
        except ValueError:
            continue
        if created < cutoff:
            expired.append(str(doc_id))
    return expired


async def _sweep_expired_documents(docs_dir: Path, days: int) -> int:
    """One retention pass: delete what is older than ``days``, one document at a
    time, through the same locked path as DELETE /library/{id}. Returns how many."""
    cutoff = datetime.now(UTC) - timedelta(days=days)
    deleted = 0
    for doc_id in await asyncio.to_thread(_expired_doc_ids, docs_dir, cutoff):
        try:
            if await _delete_document_locked(
                docs_dir, doc_id, actor=None, trigger="retention", only_if_created_before=cutoff
            ):
                deleted += 1
        except Exception as exc:  # noqa: BLE001 - one document must not stop the sweep
            logger.warning("retention: could not delete %s: %s", doc_id, exc)
    return deleted


async def _retention_loop(days: int) -> None:
    while True:
        try:
            deleted = await _sweep_expired_documents(_get_docs_dir(), days)
            if deleted:
                logger.info("retention: deleted %d document(s) older than %d day(s)", deleted, days)
        except Exception as exc:  # noqa: BLE001 - the loop outlives any one failure
            logger.warning("retention sweep skipped: %s", exc)
        await asyncio.sleep(_RETENTION_SWEEP_INTERVAL_SEC)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Startup tasks (replaces deprecated @app.on_event). Runs under the unified
    server's lifespan_context; the referenced helpers are module globals resolved
    at startup, after the module has fully loaded."""
    await _startup_prewarm_local_ocr()
    # Before anything reads or deletes: a delete the last process died inside
    # has its products renamed aside, and the retention loop below deletes too.
    await _startup_finish_interrupted_deletes()
    # Before anything reads a manifest: a rewrite the last process died inside
    # has the document's products in .rollback/ while its manifest still names
    # them, and the next rewrite of that document would delete the only copy.
    await _startup_finish_interrupted_rewrites()
    await _startup_backfill_manifest_tags()
    await _startup_backfill_ownership()
    await _startup_reset_interrupted_summaries()
    # On the loop, not in a thread: the delete path takes an asyncio lock.
    retention = (
        asyncio.create_task(_retention_loop(LIBRARY_RETENTION_DAYS))
        if LIBRARY_RETENTION_DAYS > 0
        else None
    )
    try:
        yield
    finally:
        if retention is not None:
            retention.cancel()


app = FastAPI(title="Doc Reader API", version=__version__, lifespan=lifespan)


#: Bytes of /parse request bodies admitted and not yet copied out by their
#: handler. See _UploadAdmission.
_receiving_bytes_held = 0

_upload_admission_release: contextvars.ContextVar[Callable[[], None] | None] = (
    contextvars.ContextVar("mantisfetch_upload_admission_release", default=None)
)


def _release_upload_admission() -> None:
    """Hand back this request's admission; a no-op outside an admitted request."""
    release = _upload_admission_release.get()
    if release is not None:
        release()


class _UploadAdmission:
    """Admit a /parse upload by its size before any of its body is read.

    Starlette parses the multipart body — spooling every file past its first
    MiB to the system temp dir — before the handler runs, so ``_upload_sem``
    and the parse queue's byte cap both see an upload only once it has already
    landed. Measured: with the upload gate full, two waiting requests had
    spooled all 8 KiB of their files. How much a burst could put on disk was
    bounded only by how many clients sent at once.

    So the size is reserved here, from Content-Length, against the parse
    queue's budget (``MANTISFETCH_PARSE_QUEUE_MAX_BYTES``) — counting what is
    queued as well as what is arriving — and a request that does not fit is
    refused with 429 without reading a byte of it. A body with no declared
    length reserves the most a request may be. Refusing rather
    than queueing: a queued request here would hold its connection open with
    the client still sending, and one stalled sender at the head of that queue
    would stall every upload behind it.

    The reservation is returned as soon as the handler has its own copy and
    has closed the spool — not at the end of the request, which for a parse is
    minutes later — and in any case when the request ends, however it ends.

    On ``doc_app`` itself rather than in the unified server, because the MCP
    front-end reaches ``/parse`` in-process and never passes through that one.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    @staticmethod
    def _is_upload(scope: dict) -> bool:
        if scope["type"] != "http" or scope.get("method") != "POST":
            return False
        path, root = scope.get("path", ""), scope.get("root_path", "")
        # Inside a Mount, Starlette keeps the full path and sets root_path.
        route = path[len(root) :] if root and path.startswith(root) else path
        return route == "/parse"

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if not self._is_upload(scope):
            await self.app(scope, receive, send)
            return
        global _receiving_bytes_held
        ceiling = _max_request_bytes()
        declared = dict(scope.get("headers") or []).get(b"content-length")
        try:
            length = int(declared) if declared is not None else ceiling
        except ValueError:
            length = ceiling
        # A length that cannot be true reserves as much as a request may be; a
        # negative one would otherwise give bytes back to the ledger.
        reserved = length if 0 <= length <= ceiling else ceiling
        # Against everything uploads hold, not just what is arriving: an upload
        # that the full parse queue would refuse after receiving it is refused
        # before instead. One budget then bounds all of it.
        held = _receiving_bytes_held + _scratch_bytes_held
        budget = _parse_queue_max_bytes()
        if held + reserved > budget:
            body = json.dumps(
                {
                    "detail": (
                        f"uploads being received or queued for parse hold {held} "
                        f"bytes, and this {reserved}-byte request would put them over "
                        f"the {budget}-byte limit"
                    )
                }
            ).encode()
            await send(
                {
                    "type": "http.response.start",
                    "status": 429,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                        (b"retry-after", b"30"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        _receiving_bytes_held += reserved
        released = False

        def release() -> None:
            nonlocal released
            global _receiving_bytes_held
            if not released:
                released = True
                _receiving_bytes_held -= reserved

        token = _upload_admission_release.set(release)
        try:
            await self.app(scope, receive, send)
        finally:
            _upload_admission_release.reset(token)
            release()


app.add_middleware(_UploadAdmission)
PREWARM_LOCAL_OCR = os.environ.get("MANTISFETCH_PREWARM_LOCAL_OCR", "true").strip().lower() not in {
    "0",
    "false",
    "no",
    "off",
}


def _prewarm_local_ocr_for_pdf(
    pdf_path: Path,
    *,
    profile: DocumentProfile | None,
    parse_mode: str | None,
    force_ocr: bool,
    ocr_pages_spec: str | None,
    manual_blank_pages_spec: str | None,
) -> None:
    """Start the local OCR worker if this PDF will need it. Blocking — never
    call it on the event loop: it reads the PDF, and waits on the worker lock
    that a page being OCRed holds for as long as the page takes."""
    try:
        wanted = _should_prewarm_local_ocr_for_pdf(
            pdf_path,
            profile=profile,
            parse_mode=parse_mode,
            force_ocr=force_ocr,
            ocr_pages_spec=ocr_pages_spec,
            manual_blank_pages_spec=manual_blank_pages_spec,
            ocr_threshold=OCR_THRESHOLD,
        )
    except Exception as exc:
        logger.warning("Local OCR prewarm planning skipped before parse: %s", exc)
        return
    if not wanted:
        return
    try:
        with _local_ocr_worker_lock:
            _get_local_ocr_worker()
        logger.info("Local OCR worker prewarmed before PDF parse")
    except Exception as exc:
        logger.warning("Local OCR worker prewarm skipped before parse: %s", exc)


async def _startup_prewarm_local_ocr() -> None:
    if not PREWARM_LOCAL_OCR or not LOCAL_OCR_ENABLED:
        return
    try:
        with _local_ocr_worker_lock:
            _get_local_ocr_worker()
        logger.info("Local OCR worker prewarmed")
    except Exception as exc:
        logger.warning("Local OCR worker prewarm skipped: %s", exc)


def _reset_interrupted_summaries(docs_dir: Path) -> int:
    """Settle every summary a previous process left in flight, and say how many.

    A deferred summary lives in a daemon thread, so a restart takes every
    in-flight one with it while its status stays on disk. Nothing swept it: the
    document said a summary was in progress for as long as it existed, and the
    status face an agent polls (IRP 20260801) had no way to tell that apart from
    one that really was running.

    An upload's `running` becomes `pending`: it is the state the retry endpoint
    already treats as retryable, and it is the truth — the summary was asked
    for and has not happened. An upload's `pending` is left alone for the same
    reason. A web capture's `running` *and* `pending` both become `failed`: its
    only retry is the next cache hit, which schedules a summary for any status
    outside pending/running/completed, and treats `pending` as one already
    queued — so a queued job lost to the restart would otherwise stay `pending`
    for good.

    Nothing is re-enqueued here. With several NodalOS instances behind one
    MantisFetch, a restart that re-queued everything it found would refill the
    queue this release just bounded, at the worst possible moment.
    """
    reset = 0
    for entry in _load_doc_index(docs_dir):
        status = entry.get("summary_status")
        if status != "running" and not (
            status == "pending" and entry.get("file_type") == "web_capture"
        ):
            continue
        doc_id = entry.get("id")
        if not isinstance(doc_id, str):
            continue
        try:
            doc_dir = _resolve_doc_dir(docs_dir, doc_id, entry=entry)
            with _document_writer_lock(docs_dir, doc_id):
                manifest_path = doc_dir / "manifest.json"
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                summary = manifest.setdefault("parse_metadata", {}).setdefault("summary", {})
                # Uploads and captures have different retry routes, so the
                # honest terminal state differs. `POST /library/{id}/summary`
                # treats `pending` as retryable but refuses web captures
                # outright; a capture is re-scheduled instead by the next cache
                # hit, and that only happens for a status outside
                # {pending, running, completed}. Leaving a capture at `pending`
                # would therefore strand it in a state neither route picks up.
                is_capture = (manifest.get("file_type") or entry.get("file_type")) == "web_capture"
                in_flight = {"running", "pending"} if is_capture else {"running"}
                if summary.get("status") not in in_flight:
                    continue
                summary["status"] = "failed" if is_capture else "pending"
                summary["error"] = "interrupted by a restart"
                summary["error_code"] = "summary_interrupted"
                _write_json(manifest_path, manifest)
                entry["summary_status"] = summary["status"]
                from mantisfetch_common import doc_index_store as dis  # noqa: PLC0415

                dis.upsert_document(docs_dir, entry)
            reset += 1
        except Exception as exc:  # noqa: BLE001 - one bad document must not stop the sweep
            logger.warning("Could not reset the interrupted summary for %s: %s", doc_id, exc)
    if reset:
        from mantisfetch_common import doc_index_store as dis  # noqa: PLC0415

        with contextlib.suppress(Exception):
            dis.export_json(docs_dir)
    return reset


def _finish_interrupted_rewrites(docs_dir: Path) -> tuple[int, int, int]:
    """Settle every rewrite a previous process died inside.

    Returns (rolled_back, committed, incomplete).

    Found by walking the library for the scaffolding itself rather than from
    the index: a rewrite that was interrupted before its commit has an index
    entry describing the version it was replacing, and one interrupted after it
    has one describing the version it wrote, so neither says anything about the
    leftovers. The directory holding them is the document's own, and its name
    is the doc_id — the same thing `_resolve_doc_dir` would hand back.
    """
    rolled_back = committed = incomplete = 0
    seen: set[Path] = set()
    for parent, dirnames, filenames in os.walk(docs_dir):
        here = Path(parent)
        leftovers = {_ROLLBACK_DIR, _SOURCE_ROLLBACK_DIR} & set(dirnames)
        if not leftovers and _REWRITE_COMMITTED not in filenames:
            continue
        # Never descend into the scaffolding looking for more of it.
        for name in leftovers:
            dirnames.remove(name)
        if here in seen or not _DOC_ID_RE.match(here.name):
            continue
        seen.add(here)
        try:
            with _document_writer_lock(docs_dir, here.name):
                outcome = _settle_interrupted_rewrite(here, docs_dir=docs_dir, doc_id=here.name)
        except (OSError, RuntimeError) as exc:  # RuntimeError: a symlink loop
            logger.warning("Could not settle the interrupted rewrite in %s: %s", here, exc)
            continue
        if outcome == "rolled_back":
            rolled_back += 1
        elif outcome == "committed":
            committed += 1
        elif outcome == "incomplete":
            incomplete += 1
    if rolled_back:
        from mantisfetch_common import doc_index_store as dis  # noqa: PLC0415

        # The index row itself was never written by an uncommitted rewrite, but
        # the JSON export is rebuilt from the database and may have been.
        with contextlib.suppress(Exception):
            dis.export_json(docs_dir)
    return rolled_back, committed, incomplete


async def _startup_finish_interrupted_rewrites() -> None:
    try:
        rolled_back, committed, incomplete = await asyncio.to_thread(
            _finish_interrupted_rewrites, _get_docs_dir()
        )
    except Exception as exc:  # noqa: BLE001 - never block startup on this
        logger.warning("Interrupted-rewrite sweep skipped: %s", exc)
        return
    if rolled_back or committed:
        logger.info(
            "Settled rewrites a previous process left unfinished: "
            "%d rolled back, %d finished committing",
            rolled_back,
            committed,
        )
    if incomplete:
        # Loud, and left alone: these documents keep their scaffolding, refuse
        # further writes, and need the disk or the database looked at.
        logger.error(
            "%d document(s) hold a rewrite that could not be settled; "
            "they will refuse further writes until it is resolved",
            incomplete,
        )


async def _startup_finish_interrupted_deletes() -> None:
    try:
        restored, cleared = await asyncio.to_thread(_finish_interrupted_deletes, _get_docs_dir())
    except Exception as exc:  # noqa: BLE001 - never block startup on this
        logger.warning("Interrupted-delete sweep skipped: %s", exc)
        return
    if restored or cleared:
        logger.info(
            "Settled deletes a previous process left unfinished: %d restored, %d cleared",
            restored,
            cleared,
        )


async def _startup_reset_interrupted_summaries() -> None:
    try:
        reset = await asyncio.to_thread(_reset_interrupted_summaries, _get_docs_dir())
    except Exception as exc:  # noqa: BLE001 - never block startup on this
        logger.warning("Interrupted-summary sweep skipped: %s", exc)
        return
    if reset:
        logger.info("Reset %d summary/summaries a previous process left in flight", reset)


async def _startup_backfill_manifest_tags() -> None:
    try:
        stats = _backfill_manifest_tags(_get_docs_dir())
    except Exception as exc:
        logger.warning("Manifest tags backfill skipped: %s", exc)
        return
    if stats["patched"] or stats["errors"]:
        logger.info("Manifest tags backfill: %s", stats)


def _backfill_ownership(docs_dir: Path) -> dict[str, int]:
    """Copy created_by / created_via / shared onto index rows that lack them.

    Manifests written before D3 have no top-level ``shared``; those get
    false, which is what an old document means. An index row that already
    has ``created_by`` (including a recorded null) is left alone. One bad
    document is counted and skipped.
    """
    stats = {"manifests": 0, "index": 0, "errors": 0}
    if not docs_dir.exists():
        return stats
    updates: dict[str, dict[str, Any]] = {}
    for entry in _load_doc_index(docs_dir):
        doc_id = entry.get("id")
        if not isinstance(doc_id, str):
            continue
        fields: dict[str, Any] = {}
        try:
            doc_dir = _resolve_doc_dir(docs_dir, doc_id, entry=entry)
            manifest_path = doc_dir / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(manifest, dict):
                raise ValueError("manifest is not an object")
            # Only this document's manifest. A stored original can itself be a
            # JSON file named manifest.json; rewriting that would change the
            # bytes the library claims to hold.
            if "shared" not in manifest:
                manifest["shared"] = False
                _write_json(manifest_path, manifest)
                stats["manifests"] += 1
        except (HTTPException, OSError, ValueError):
            # One unreadable or unwritable document must not drop the rest.
            stats["errors"] += 1
            continue
        provenance = (
            manifest.get("provenance") if isinstance(manifest.get("provenance"), dict) else {}
        )
        if "created_by" not in entry:
            fields["created_by"] = provenance.get("created_by")
        if "created_via" not in entry:
            fields["created_via"] = provenance.get("created_via")
        recorded_shared = manifest.get("shared") is True
        # A share that was written to the manifest and then killed before the
        # index commit still says so here. Copy it across, including when the
        # index row already has a stale false.
        if "shared" not in entry or entry.get("shared") is not recorded_shared:
            fields["shared"] = recorded_shared
        if fields:
            updates[doc_id] = fields
    if updates:
        try:
            stats["index"] = _patch_doc_index_many(docs_dir, updates)
        except (OSError, ValueError):
            stats["errors"] += 1
    return stats


async def _startup_backfill_ownership() -> None:
    try:
        stats = await asyncio.to_thread(_backfill_ownership, _get_docs_dir())
    except Exception as exc:
        logger.warning("Ownership backfill skipped: %s", exc)
        return
    if stats["manifests"] or stats["index"] or stats["errors"]:
        logger.info("Ownership backfill: %s", stats)


def _parse_metadata_form(metadata: str | None) -> dict[str, Any]:
    if not metadata:
        return {}
    try:
        value = json.loads(metadata)
    except json.JSONDecodeError as exc:
        raise HTTPException(422, f"metadata must be a JSON object: {exc.msg}") from exc
    if not isinstance(value, dict):
        raise HTTPException(422, "metadata must be a JSON object")
    return value


#: A bool form field that defaults to True. From FastAPI 0.147 an omitted bool
#: form field is read as an unchecked HTML checkbox and arrives as False,
#: whatever its default — bool | None included. Declared as a string it stays
#: absent, and _form_flag reads it as FastAPI read a bool before. The schema
#: still says boolean with default true, so clients see no change.
_FormFlagTrue = Annotated[
    str | None, Form(json_schema_extra={"default": True}), WithJsonSchema({"type": "boolean"})
]

_BOOL = TypeAdapter(bool)


def _form_flag(name: str, raw: str | None, default: bool) -> bool:
    if raw is None:
        return default
    try:
        return _BOOL.validate_python(raw)
    except ValidationError as exc:
        raise RequestValidationError(
            [{**err, "loc": ("body", name)} for err in exc.errors(include_url=False)]
        ) from None


def _metadata_value_matches(actual: Any, expected: str) -> bool:
    expected_lower = expected.lower()
    if isinstance(actual, list):
        return any(_metadata_value_matches(item, expected) for item in actual)
    if actual is None:
        return expected_lower in {"", "null", "none"}
    return str(actual).lower() == expected_lower


def _metadata_filters_from_request(request: Request) -> dict[str, str]:
    filters: dict[str, str] = {}
    for key, value in request.query_params.multi_items():
        if key.startswith("metadata."):
            meta_key = key.split(".", 1)[1].strip()
            if meta_key:
                filters[meta_key] = value
    return filters


def _matches_metadata_filters(metadata: dict[str, Any], filters: dict[str, str]) -> bool:
    for key, expected in filters.items():
        if not _metadata_value_matches(metadata.get(key), expected):
            return False
    return True


def _page_bounds(page_range: str | None) -> tuple[int | None, int | None]:
    if not page_range:
        return None, None
    cleaned = page_range.strip()
    m = re.fullmatch(r"(?:p\.)?(\d+)(?:-(\d+))?", cleaned)
    if not m:
        return None, None
    start = int(m.group(1))
    end = int(m.group(2) or m.group(1))
    return start, end


def _build_section_entry(sec: Section, summary_preview: str = "") -> dict[str, Any]:
    page_start, page_end = _page_bounds(sec.page_range)
    text_hash = hashlib.sha256(sec.text.encode("utf-8", errors="ignore")).hexdigest()
    return {
        "sid": sec.sid,
        "index": sec.index,
        "order": sec.index,
        "title": sec.title,
        "page_range": sec.page_range,
        "page_start": page_start,
        "page_end": page_end,
        "char_count": len(sec.text),
        "token_estimate": _estimate_tokens(sec.text),
        "text_hash": f"sha256:{text_hash}",
        "table_refs": [],
        "image_refs": list(sec.image_refs),
        "ocr_quality": None,
        "type": "text",
        "summary_preview": summary_preview,
        "file": f"sections/{sec.index:02d}-{sec.sid}-{_safe_filename(sec.title)}.md",
    }


def _attach_table_refs(
    section_entries: list[dict[str, Any]], table_entries: list[dict[str, Any]]
) -> None:
    """Populate each section's table_refs with table_ids whose page range overlaps the section.

    Skipped when every section and every table collapse to a single identical page
    span (typical for DOCX/XLSX/CSV/HTML where the parser sets page_num=1 everywhere):
    in that case the page-overlap heuristic would attach every table to every
    section, which is worse than leaving table_refs empty.
    """
    if not table_entries:
        return

    def _coalesce_page(entry: dict[str, Any], primary: str, secondary: str) -> int | None:
        value = entry.get(primary)
        if value is None:
            value = entry.get(secondary)
        return value if isinstance(value, int) else None

    # The page-overlap heuristic degenerates when many sections share one page
    # span (typical for DOCX/XLSX/CSV/HTML where the parser sets page_num=1
    # everywhere): every section would receive every table_id. A single-section
    # doc with multiple tables, on the other hand, is correctly served by
    # attaching all tables to the one section, so we only skip when there is
    # both span-collapse AND more than one section.
    section_spans = {
        (sec.get("page_start"), sec.get("page_end"))
        for sec in section_entries
        if sec.get("page_start") is not None and sec.get("page_end") is not None
    }
    if len(section_spans) == 1 and len(section_entries) > 1:
        return

    for sec in section_entries:
        s_start = sec.get("page_start")
        s_end = sec.get("page_end")
        if s_start is None or s_end is None:
            continue
        refs: list[str] = []
        for entry in table_entries:
            t_start = _coalesce_page(entry, "page_start", "page")
            t_end = _coalesce_page(entry, "page_end", "page")
            if t_start is None or t_end is None:
                continue
            if t_start <= s_end and t_end >= s_start:
                refs.append(entry["table_id"])
        sec["table_refs"] = refs


def _build_table_entries(parsed: ParsedDocument) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for i, (page_num, table_md, is_ocr) in enumerate(
        ((p.page_num, table, p.is_ocr) for p in parsed.pages for table in p.tables),
        1,
    ):
        text_hash = hashlib.sha256(table_md.encode("utf-8", errors="ignore")).hexdigest()
        dimensions = _markdown_table_dimensions(table_md)
        entries.append(
            {
                "table_id": f"table-{i:02d}",
                "index": i,
                "page": page_num,
                "page_start": page_num,
                "page_end": page_num,
                "row_count": dimensions["row_count"],
                "column_count": dimensions["column_count"],
                "header_rows": dimensions["header_rows"],
                "has_header": dimensions["has_header"],
                "source": "ocr" if is_ocr else (parsed.file_type or "extracted"),
                "continued_from": None,
                "continued_to": None,
                "char_count": len(table_md),
                "token_estimate": _estimate_tokens(table_md),
                "text_hash": f"sha256:{text_hash}",
                "type": "markdown",
                "file": f"tables/table-{i:02d}.md",
            }
        )
    return entries


def _build_structured_table_entries(
    parsed: ParsedDocument,
    start_index: int,
) -> list[tuple[dict[str, Any], dict[str, Any], str]]:
    if parsed.ocr_blocks is None:
        return []
    entries: list[tuple[dict[str, Any], dict[str, Any], str]] = []
    candidates = _detect_table_candidates_from_ocr_blocks(parsed.ocr_blocks)
    for offset, candidate in enumerate(candidates, start_index):
        table_id = f"table-{offset:02d}"
        table_json = _reconstruct_table_from_candidate(parsed.ocr_blocks, candidate, table_id)
        table_md = _markdown_from_structured_table(table_json)
        text_hash = hashlib.sha256(table_md.encode("utf-8", errors="ignore")).hexdigest()
        entry = {
            "table_id": table_id,
            "index": offset,
            "page": table_json["page"],
            "page_start": table_json["page"],
            "page_end": table_json["page"],
            "row_count": table_json["row_count"],
            "column_count": table_json["column_count"],
            "header_rows": 1 if table_json["row_count"] else 0,
            "has_header": bool(table_json["row_count"]),
            "source": "layout",
            "continued_from": None,
            "continued_to": None,
            "char_count": len(table_md),
            "token_estimate": _estimate_tokens(table_md),
            "text_hash": f"sha256:{text_hash}",
            "type": "markdown",
            "file": f"tables/{table_id}.md",
            "json_file": f"tables/{table_id}.json",
            "bbox": table_json["bbox"],
            "ocr_block_refs": candidate.get("ocr_block_refs") or [],
        }
        entries.append((entry, table_json, table_md))
    _apply_table_continuation_links(entries)
    return entries


def _write_tables(doc_dir: Path, parsed: ParsedDocument) -> list[dict[str, Any]]:
    if not parsed.extract_tables:
        return []
    table_entries = _build_table_entries(parsed)
    structured_entries = _build_structured_table_entries(parsed, start_index=len(table_entries) + 1)
    if not table_entries and not structured_entries:
        return []
    tables_dir = doc_dir / "tables"
    tables_dir.mkdir(exist_ok=True)
    for entry in table_entries:
        page_num = entry["page"]
        table_index = entry["index"]
        table_md = next(
            t
            for idx, (_page, t) in enumerate(
                ((p.page_num, table) for p in parsed.pages for table in p.tables),
                1,
            )
            if idx == table_index
        )
        _write_text(
            tables_dir / f"{entry['table_id']}.md",
            f"# Table {table_index} (page {page_num})\n\n{table_md}\n",
        )
    for entry, table_json, table_md in structured_entries:
        _write_text(
            tables_dir / f"{entry['table_id']}.md",
            f"# Table {entry['index']} (page {entry['page']})\n\n{table_md}\n",
        )
        _write_json(tables_dir / f"{entry['table_id']}.json", table_json)
        table_entries.append(entry)
    return table_entries


def _embedded_image_entry(image: EmbeddedImage) -> dict[str, Any]:
    original_name = f"{image.image_id}.original{image.original_ext or '.bin'}"
    rendered_name = f"{image.image_id}{image.rendered_ext or '.png'}"
    ocr_name = f"{image.image_id}.ocr.txt"
    entry = {
        "image_id": image.image_id,
        "source": {
            "container": "word/document.xml",
            "media_path": image.media_path,
            "relationship_id": image.relationship_id,
            "paragraph_index": image.paragraph_index,
            "order": image.order,
        },
        "anchor": {
            "anchor_sid": image.anchor_sid,
            "near_heading": image.near_heading,
            "near_text": image.paragraph_text,
            "context_text": image.context_text,
            "section_title": image.section_title,
        },
        "media": {
            "original_type": image.original_type,
            "original_path": f"images/{original_name}",
            "rendered_type": image.rendered_type,
            "rendered_path": f"images/{rendered_name}" if image.rendered_bytes else "",
            "render_status": image.render_status,
            "render_error": image.render_error,
        },
        "inventory": {
            "width": image.width,
            "height": image.height,
            "aspect_ratio": image.aspect_ratio,
            "original_size_bytes": image.original_size_bytes,
            "rendered_size_bytes": image.rendered_size_bytes,
            "original_sha256": image.original_sha256,
            "rendered_sha256": image.rendered_sha256,
            "average_hash": image.average_hash,
            "context_keywords": list(image.context_keywords),
            "hints": list(image.inventory_hints),
        },
        "ocr": {
            "enabled": image.ocr_enabled,
            "backend": image.ocr_backend,
            "status": image.ocr_status,
            "text_path": f"images/{ocr_name}" if image.ocr_text else "",
            "text": image.ocr_text,
            "error": image.ocr_error,
        },
    }
    return entry


def _write_images(doc_dir: Path, parsed: ParsedDocument) -> list[dict[str, Any]]:
    if not parsed.images:
        return []
    images_dir = doc_dir / "images"
    images_dir.mkdir(exist_ok=True)
    entries: list[dict[str, Any]] = []
    for image in parsed.images:
        original_name = f"{image.image_id}.original{image.original_ext or '.bin'}"
        if image.original_bytes:
            (images_dir / original_name).write_bytes(image.original_bytes)
        if image.rendered_bytes:
            rendered_name = f"{image.image_id}{image.rendered_ext or '.png'}"
            (images_dir / rendered_name).write_bytes(image.rendered_bytes)
        if image.ocr_text:
            _write_text(images_dir / f"{image.image_id}.ocr.txt", image.ocr_text + "\n")
        entries.append(_embedded_image_entry(image))
    return entries


def _safe_source_filename(filename: str) -> str:
    base = Path(filename).name or "source.bin"
    suffix = Path(base).suffix
    stem = base[: -len(suffix)] if suffix else base
    # Strip leading dots so the result can never be ".", ".." or a hidden file
    # — joining it onto a directory must stay inside that directory.
    safe_stem = _safe_filename(stem, max_len=80).lstrip(".")
    if not safe_stem:
        safe_stem = "source"
    return f"{safe_stem}{suffix}" if suffix else safe_stem


#: Marker a failed parse leaves in the directory it had already reserved.
PARSE_FAILURE_MARKER = ".parse-failed.json"


def _contains_bytes(path: Path, needle: bytes) -> bool:
    """Whether the file holds this byte sequence anywhere.

    Read in chunks rather than whole: the upload cap is 200 MB by default, and
    this runs before the parse that will read the file properly. Consecutive
    chunks overlap by one byte less than the needle so a match straddling a
    boundary is still found.
    """
    chunk_size = 1024 * 1024
    overlap = len(needle) - 1
    carry = b""
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                return False
            if needle in carry + chunk:
                return True
            carry = chunk[-overlap:] if overlap else b""


def _is_unreadable_document(exc: BaseException) -> bool:
    """True when the parser failed because the file is not what it claims.

    The distinction the status code has to carry: a document the server could
    not read is the caller's problem to fix (422), a server that could not read
    a document is ours (500).

    Only PyMuPDF's FileDataError qualifies today — a PDF whose header is not a
    PDF. The OOXML formats are refused before any parser sees them, by the zip
    check in the handler, so there is no second class to list here; adding one
    speculatively would be guessing at which library means what.

    The error is commonly re-raised wrapped, so the whole chain is walked.
    Nothing is matched on message text: a parser that changes its wording must
    not silently move a document from 422 back to 500.
    """
    import fitz  # noqa: PLC0415

    unreadable = (fitz.FileDataError,)
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        if isinstance(cur, unreadable):
            return True
        seen.add(id(cur))
        cur = cur.__cause__ or cur.__context__
    return False


def _record_parse_failure(
    doc_dir: Path, doc_id: str, phase: str, error: str, *, docs_dir: Path, replacing: bool
) -> None:
    """Leave an explicit record that this doc_id's parse failed.

    A failure already left the reserved directory behind, empty — which is
    indistinguishable from a directory that is mid-parse, and only
    distinguishable from "never submitted" by looking for the directory at all.
    SharedSpecs IRP 20260801 §3.6 rules that the fix is to *record* rather than
    delete: a caller that timed out and later probes must be able to tell "it
    failed" from "still running" and from "never happened", and deleting the
    directory would collapse the first into the last.

    ``replacing`` is the fact as it stood *before* this request wrote anything,
    taken from the existence check the caller already did under the per-doc lock.
    Asking "is there a manifest now?" would be a different question with the same
    shape and the wrong answer: the write path emits manifest.json before it
    updates the index, so a failure in between leaves a manifest for a document
    that was never there before — read post-hoc, a brand new document looks like
    a pre-existing one and gets no record, while on disk it looks like a success
    that nothing can find.

    A failed replacement is not flagged: it is not that document's fault, and
    marking it would report a document that is still readable as broken. What it
    does need is its source back — the upload is persisted before anything that
    can fail here, so the replacement's bytes are already on disk by now while
    everything else has been rolled back around them (#212).

    For a document that did not exist before, everything this attempt produced is
    cleared and the marker is all that remains, so the directory says exactly one
    thing (SharedSpecs decision §3.6: clear the half-products, keep the record).
    Nothing is lost — there was nothing here before — and the leftovers are not
    evidence of anything: a source copy, tier files and metadata belonging to a
    document that never entered the library, which a later attempt on the same
    doc_id would then be mixing its own output into.

    The page OCR cache is content-addressed (``ocr_p0001.<sha1>.txt``), so a
    later attempt on different bytes would miss rather than read stale text —
    dropping it costs a re-OCR on retry and risks nothing.

    Not everything an attempt produces lives in its directory: the writer pushes
    full text into the library-wide FTS table before it writes the manifest or
    the index, so a failure in between leaves a document that is searchable but
    has no entry anyone could delete it through. Clearing the directory alone
    would leave that behind, so the row goes too.
    """
    try:
        if replacing:
            _restore_stashed_source(doc_dir)
            return
        doc_dir.mkdir(parents=True, exist_ok=True)
        for child in doc_dir.iterdir():
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
        try:
            # Removes both the index row and the FTS body. A new document that
            # failed has no index row — the delete is a no-op there, and the
            # search text is what actually needs removing.
            from mantisfetch_common.doc_index_store import delete_document  # noqa: PLC0415

            delete_document(docs_dir, doc_id)
        except Exception as exc:
            logger.warning("Could not clear index/FTS rows for failed %s: %s", doc_id, exc)
        _write_json(
            doc_dir / PARSE_FAILURE_MARKER,
            {
                "doc_id": doc_id,
                "failed_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                "phase": phase,
                "error": error[:2000],
            },
        )
    except Exception as exc:  # pragma: no cover - never mask the original failure
        logger.warning("Could not record parse failure for %s: %s", doc_id, exc)


def _clear_parse_failure(doc_dir: Path) -> None:
    """Drop a stale failure marker once a parse of the same doc_id succeeds."""
    try:
        (doc_dir / PARSE_FAILURE_MARKER).unlink(missing_ok=True)
    except OSError as exc:  # pragma: no cover - defensive
        logger.warning("Could not clear parse failure marker in %s: %s", doc_dir, exc)

#: Seconds a page of local OCR costs. Measured 1.8s at 144dpi with
#: PP-OCRv5_mobile under paddlepaddle 3.2.x with oneDNN on; a drifted paddle
#: runs ~7.5x slower (Paddle#77340), which makes the estimate optimistic, so a
#: deployment that cannot hold the pin should raise this.
_SEC_PER_OCR_PAGE = float(os.environ.get("MANTISFETCH_PARSE_SEC_PER_OCR_PAGE", "1.8"))

#: Seconds an LLM-OCR'd page costs. Unlike the local figure above this one is
#: NOT measured — it is a deliberately pessimistic placeholder, because the
#: direction that hurts is under-estimating: a call that was told it fits and
#: then does not is exactly the timeout this whole mechanism exists to prevent.
#: Tune it per deployment once its provider's latency is known.
_SEC_PER_LLM_OCR_PAGE = float(os.environ.get("MANTISFETCH_PARSE_SEC_PER_LLM_OCR_PAGE", "6.0"))


def _resolve_plan_inputs(
    *,
    parse_mode: str | None,
    document_profile: str | None,
    field_ocr_config: str | None,
    metadata: dict[str, Any],
) -> tuple[str | None, str | None, str | None]:
    """The three request values that decide the OCR plan, resolved in one place.

    Each of them can arrive as a form field, inside the metadata blob, or from
    the environment, and the cost preflight has to see the same values the parse
    will. Keeping the precedence here rather than writing it out twice is the
    point: three review rounds on this mechanism each found one more input the
    preflight had not accounted for, because it was resolving them by hand.
    """
    resolved_mode = (
        str(parse_mode or metadata.get("parse_mode") or "").strip()
        or os.environ.get("MANTISFETCH_PDF_PARSE_MODE", "").strip()
        or None
    )
    resolved_profile = (
        str(document_profile or metadata.get("document_profile") or "").strip()
        or str(metadata.get("field_ocr_profile") or "").strip()
        or os.environ.get("MANTISFETCH_FIELD_OCR_PROFILE", "").strip()
        or None
    )
    resolved_config = (
        str(field_ocr_config or metadata.get("field_ocr_config") or "").strip()
        or os.environ.get("MANTISFETCH_FIELD_OCR_CONFIG", "").strip()
        or None
    )
    return resolved_mode, resolved_profile, resolved_config


def _effective_parse_plan(
    parse_mode: str | None,
    metadata_raw: str | None,
    document_profile: str | None = None,
    field_ocr_config: str | None = None,
) -> tuple[str | None, Any | None]:
    """The mode and profile this request will really run under, before the lock.

    Asking the request alone is not enough: with no explicit mode, the *profile*
    supplies one (``upgrade_policy.default_mode``), and a profile defaulting to
    "full" sends every page to LLM OCR. So this loads the profile and defers to
    the same resolver the parse uses.

    Returns ``(None, None)`` when the plan cannot be worked out — an unreadable
    profile or an invalid mode. The caller must then skip the estimate entirely
    rather than pass the None along: a mode of None reads as "not full" and would
    still produce a confident local-OCR estimate for a request whose real plan is
    unknown. Both failures surface later with a better message than a cost
    estimate could give.
    """
    try:
        meta = json.loads(metadata_raw) if metadata_raw else {}
        if not isinstance(meta, dict):
            meta = {}
    except (json.JSONDecodeError, TypeError):
        meta = {}  # a malformed blob is rejected later, with a better message

    requested, profile_name, config_path = _resolve_plan_inputs(
        parse_mode=parse_mode,
        document_profile=document_profile,
        field_ocr_config=field_ocr_config,
        metadata=meta,
    )
    try:
        profile = _load_document_profile(profile_name, config_path)
        return _resolve_pdf_parse_mode(profile, requested), profile
    except Exception as exc:
        logger.info("Parse plan not resolvable for the cost estimate: %s", exc)
        return None, None


def _estimate_parse_seconds(
    path: Path,
    suffix: str,
    *,
    force_ocr: bool = False,
    ocr_pages_spec: str | None = None,
    parse_mode: str | None = None,
    concurrency: int = 3,
    profile: Any | None = None,
) -> dict[str, Any] | None:
    """Estimate what a synchronous parse of this file will cost, without parsing.

    OCR is what makes a parse take minutes, so the estimate counts the pages that
    will be OCR'd and by which engine. The count has to follow the same decisions
    the parse will make, or the estimate is about a different piece of work —
    ``_plan_pdf_ocr`` sends a page to the *LLM* rather than to local OCR whenever
    an explicit page range names it, ``force_ocr`` is set, or the mode is
    ``full``; only the ordinary scan-detection path (``_should_ocr`` at
    ``OCR_THRESHOLD``) stays local. Those two engines do not cost the same, so
    counting pages without knowing the engine would be counting the wrong thing.

    LLM pages run ``concurrency`` at a time, so their wall clock is the number of
    batches rather than the number of pages.

    Deliberately conservative where it cannot be exact: the blank-page exclusions
    the real planner applies are not reproduced here, so a forced or full parse is
    estimated as the whole document. Over-estimating refuses a call that might
    have fit; under-estimating lets through the timeout this exists to prevent.

    Returns None when no estimate is possible — non-PDF input, or a file that
    cannot be opened. Callers must treat that as "unknown", never as "cheap".

    Covers OCR only. It is the caller's budget that keeps the rest honest: a
    declared budget also pushes summarization off this call (see the handler), so
    what is left to measure is extraction plus OCR. A table-heavy native document
    is still not free, so an estimate of 0 means "no OCR cost", not "instant".
    """
    if suffix != ".pdf":
        return None
    mode = (parse_mode or "").strip().lower()
    try:
        import fitz  # noqa: PLC0415

        with fitz.open(str(path)) as doc:
            total_pages = len(doc)
            local_pages = 0
            if ocr_pages_spec:
                llm_pages = len(_parse_page_range(ocr_pages_spec, total_pages))
            elif force_ocr or mode == "full":
                llm_pages = total_pages
            else:
                llm_pages = 0
                local_pages = sum(
                    1 for page in doc if _should_ocr(page, page.get_text(), OCR_THRESHOLD)
                )
    except Exception as exc:
        logger.info("Parse cost estimate skipped for %s: %s", path.name, exc)
        return None
    # A profile can add region OCR on top of the page work: when its mode enables
    # region_llm and the document needs OCR at all, _apply_field_focused_ocr runs
    # serially, one LLM call per (group, page) it matches.
    #
    # An alias gate only ever *reduces* how many pages a group matches, so the
    # page scope — or the whole document, when there is none — is a true upper
    # bound. Counting the bound rather than what can be proven is the point: this
    # number decides whether the call is affordable, so work that might happen has
    # to be inside it. Reporting the shortfall in the response instead would put
    # the caveat somewhere the comparison never looks.
    region_calls = 0
    if profile is not None and (local_pages or llm_pages):
        try:
            if mode in getattr(profile.upgrade_policy, "region_llm_modes", ()) or ():
                for group in getattr(profile, "groups", ()) or ():
                    if not getattr(group, "crop", None):
                        continue
                    scope = getattr(group, "page_scope", None)
                    region_calls += min(len(scope), total_pages) if scope else total_pages
        except Exception as exc:  # pragma: no cover - defensive
            logger.info("Region OCR estimate skipped: %s", exc)

    batches = -(-llm_pages // max(1, concurrency))  # ceil
    seconds = (
        local_pages * _SEC_PER_OCR_PAGE
        + batches * _SEC_PER_LLM_OCR_PAGE
        + region_calls * _SEC_PER_LLM_OCR_PAGE
    )
    return {
        "pages": total_pages,
        "ocr_pages": local_pages + llm_pages,
        "local_ocr_pages": local_pages,
        "llm_ocr_pages": llm_pages,
        "region_ocr_calls": region_calls,
        "estimated_seconds": round(seconds, 1),
    }


def _persist_source_file(doc_dir: Path, filename: str, source_path: Path) -> dict[str, Any]:
    source_dir = doc_dir / "source"
    source_dir.mkdir(parents=True, exist_ok=True)
    safe_name = _safe_source_filename(filename)
    target = source_dir / safe_name
    # Stream copy + sha256 into a sibling .tmp file, then atomically rename.
    # Direct write to `target` would truncate an existing source file on disk
    # error during replace=true (manifest stays, source is corrupted).
    tmp = source_dir / (safe_name + ".tmp")
    hasher = hashlib.sha256()
    size = 0
    try:
        with open(source_path, "rb") as src, open(tmp, "wb") as dst:
            while chunk := src.read(1024 * 1024):
                dst.write(chunk)
                hasher.update(chunk)
                size += len(chunk)
        os.replace(tmp, target)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return {
        "kind": "upload",
        "filename": filename,
        "stored_filename": safe_name,
        "ref": f"source/{safe_name}",
        "sha256": hasher.hexdigest(),
        "size_bytes": size,
    }


def _load_ocr_sidecar_payload(doc_dir: Path, doc_id: str) -> dict[str, Any]:
    sidecar_path = doc_dir / OCR_BLOCKS_SIDECAR_PATH
    if not sidecar_path.exists():
        raise HTTPException(404, f"layout sidecar not found for {doc_id}")
    try:
        sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise HTTPException(500, f"layout sidecar unreadable for {doc_id}: {exc}") from exc
    if not isinstance(sidecar, dict):
        raise HTTPException(500, f"layout sidecar unreadable for {doc_id}")
    return sidecar


def _sidecar_page_summaries(sidecar: dict[str, Any]) -> list[dict[str, Any]]:
    pages = sidecar.get("pages") if isinstance(sidecar.get("pages"), list) else []
    summaries: list[dict[str, Any]] = []
    for page in pages:
        if not isinstance(page, dict):
            continue
        blocks = page.get("blocks") if isinstance(page.get("blocks"), list) else []
        summaries.append(
            {
                "page": int(page.get("page") or 0),
                "width": int(page.get("width") or 0),
                "height": int(page.get("height") or 0),
                "block_count": len(blocks),
            }
        )
    return summaries


def _load_tables_sidecar(doc_dir: Path) -> list[dict[str, Any]]:
    tables_path = doc_dir / "tables.json"
    if not tables_path.exists():
        return []
    try:
        tables = json.loads(tables_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise HTTPException(500, f"tables sidecar unreadable: {exc}") from exc
    if not isinstance(tables, list):
        raise HTTPException(500, "tables sidecar unreadable")
    return [table for table in tables if isinstance(table, dict)]


def _resolve_table_json_path(doc_dir: Path, rel_path: str) -> Path | None:
    if not isinstance(rel_path, str):
        return None
    raw_path = Path(rel_path)
    if raw_path.is_absolute() or raw_path.suffix != ".json" or ".." in raw_path.parts:
        return None
    tables_dir = (doc_dir / "tables").resolve()
    path = (doc_dir / raw_path).resolve()
    try:
        path.relative_to(tables_dir)
    except ValueError:
        return None
    return path


def _strip_section_storage_wrapper(raw: str) -> str:
    body = raw
    body = re.sub(
        r"^# .*\n\n\*\*(?:章节|Section) .*?\n\n",
        "",
        body,
        count=1,
        flags=re.S,
    )
    body = re.sub(
        r"^\*\*(?:摘要|Summary)\*\*: .*?\n\n---\n\n",
        "",
        body,
        count=1,
        flags=re.S,
    )
    return body.strip()


def _backfill_manifest_tags(docs_dir: Path) -> dict[str, int]:
    """Patch legacy per-doc manifest.json files that predate the tags-in-manifest fix.

    Reads `tags` from doc-index.json and writes them into each manifest that is
    missing the field. Idempotent: manifests that already carry a `tags` list
    are skipped.
    """
    stats = {"checked": 0, "patched": 0, "skipped": 0, "missing_index": 0, "errors": 0}
    if not docs_dir.exists():
        return stats

    tags_by_id: dict[str, list[str]] = {}
    for entry in _load_doc_index(docs_dir):
        entry_id = entry.get("id")
        if not isinstance(entry_id, str):
            continue
        raw = entry.get("tags")
        if isinstance(raw, list):
            tags_by_id[entry_id] = [str(t) for t in raw]

    for manifest_path in docs_dir.rglob("manifest.json"):
        # Skip visual-debug sidecar manifests
        if VISUAL_DEBUG_ARTIFACT_DIR.split("/")[0] in manifest_path.parts:
            continue
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            stats["errors"] += 1
            continue
        if not isinstance(manifest, dict) or not isinstance(manifest.get("doc_id"), str):
            continue
        stats["checked"] += 1
        if isinstance(manifest.get("tags"), list):
            stats["skipped"] += 1
            continue
        doc_id = manifest["doc_id"]
        tags = tags_by_id.get(doc_id)
        if tags is None:
            stats["missing_index"] += 1
            tags = []
        manifest["tags"] = tags
        try:
            tmp_path = manifest_path.with_suffix(".tmp")
            tmp_path.write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            os.replace(tmp_path, manifest_path)
            stats["patched"] += 1
        except Exception:
            stats["errors"] += 1
    return stats


def _load_parsed_document_from_storage(
    docs_dir: Path, doc_id: str
) -> tuple[ParsedDocument, dict[str, Any], dict[str, Any]]:
    doc_dir = _resolve_doc_dir(docs_dir, doc_id)
    manifest_path = doc_dir / "manifest.json"
    if not manifest_path.exists():
        raise HTTPException(404, t("doc_not_found", doc_id=doc_id))

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    sections_meta = manifest.get("sections")
    if not isinstance(sections_meta, list):
        raise HTTPException(500, f"manifest missing sections for {doc_id}")

    sections: list[Section] = []
    for sec in sorted(
        (item for item in sections_meta if isinstance(item, dict)),
        key=lambda item: int(item.get("index", 0)),
    ):
        rel_path = sec.get("file")
        section_path = _resolve_manifest_section_path(doc_dir, rel_path)
        if not section_path or not section_path.exists():
            raise HTTPException(500, f"section file missing for {doc_id}: {rel_path}")

        raw = section_path.read_text(encoding="utf-8")
        lines = raw.splitlines()
        title = str(sec.get("title") or "")
        text = _strip_section_storage_wrapper(raw)
        if lines and lines[0].startswith("#"):
            title = lines[0].lstrip("#").strip() or title

        sections.append(
            Section(
                index=int(sec.get("index", len(sections) + 1)),
                title=title or f"Section {len(sections) + 1}",
                level=1,
                text=text,
                page_range=str(sec.get("page_range") or ""),
                sid=str(sec.get("sid") or ""),
                image_refs=[
                    str(value)
                    for value in sec.get("image_refs", [])
                    if isinstance(value, str)
                ],
            )
        )

    parsed = ParsedDocument(
        filename=str(manifest.get("filename") or doc_id),
        file_type=str(manifest.get("file_type") or "pdf"),
        total_pages=int((manifest.get("parse_metadata") or {}).get("total_pages") or 0),
        pages=[],
        sections=sections,
        ocr_page_count=int((manifest.get("parse_metadata") or {}).get("ocr_page_count") or 0),
        ocr_failed_pages=[
            int(p)
            for p in (
                manifest.get("ocr_failed_pages")
                or (manifest.get("parse_metadata") or {}).get("ocr_failed_pages")
                or []
            )
        ],
        table_count=0,
        metadata=dict(manifest.get("parse_metadata") or {}),
    )

    if not parsed.total_pages:
        meta_path = doc_dir / ".meta.json"
        if meta_path.exists():
            raw_meta = json.loads(meta_path.read_text(encoding="utf-8"))
            parsed.total_pages = int(raw_meta.get("total_pages") or 0)
            parsed.ocr_page_count = int(raw_meta.get("ocr_page_count") or parsed.ocr_page_count)
            parsed.table_count = int(raw_meta.get("table_count") or 0)

    metadata = manifest.get("metadata") if isinstance(manifest.get("metadata"), dict) else {}
    source_record = (
        manifest.get("source_file") if isinstance(manifest.get("source_file"), dict) else {}
    )
    return parsed, metadata, source_record


def _filter_documents(
    documents: list[dict[str, Any]],
    *,
    file_type: str | None = None,
    content_type: str | None = None,
    tags: str | None = None,
    metadata_filters: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    filtered = documents
    if file_type:
        filtered = [d for d in filtered if d.get("file_type") == file_type]
    if content_type:
        normalized_content_type = _normalize_content_type(content_type)
        filtered = [
            d
            for d in filtered
            if _normalize_content_type(d.get("content_type") or "General") == normalized_content_type
        ]
    if tags:
        tag_list = [t.strip() for t in tags.split(",") if t.strip()]
        filtered = [d for d in filtered if any(t in (d.get("tags") or []) for t in tag_list)]
    if metadata_filters:
        filtered = [
            d
            for d in filtered
            if _matches_metadata_filters(d.get("metadata") or {}, metadata_filters)
        ]
    return filtered


def _resolve_manifest_section_path(doc_dir: Path, rel_path: str) -> Path | None:
    """Resolve a manifest section entry's ``file`` to a path inside the doc dir.

    Both ``sections/`` and ``tables/`` are allowed: web captures declare their
    extracted tables as manifest ``sections`` entries pointing at
    ``tables/table-NN.md``, and a sections-only whitelist silently dropped every
    one of them from search_sections / chunks / search_text.
    """
    if not isinstance(rel_path, str):
        return None
    raw_path = Path(rel_path)
    if raw_path.is_absolute() or raw_path.suffix != ".md":
        return None
    resolved = (doc_dir / raw_path).resolve()
    for sub in ("sections", "tables"):
        try:
            resolved.relative_to((doc_dir / sub).resolve())
        except ValueError:
            continue
        return resolved
    return None


def _load_section_records(
    docs_dir: Path, doc_id: str
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    _validate_doc_id(doc_id)
    doc_dir = _resolve_doc_dir(docs_dir, doc_id)
    manifest_path = doc_dir / "manifest.json"
    if not manifest_path.exists():
        raise HTTPException(404, t("doc_not_found", doc_id=doc_id))
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise HTTPException(500, f"manifest unreadable for {doc_id}: {exc}") from exc
    sections_meta = manifest.get("sections")
    if not isinstance(sections_meta, list):
        raise HTTPException(500, f"manifest missing sections for {doc_id}")

    records: list[dict[str, Any]] = []
    for sec in sorted(
        (item for item in sections_meta if isinstance(item, dict)),
        key=lambda item: int(item.get("index", item.get("order", 0)) or 0),
    ):
        section_path = _resolve_manifest_section_path(doc_dir, sec.get("file", ""))
        if not section_path or not section_path.exists():
            continue
        raw = section_path.read_text(encoding="utf-8")
        text = _strip_section_storage_wrapper(raw)
        page_start = sec.get("page_start")
        page_end = sec.get("page_end")
        if page_start is None and page_end is None:
            page_start, page_end = _page_bounds(sec.get("page_range"))
        token_estimate = int(sec.get("token_estimate") or _estimate_tokens(text))
        record = {
            **sec,
            "doc_id": doc_id,
            "text": text,
            "page_start": page_start,
            "page_end": page_end,
            "char_count": len(text),
            "token_estimate": token_estimate,
        }
        records.append(record)
    return manifest, records


def _make_chunk(
    doc_id: str,
    index: int,
    records: list[dict[str, Any]],
    text: str,
    *,
    include_text: bool,
) -> dict[str, Any]:
    section_ids = [str(r.get("sid") or "") for r in records if r.get("sid")]
    page_starts = [r.get("page_start") for r in records if isinstance(r.get("page_start"), int)]
    page_ends = [r.get("page_end") for r in records if isinstance(r.get("page_end"), int)]
    chunk = {
        "chunk_id": f"chunk-{index:04d}",
        "doc_id": doc_id,
        "index": index,
        "section_ids": section_ids,
        "title": " / ".join(str(r.get("title") or "") for r in records[:3]).strip(" / "),
        "page_start": min(page_starts) if page_starts else None,
        "page_end": max(page_ends) if page_ends else None,
        "char_count": len(text),
        "token_estimate": _estimate_tokens(text),
        "provenance": [
            {
                "doc_id": doc_id,
                "sid": r.get("sid"),
                "title": r.get("title"),
                "page_start": r.get("page_start"),
                "page_end": r.get("page_end"),
                "token_estimate": r.get("token_estimate"),
            }
            for r in records
        ],
    }
    if include_text:
        chunk["text"] = text
    return chunk


_FENCE_LINE_RE = re.compile(r"^\s*(?:```|~~~)")


def _split_into_atomic_blocks(text: str) -> list[str]:
    """Split on blank lines, except inside a fenced code block.

    Splitting on every blank line cuts a fence in half: the first chunk keeps an
    opening ``` with nothing closing it and the next starts with a stray closing
    one, so a consumer reading either sees broken markdown — everything after the
    orphan fence renders as code. A blank line between two functions in a code
    sample is completely ordinary, so this is not a rare shape.
    """
    blocks: list[str] = []
    current: list[str] = []
    in_fence = False

    def flush() -> None:
        joined = "\n".join(current).strip()
        current.clear()
        if joined:
            blocks.append(joined)

    for line in text.split("\n"):
        if _FENCE_LINE_RE.match(line):
            if in_fence:
                current.append(line)
                in_fence = False
                flush()
                continue
            # An opening fence starts its own block, so the paragraph before it
            # is not glued to the code.
            flush()
            in_fence = True
            current.append(line)
            continue
        if in_fence:
            current.append(line)
            continue
        if not line.strip():
            flush()
        else:
            current.append(line)
    flush()
    return blocks


def _tail_lines_within(text: str, overlap_tokens: int) -> str:
    """The trailing whole lines of ``text`` that fit in ``overlap_tokens``.

    Slicing the last N characters instead cuts mid-word, mid-table-row, or into
    a code fence — the overlap exists to give the next chunk context, and half a
    row is not context.

    Whole lines are not enough on their own. When the previous chunk ends with a
    fenced block, a trailing-line overlap starts *inside* the fence and carries
    its closing ``` into the next chunk, which then opens with unbalanced
    markdown — the same broken output this splitter was changed to stop
    producing, arriving through the overlap instead of through the split. So an
    overlap that begins inside a fence is trimmed forward past the close, which
    may leave nothing to carry. Nothing is the right answer there: the fence is
    already whole in the previous chunk.
    """
    if overlap_tokens <= 0:
        return ""
    lines = text.split("\n")
    kept: list[str] = []
    for line in reversed(lines):
        candidate = [line, *kept]
        if _estimate_tokens("\n".join(candidate)) > overlap_tokens and kept:
            break
        kept = candidate

    # An odd number of fence markers means the tail starts inside a fence: the
    # first marker going forward is its close. Drop through it.
    while kept and sum(1 for line in kept if _FENCE_LINE_RE.match(line)) % 2:
        kept.pop(0)
    return "\n".join(kept).strip()


def _split_text_by_token_estimate(
    record: dict[str, Any],
    *,
    max_tokens: int,
    overlap_tokens: int,
    include_text: bool,
    start_index: int,
) -> list[dict[str, Any]]:
    text = str(record.get("text") or "")
    paragraphs = _split_into_atomic_blocks(text)
    if not paragraphs:
        paragraphs = [text]

    chunks: list[dict[str, Any]] = []
    current_parts: list[str] = []
    current_tokens = 0
    chunk_index = start_index
    for para in paragraphs:
        para_tokens = _estimate_tokens(para)
        if current_parts and current_tokens + para_tokens > max_tokens:
            chunk_text = "\n\n".join(current_parts).strip()
            chunks.append(
                _make_chunk(
                    str(record["doc_id"]),
                    chunk_index,
                    [record],
                    chunk_text,
                    include_text=include_text,
                )
            )
            chunk_index += 1
            if overlap_tokens:
                carried = _tail_lines_within(chunk_text, overlap_tokens)
                current_parts = [carried] if carried else []
                current_tokens = _estimate_tokens(carried) if carried else 0
            else:
                current_parts = []
                current_tokens = 0
        current_parts.append(para)
        current_tokens += para_tokens

    if current_parts:
        chunks.append(
            _make_chunk(
                str(record["doc_id"]),
                chunk_index,
                [record],
                "\n\n".join(current_parts).strip(),
                include_text=include_text,
            )
        )
    return chunks


def _chunk_sections(
    doc_id: str,
    records: list[dict[str, Any]],
    request: ChunkRequest,
) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    current_records: list[dict[str, Any]] = []
    current_parts: list[str] = []
    current_tokens = 0

    def flush() -> None:
        nonlocal current_records, current_parts, current_tokens
        if not current_records:
            return
        chunks.append(
            _make_chunk(
                doc_id,
                len(chunks) + 1,
                current_records,
                "\n\n".join(current_parts).strip(),
                include_text=request.include_text,
            )
        )
        current_records = []
        current_parts = []
        current_tokens = 0

    for record in records:
        text = str(record.get("text") or "")
        tokens = int(record.get("token_estimate") or _estimate_tokens(text))
        if tokens > request.max_tokens_per_chunk:
            flush()
            split_chunks = _split_text_by_token_estimate(
                record,
                max_tokens=request.max_tokens_per_chunk,
                overlap_tokens=request.overlap_tokens,
                include_text=request.include_text,
                start_index=len(chunks) + 1,
            )
            chunks.extend(split_chunks)
            continue

        can_merge = (
            request.merge_short_sections
            and current_records
            and current_tokens + tokens <= request.max_tokens_per_chunk
            and (
                current_tokens < request.merge_threshold_tokens
                or tokens < request.merge_threshold_tokens
            )
        )
        if not current_records or can_merge:
            current_records.append(record)
            current_parts.append(text)
            current_tokens += tokens
            continue

        flush()
        current_records.append(record)
        current_parts.append(text)
        current_tokens = tokens

    flush()
    return chunks


def _make_snippet(text: str, query: str, radius: int = 90) -> str:
    haystack = text.strip()
    if not haystack:
        return ""
    idx = haystack.lower().find(query.lower())
    if idx == -1:
        return haystack[: radius * 2].strip()
    start = max(0, idx - radius)
    end = min(len(haystack), idx + len(query) + radius)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(haystack) else ""
    return prefix + haystack[start:end].strip() + suffix


def _search_score(*parts: tuple[bool, float]) -> float:
    return sum(weight for matched, weight in parts if matched)


@app.get("/health")
async def health():
    return {
        "ok": True,
        "version": __version__,
        "docs_dir": _mask_path(_get_docs_dir()),
        "supported_formats": SUPPORTED_FORMATS,
        # A separate key on purpose: supported_formats means "will be parsed",
        # and a caller that probes health before uploading must not read these
        # as parseable. They take store_only=true instead.
        "raw_formats": RAW_FORMATS,
    }


_detach_signal: contextvars.ContextVar[asyncio.Event | None] = contextvars.ContextVar(
    "mantisfetch_detach_signal", default=None
)


def _allow_running_detached() -> None:
    """Declare that this handler no longer needs anything the request owns.

    Called once the upload has been copied out of the multipart ``UploadFile``;
    see ``_survives_client_disconnect``. A no-op outside a decorated handler.
    """
    signal = _detach_signal.get()
    if signal is not None:
        signal.set()


def _survives_client_disconnect(fn):
    """Run an endpoint in a task that the client's disconnect cannot cancel.

    Parsing hands its real work to executor threads, and a thread cannot be
    cancelled — so a disconnect never actually stops the work, it only unwinds
    the coroutine that was waiting for it. The result was that a client-side
    timeout in the middle of a several-minute parse threw away everything the
    machine had already computed: the parse thread ran to completion, logged
    "Parse complete", and then nothing was written, because the coroutine that
    would have written it was gone. The library kept only an empty document
    directory (#199).

    Shielding the whole handler means the disconnect still returns immediately
    to the client, while the work that was going to happen regardless now also
    lands. The handler keeps its own locks, parse slot and scratch file until it
    finishes, so nothing is released early on the caller's behalf.

    Detaching is only safe once the handler owns its input. Until the upload has
    been copied to the scratch file, the bytes still live in a multipart
    ``UploadFile`` that FastAPI closes as the request unwinds, and a detached
    task would fault on it ("I/O operation on closed file") instead of writing
    anything. Nothing is lost by giving up that early — the document was never
    received in full — so the handler calls ``_allow_running_detached()`` at the
    point it stops needing the request, and a disconnect before that cancels for
    real.
    """

    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        detachable = asyncio.Event()
        token = _detach_signal.set(detachable)
        try:
            # ensure_future copies the current context, so the handler sees this
            # same Event object and setting it there is visible here.
            task = asyncio.ensure_future(fn(*args, **kwargs))
        finally:
            _detach_signal.reset(token)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.done():
                raise
            if not detachable.is_set():
                logger.info(
                    "Client disconnected during %s before its upload was staged; "
                    "nothing to preserve",
                    fn.__name__,
                )
                task.cancel()
                raise
            logger.warning(
                "Client disconnected during %s; it keeps running and will still write its result",
                fn.__name__,
            )
            # Nobody is left to await the task, so retrieve whatever it ends up
            # raising — otherwise the loop reports it as never-retrieved at GC
            # time, long after the fact and with no context.
            task.add_done_callback(_log_detached_endpoint_result)
            raise

    return wrapper


def _log_detached_endpoint_result(task: asyncio.Future) -> None:
    """Consume the outcome of a handler whose client had already gone away."""
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.warning("Detached endpoint finished with an error: %r", exc)
    else:
        logger.info("Detached endpoint finished after the client disconnected")


def _parse_tags(tags: str | None) -> list[str]:
    """Tags arrive as a JSON array string, or as a comma-separated list."""
    if not tags:
        return []
    try:
        return json.loads(tags)
    except json.JSONDecodeError:
        return [t.strip() for t in tags.split(",") if t.strip()]


def _find_visible_source_sha256(
    docs_dir: Path, sha256: str, exclude_doc_id: str, actor: Actor | None
) -> str | None:
    """Another document with these bytes that this caller may already know about.

    The index can hold several copies. The first match may be someone else's
    private document; naming it would leak it, and stopping there would hide
    this caller's own later copy. With the switch off every match is visible,
    so this is the first hit, as before. Advisory only: the document the
    caller asked for is still created (SharedSpecs 20260708 amendment-1 M5).
    """
    if not sha256:
        return None
    for entry in _load_doc_index(docs_dir):
        if entry.get("id") == exclude_doc_id or entry.get("source_sha256") != sha256:
            continue
        if not _row_discoverable(entry, actor):
            continue
        ident = entry.get("id")
        return str(ident) if ident else None
    return None


async def _store_only_ingest(
    docs_dir: Path,
    *,
    filename: str,
    suffix: str,
    scratch_path: Path,
    total_size: int,
    doc_id: str | None,
    id_strategy: str | None,
    requested_content_type: str,
    parsed_metadata: dict[str, Any],
    tags: str | None,
    replace: bool,
    will_replace: bool,
    t_entry: float,
    actor: Actor | None = None,
    shared: bool = False,
) -> ParseResponse:
    """Store an original file with no parse products at all (store_only=true).

    The raw channel (SharedSpecs 20260708 amendment-1 M1): markdown and images
    go into the library so the chat that carried them has a durable, deletable
    place to point at, but nothing here is extracted, summarized or indexed for
    text — the model reads the original.

    Deliberately outside the parse queue. There is nothing to parse, so a
    request here must not wait behind two OCR jobs: AULO's ingest model
    (IRP 20260801 §2.2) is "land the bytes and answer", and an 8 MiB image
    queued for ten minutes breaks it. The upload gate and the staged-bytes
    accounting still apply — those bound disk, which this does consume.
    """
    d_id, d_id_lock = await _reserve_doc_id(docs_dir, filename, doc_id, id_strategy)
    async with d_id_lock:
        dedup_status = "replaced" if will_replace else "miss"
        # Same TOCTOU recheck the parse path makes: two concurrent same-id
        # requests both saw the id as free before either had written.
        if doc_id:
            _refuse_deleted_doc_id(d_id, t_entry)
            exists_now = _doc_exists_anywhere(docs_dir, d_id)
            if exists_now and not replace:
                raise _doc_id_conflict(docs_dir, doc_id, store_only=True)
            if exists_now and not will_replace:
                will_replace = True
                dedup_status = "replaced"
            if will_replace:
                _reject_unowned_replace(docs_dir, d_id, actor)

        selected_content_type = (
            _doc_content_type(docs_dir, d_id) if will_replace else requested_content_type
        )
        storage_path = _doc_storage_rel_path(d_id, selected_content_type)
        doc_dir = _doc_storage_dir(docs_dir, d_id, selected_content_type)
        doc_dir.mkdir(parents=True, exist_ok=True)
        if will_replace:
            # Ahead of the try: a refusal must not reach the failure recorder,
            # which puts a stash back over the current source.
            await asyncio.to_thread(_settle_before_replacing, docs_dir, d_id, doc_dir)
        try:
            return await asyncio.to_thread(
                _store_raw_serialized,
                docs_dir,
                doc_dir=doc_dir,
                d_id=d_id,
                filename=filename,
                suffix=suffix,
                scratch_path=scratch_path,
                total_size=total_size,
                parsed_metadata=parsed_metadata,
                tags=tags,
                selected_content_type=selected_content_type,
                storage_path=storage_path,
                dedup_status=dedup_status,
                will_replace=will_replace,
                actor=actor,
                shared=shared,
                t_entry=t_entry,
            )
        except HTTPException as exc:
            _record_parse_failure(
                doc_dir, d_id, "store", str(exc.detail),
                docs_dir=docs_dir, replacing=will_replace,
            )
            raise
        except Exception as exc:
            _record_parse_failure(
                doc_dir, d_id, "store", str(exc), docs_dir=docs_dir, replacing=will_replace,
            )
            raise HTTPException(500, f"could not store {filename}: {exc}") from exc


def _store_raw_serialized(
    docs_dir: Path,
    *,
    doc_dir: Path,
    d_id: str,
    will_replace: bool,
    **write_kwargs: Any,
) -> ParseResponse:
    """The whole raw write, held against anything else touching this document.

    ``_document_writer_lock`` rather than the caller's per-doc asyncio lock,
    which cannot cover the other writer: a deferred summary runs in a plain
    thread that can never take an asyncio lock, and it rewrites the same
    directory — same ``.rollback/``, same products. Every other rewrite in this
    file goes through ``_reversible_rewrite``, which takes this lock for exactly
    that reason (#168); the raw path is the one that does not go through it, so
    it takes the lock itself.

    Synchronous and run in a thread, so acquiring a threading lock never blocks
    the event loop.
    """
    with _document_writer_lock(docs_dir, d_id):
        # A replacement runs under the same rollback the parse path uses (#212):
        # the source it is about to overwrite moves aside first, and the products
        # it is about to remove move into .rollback/. A raw document is its
        # original file and nothing else, so the parse products of the document
        # it replaces have to go — but only in a way a failed persist can undo,
        # or a disk error would destroy a document that was perfectly readable a
        # moment ago.
        if will_replace:
            _stash_source(doc_dir, docs_dir=docs_dir, doc_id=d_id)
        with _restore_on_failure(doc_dir, include_extracted=True, docs_dir=docs_dir, doc_id=d_id):
            # These are copied into the rollback rather than moved, because a
            # re-parse reads some of them back. Nothing here does, and leaving
            # them would make the result read as parsed while its manifest says
            # raw. Removed before the persist: that is the step that can fail on
            # a full disk, and rollback should have only these cheap renames to
            # undo when it does.
            for name in _OVERWRITTEN_FILES:
                if name != "manifest.json":
                    (doc_dir / name).unlink(missing_ok=True)
            response = _write_raw_document(docs_dir, doc_dir=doc_dir, d_id=d_id, **write_kwargs)
        # A raw ingest that succeeds clears a marker an earlier failed attempt on
        # the same doc_id left, and drops the stash the replacement no longer
        # needs — the same two closing steps the parse path takes, but inside the
        # lock, because both of them move files around in this directory.
        _clear_parse_failure(doc_dir)
        _discard_stashed_source(doc_dir)
        return response


def _write_raw_document(
    docs_dir: Path,
    *,
    doc_dir: Path,
    d_id: str,
    filename: str,
    suffix: str,
    scratch_path: Path,
    total_size: int,
    parsed_metadata: dict[str, Any],
    tags: str | None,
    selected_content_type: str,
    storage_path: str,
    dedup_status: str,
    t_entry: float,
    actor: Actor | None = None,
    shared: bool = False,
) -> ParseResponse:
    """Write the original, the manifest and the index entry, in that order.

    Split out so the rollback context above reads as one transaction: everything
    here either lands or is undone.
    """
    source_record = _persist_source_file(doc_dir, filename, scratch_path)
    # Advisory only: the document the caller asked for is created either
    # way, under the doc_id the caller asked for. Returning the other id
    # instead would break `response.doc_id == request.doc_id` (which both
    # AULO's mapping row and Harness's 409-as-success rely on), and sharing
    # one doc_id across two chats would let the first session's cleanup
    # delete the second session's attachment — this library has no
    # reference counting (SharedSpecs 20260708 amendment-1 M5).
    existing_doc_id = _find_visible_source_sha256(
        docs_dir, source_record["sha256"], d_id, actor
    )
    if existing_doc_id and dedup_status == "miss":
        dedup_status = "hit"

    media_type = RAW_MEDIA_TYPES[suffix]
    created_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    parsed_tags = _parse_tags(tags)
    digest = f"{filename} ({media_type}, {total_size} bytes)"
    manifest = {
        "doc_id": d_id,
        # The one discriminator. Absent on the parsed side, never null.
        "kind": "raw",
        "filename": filename,
        "file_type": suffix.lstrip("."),
        # Recorded at ingest so the byte face answers with the type the
        # document was admitted as, rather than re-guessing from its name.
        "media_type": media_type,
        "source": "upload",
        "content_type": selected_content_type,
        "storage_path": storage_path,
        "shared": bool(shared),
        "tags": parsed_tags,
        "total_pages": 0,
        "section_count": 0,
        "table_count": 0,
        "image_count": 0,
        "metadata": parsed_metadata,
        "source_file": source_record,
        # Only what exists. Listing digest/brief/full here would send every
        # reader to four files that were never written.
        "paths": {"source": source_record["ref"]},
        "sections": [],
        "provenance": {
            "source": "upload",
            "source_url": filename,
            "created_at": created_at,
            **(ownership := _actor_provenance(doc_dir, actor)),
            "content_hash": "",
            # No summary worker runs for a raw document, but one may still be
            # in flight for the parsed document this replaces; a token here
            # is what tells it its target is gone.
            "generation": "sha256:"
            + hashlib.sha256(f"raw:{d_id}:{source_record['sha256']}".encode()).hexdigest(),
            "source_kind": source_record["kind"],
            "source_filename": source_record["filename"],
            "source_ref": source_record["ref"],
            "source_sha256": source_record["sha256"],
            "source_size_bytes": source_record["size_bytes"],
        },
    }
    _write_json(doc_dir / "manifest.json", manifest)
    meta = {
        "doc_id": d_id,
        "filename": filename,
        "file_type": suffix.lstrip("."),
        "total_pages": 0,
        "section_count": 0,
        "table_count": 0,
        "ocr_page_count": 0,
        "created_at": created_at,
        "metadata": parsed_metadata,
        "content_type": selected_content_type,
        "storage_path": storage_path,
    }
    # The text a replaced parsed document put in the library-wide FTS table is
    # part of its state too, and nothing else here removes it: full.md and the
    # lowercase caches are unlinked above, so file-based search stops matching,
    # while the FTS row would go on answering with the old body. Inside the
    # rollback context, so a failed write puts the row back.
    _clear_search_index(docs_dir, d_id)
    _update_doc_index(
        docs_dir,
        meta,
        digest,
        tags=parsed_tags,
        source="upload",
        source_url=filename,
        content_hash="",
        metadata=parsed_metadata,
        source_record=source_record,
        content_type=selected_content_type,
        storage_path=storage_path,
        kind="raw",
        created_by=ownership["created_by"],
        created_via=ownership["created_via"],
        shared=bool(shared),
    )
    logger.info("stored raw document %s (%s, %d bytes)", d_id, media_type, total_size)
    return ParseResponse(
        doc_id=d_id,
        filename=filename,
        file_type=suffix.lstrip("."),
        total_pages=0,
        section_count=0,
        table_count=0,
        image_count=0,
        ocr_page_count=0,
        digest=digest,
        manifest_path=f"docs/{storage_path}/manifest.json",
        processing_time_sec=round(time.monotonic() - t_entry, 2),
        source_ref=source_record["ref"],
        content_type=selected_content_type,
        storage_path=storage_path,
        kind="raw",
        dedup=dedup_status,
        existing_doc_id=existing_doc_id,
    )


async def _reserve_doc_id(
    docs_dir: Path,
    filename: str,
    doc_id: str | None,
    id_strategy: str | None,
) -> tuple[str, asyncio.Lock]:
    """Atomically resolve a doc_id and reserve it via the per-doc lock dict.

    Holding `_doc_id_parse_locks_guard` around resolve + insert means concurrent
    same-explicit-id requests serialize, and concurrent source_filename uploads
    can't both pick the same id (the second sees the first's reservation via
    `_next_filename_doc_id`'s `in _doc_id_parse_locks` check and rolls to the
    next candidate).
    """
    async with _doc_id_parse_locks_guard:
        d_id = _resolve_doc_id(docs_dir, filename, doc_id, id_strategy)
        d_id_lock = _doc_id_parse_locks.get(d_id)
        if d_id_lock is None:
            d_id_lock = asyncio.Lock()
            _doc_id_parse_locks[d_id] = d_id_lock
    return d_id, d_id_lock


async def _precheck_upload(
    scratch_path: Path | None,
    *,
    filename: str,
    suffix: str,
    budget_seconds: float | None,
    parse_mode: str | None,
    metadata: str | None,
    document_profile: str | None,
    field_ocr_config: str | None,
    force_ocr: bool,
    ocr_pages: str | None,
    concurrency: int,
    extract_images: bool,
    ocr_images: bool,
    max_images: int,
    max_ocr_images: int,
) -> dict[str, Any] | None:
    """Every refusal that is a property of the upload, raised before a doc_id exists.

    A 422 for an OOXML file that is not a zip or is over its unzip/row/cell
    budget, a PDF with no header, a document estimated over ``budget_seconds``,
    and a .docx asking to OCR more images than allowed. Returns the parse
    estimate (None without a budget) for the slot wait to reserve.
    """
    # The OOXML formats are zips. A file that is not one cannot be read as
    # one, and nothing downstream will say so: MarkItDown falls back to
    # reading the bytes as plain text, so 40 bytes of junk named .docx came
    # back 200 with a one-section document holding the junk. The unzip
    # budget check already spots this and returns, deferring to "a clearer
    # parse error" that never arrives.
    #
    # is_zipfile reads the end-of-central-directory record only, so a
    # truncated archive fails here too. Legacy .doc/.ppt/.xls are OLE2, not
    # zips, and are not checked.
    if suffix in _OOXML_SUFFIXES and scratch_path is not None:
        if not await asyncio.to_thread(zipfile.is_zipfile, scratch_path):
            raise HTTPException(
                422,
                f"{filename} is not a valid {suffix.lstrip('.')} file (not a zip archive)",
            )
        # And budgets that have to hold before anything expands it: every
        # OOXML entry within the unzip budget, and a workbook within the row
        # limit. Ahead of the doc_id, because both are properties of the
        # upload — over either is a refused request, not a failed parse.
        await asyncio.to_thread(_check_ooxml_unzip_budget, scratch_path)
        if suffix == ".xlsx":
            await asyncio.to_thread(
                _check_xlsx_row_budget, scratch_path, MAX_PARSE_ROWS, filename,
                MAX_PARSE_CELLS,
            )

    # The same refusal for a PDF, so all three land the same way: no id, no
    # directory, no failure record. Without it a binary blob renamed .pdf
    # still reserved DOC-0xx and left a .parse-failed.json behind, because
    # by then a parse had been attempted and #209 keeps a record of one.
    #
    # The bound is PyMuPDF's own. It does not require the header at any
    # offset — measured, it opens a file with a megabyte of junk in front of
    # %PDF- — and it raises FileDataError whenever %PDF- is absent
    # altogether. So "the marker appears somewhere" is exactly as permissive
    # as the parser, and no file this refuses is one it could have read. A
    # PDF whose header is there but whose body is broken still reaches the
    # parser, and still leaves the record that says a parse was tried.
    if suffix == ".pdf" and scratch_path is not None:
        if not await asyncio.to_thread(_contains_bytes, scratch_path, b"%PDF-"):
            raise HTTPException(422, f"{filename} is not a valid pdf file (no %PDF- header)")

    # Refuse a document this call cannot afford, before it costs anything.
    # The estimate is cheap and runs before the doc_id is minted, so a
    # refusal burns no id and leaves no directory. It has to sit inside this
    # try: its finally is what removes the staged upload, and raising above
    # it would strand a file of up to MAX_UPLOAD_BYTES in .upload-tmp on
    # every refusal.
    #
    # No budget means no refusal. A caller that did not ask for one is either
    # a background ingest with time to spare (the REST leg exists to absorb
    # exactly the documents this would reject) or predates the field; giving
    # them a default would refuse the very work the background path is for.
    # The MCP tool, which has a client timeout it cannot see, sends its own.
    # Hoisted: the slot wait below reserves the estimated parse time out of
    # the same budget, so the answer lands inside the window the caller declared.
    estimate: dict[str, Any] | None = None
    if budget_seconds is not None and budget_seconds > 0 and scratch_path is not None:
        # The mode decides whether pages go to the LLM at all, and the profile
        # can add region OCR on top; both can arrive through the metadata blob
        # or the environment rather than the form. Resolve them the way the
        # handler will — and if they cannot be resolved, skip the estimate
        # rather than estimating a plan we do not know. A mode of None reads
        # as "not full" downstream and would produce a confident number for
        # the wrong plan.
        effective_mode, effective_profile = _effective_parse_plan(
            parse_mode, metadata, document_profile, field_ocr_config
        )
        # In a thread: it opens the PDF and inspects every page, which on a
        # long document is real time the event loop would otherwise spend
        # not serving anyone else.
        estimate = (
            await asyncio.to_thread(
                _estimate_parse_seconds,
                scratch_path,
                suffix,
                force_ocr=force_ocr,
                ocr_pages_spec=ocr_pages,
                parse_mode=effective_mode,
                concurrency=concurrency,
                profile=effective_profile,
            )
            if effective_mode is not None
            else None
        )
        if estimate is not None and estimate["estimated_seconds"] > budget_seconds:
            raise HTTPException(
                422,
                {
                    "error": "parse_budget_exceeded",
                    "message": (
                        f"parsing this document is estimated at "
                        f"{estimate['estimated_seconds']}s, over the "
                        f"{budget_seconds}s budget this call declared. It was not "
                        f"started. Ingest it through a path that can wait for it."
                    ),
                    **estimate,
                    "budget_seconds": budget_seconds,
                },
            )

    # Pre-validate the Word OCR image limit for .docx so the 422 fires
    # before _resolve_doc_id advances .counter (issue #67). The check
    # reads two XML files from the docx zip (~50ms) and only runs when
    # OCR was actually requested. .doc files skip this — converting them
    # to .docx for the count would cost 1-5s of LibreOffice startup, so
    # their (rare) counter gap is accepted.
    if suffix == ".docx" and extract_images and ocr_images and scratch_path is not None:
        # Mirror the 0..1000 clamp the in-lock path applies, so requests
        # with max_images=2000 don't get a 422 here that the lock would
        # let through after clamping (max_images -> 1000).
        early_max_images = max(0, min(int(max_images), 1000))
        early_max_ocr_images = max(0, min(int(max_ocr_images), 1000))
        early_embedded = _count_word_embedded_image_references(scratch_path)
        early_requested = min(early_embedded, early_max_images)
        if early_requested > early_max_ocr_images:
            raise HTTPException(
                422,
                (
                    "word embedded image OCR refused: "
                    f"{early_requested} requested images exceeds "
                    f"max_ocr_images={early_max_ocr_images} "
                    f"(embedded_image_count={early_embedded}, max_images={early_max_images}). "
                    "Retry with ocr_images=false, a higher max_ocr_images value, "
                    "or a lower max_images value."
                ),
            )
    return estimate


async def _parse_by_suffix(
    tmp_path: Path,
    suffix: str,
    *,
    doc_storage_dir: Path,
    parsed_metadata: dict[str, Any],
    profile: DocumentProfile | None,
    requested_parse_mode: str | None,
    field_ocr_profile: str | None,
    requested_field_ocr_config: str | None,
    manual_blank_pages_spec: str | None,
    force_ocr: bool,
    ocr_pages: str | None,
    extract_tables: bool,
    max_tables_per_page: int,
    concurrency: int,
    extract_images: bool,
    ocr_images: bool,
    max_images: int,
    max_ocr_images: int,
    selected_image_ocr_backend: str,
) -> ParsedDocument:
    """Run the parser for ``suffix`` on the staged upload, off the event loop.

    Records the Word image inventory into ``parsed_metadata`` in place. Raises
    what the parser raises; the caller records the failure.
    """
    loop = asyncio.get_event_loop()
    if suffix == ".pdf":

        def _prewarm_then_parse() -> ParsedDocument:
            # In the executor, with the parse: planning reads the
            # PDF, and the worker lock is held by whichever thread
            # is OCRing a page — up to the request timeout. Taken on
            # the event loop, a second scanned PDF stalled every
            # request on the process, /health included, until the
            # first one's page finished.
            if PREWARM_LOCAL_OCR:
                _prewarm_local_ocr_for_pdf(
                    tmp_path,
                    profile=profile,
                    parse_mode=requested_parse_mode,
                    force_ocr=force_ocr,
                    ocr_pages_spec=ocr_pages,
                    manual_blank_pages_spec=manual_blank_pages_spec,
                )
            return parse_pdf(
                tmp_path,
                force_ocr=force_ocr,
                ocr_threshold=OCR_THRESHOLD,
                ocr_pages_spec=ocr_pages,
                extract_tables=extract_tables,
                max_tables_per_page=max_tables_per_page,
                concurrency=concurrency,
                cache_dir=doc_storage_dir,
                field_ocr_profile=field_ocr_profile,
                field_ocr_config=requested_field_ocr_config,
                parse_mode=requested_parse_mode,
                manual_blank_pages_spec=manual_blank_pages_spec,
            )

        parsed = await loop.run_in_executor(None, _prewarm_then_parse)
    elif suffix in (".doc", ".docx"):
        # LibreOffice conversion shells out and can take seconds —
        # run it off the event loop.
        word_path = (
            await loop.run_in_executor(None, _convert_legacy_office, tmp_path, "docx")
            if suffix == ".doc"
            else tmp_path
        )
        if extract_images:
            embedded_image_count = _count_word_embedded_image_references(word_path)
            requested_ocr_image_count = min(embedded_image_count, max_images)
            parsed_metadata.setdefault("embedded_image_count", embedded_image_count)
            parsed_metadata.setdefault(
                "requested_image_count", requested_ocr_image_count
            )
            parsed_metadata.setdefault(
                "image_inventory_truncated",
                bool(embedded_image_count > requested_ocr_image_count),
            )
            if ocr_images:
                parsed_metadata.setdefault(
                    "requested_ocr_image_count", requested_ocr_image_count
                )
            if ocr_images and requested_ocr_image_count > max_ocr_images:
                raise HTTPException(
                    422,
                    (
                        "word embedded image OCR refused: "
                        f"{requested_ocr_image_count} requested images exceeds "
                        f"max_ocr_images={max_ocr_images} "
                        f"(embedded_image_count={embedded_image_count}, max_images={max_images}). "
                        "Retry with ocr_images=false, a higher max_ocr_images value, "
                        "or a lower max_images value."
                    ),
                )
        parsed = await loop.run_in_executor(
            None,
            lambda: parse_word(
                word_path,
                extract_tables=extract_tables,
                profile=profile,
                extract_images=extract_images,
                ocr_images=ocr_images,
                image_ocr_backend=selected_image_ocr_backend,
                max_images=max_images,
            ),
        )
    elif suffix in (".xlsx", ".xls"):
        parsed = await loop.run_in_executor(None, lambda: parse_xlsx(tmp_path))
    elif suffix == ".csv":
        parsed = await loop.run_in_executor(None, lambda: parse_csv(tmp_path))
    elif suffix == ".ppt":
        parsed = await loop.run_in_executor(
            None,
            lambda: parse_generic(
                _convert_legacy_office(tmp_path, "pptx"),
                profile=profile,
                extract_tables=extract_tables,
            ),
        )
    else:  # .pptx, .html, .htm, etc.
        parsed = await loop.run_in_executor(
            None,
            lambda: parse_generic(
                tmp_path, profile=profile, extract_tables=extract_tables
            ),
        )
    return parsed


@app.post("/parse", response_model=ParseResponse)
@_survives_client_disconnect
async def api_parse_doc(
    request: Request,
    file: UploadFile = File(...),
    doc_id: str | None = Form(None),
    content_type: str = Form("General"),
    generate_summary: _FormFlagTrue = None,
    summary_mode: str | None = Form(None),
    document_profile: str | None = Form(None),
    field_ocr_config: str | None = Form(None),
    parse_mode: str | None = Form(None),
    id_strategy: str | None = Form(None),
    skip_ocr_pages: str | None = Form(None),
    force_ocr: bool = Form(False),
    ocr_pages: str | None = Form(None),
    extract_tables: _FormFlagTrue = None,
    extract_images: bool = Form(False),
    ocr_images: bool = Form(False),
    image_ocr_backend: str = Form("auto"),
    max_images: int = Form(200),
    max_ocr_images: int = Form(WORD_IMAGE_OCR_MAX_IMAGES),
    max_tables_per_page: int = Form(3, ge=0, le=50),
    concurrency: int = Form(3, ge=1, le=16),
    tags: str | None = Form(None),  # JSON array string: '["Q3","financial"]'
    metadata: str | None = Form(None),  # JSON object string
    replace: bool = Form(False),
    # Discovery flag (IRP 20261003 D3). Absent means private. Not an MCP tool;
    # changing it later is PUT /library/{doc_id}/shared.
    shared: bool = Form(False),
    # The raw channel: store the original file, run no parser. Only the formats
    # in RAW_FORMATS may take it, and they are exactly the ones no parser here
    # can read (SharedSpecs 20260708 amendment-1 M1).
    store_only: bool = Form(False),
    # How long the caller can wait. The single source of truth is the caller —
    # it is the only side that knows its own timeout, so nothing here has to be
    # kept in sync with it. Omit it to accept however long the parse takes.
    # Declaring one also moves summarization off this call (it is an LLM
    # round-trip that cannot be estimated), so the digest arrives shortly after
    # the response rather than inside it.
    budget_seconds: float | None = Form(None, gt=0),
):
    """Parse uploaded document (PDF/DOCX), return structured result."""
    t_entry = time.monotonic()
    want_summary = _form_flag("generate_summary", generate_summary, True)
    want_tables = _form_flag("extract_tables", extract_tables, True)
    # Who is writing, off the transport — never off the form (IRP 20260908 P1).
    actor = actor_from_headers(request.headers)
    if (
        owner_scoped_discovery_enabled()
        and (id_strategy or "").strip().lower() == "source_filename"
    ):
        raise HTTPException(
            422,
            "id_strategy=source_filename is not available while "
            "MANTISFETCH_OWNER_SCOPED_DISCOVERY is on",
        )

    docs_dir = _get_docs_dir()
    filename = file.filename or "unknown"
    suffix = Path(filename).suffix.lower()
    if store_only:
        # store_only is a parameter and the extension is a fact; they can
        # disagree. A parseable file asking for the raw channel is refused
        # rather than quietly stored, because the two allow-lists not
        # overlapping is what lets a caller decide the channel from the
        # extension alone — and what HarnessServer's terminal state depends on.
        if suffix not in RAW_EXTENSIONS:
            detail = (
                f"{suffix} is a parsed format; drop store_only to ingest it"
                if suffix in SUPPORTED_EXTENSIONS
                else f"store_only accepts {', '.join(sorted(RAW_EXTENSIONS))}, not {suffix or 'a file with no extension'}"
            )
            raise HTTPException(422, detail)
        if not STORE_SOURCE_FILES:
            # Otherwise the request would succeed and store nothing: a document
            # with neither parse products nor an original.
            raise HTTPException(
                422,
                "store_only needs MANTISFETCH_STORE_SOURCE_FILES=true; with source "
                "files off there is nowhere to put the original",
            )
    elif suffix not in SUPPORTED_EXTENSIONS:
        raise HTTPException(422, t("unsupported_format", fmt=suffix))

    # Run cheap form validations before _resolve_doc_id so a 422 doesn't
    # advance the counter (or otherwise reserve an id) for a request that
    # was never going to succeed. Also fails fast before streaming the body.
    parsed_metadata = _parse_metadata_form(metadata)
    requested_content_type = _normalize_content_type(
        content_type or str(parsed_metadata.get("content_type") or "General")
    )
    selected_image_ocr_backend = (image_ocr_backend or "auto").strip().lower()
    if selected_image_ocr_backend not in {"auto", "local", "llm"}:
        raise HTTPException(422, "image_ocr_backend must be one of: auto, local, llm")
    # Validate a client-supplied parse_mode here (422); env/profile defaults are
    # resolved later and a bad one there is a 500 server-config error.
    client_parse_mode = str(parse_mode or parsed_metadata.get("parse_mode") or "").strip().lower()
    if client_parse_mode and client_parse_mode not in {"fast", "accurate", "full"}:
        raise HTTPException(422, "parse_mode must be one of: fast, accurate, full.")

    # Reject explicit-doc_id conflicts before streaming the body — the resolver
    # returns the input verbatim for explicit ids, so the existence check
    # doesn't need d_id. Catching this here means a conflicting upload can't
    # waste disk + `_upload_sem` writing a scratch file just to be 409'd.
    # A just-deleted id is refused here too, ahead of any queue whose wait
    # could end in a budget refusal instead; the lock re-checks it (#345).
    _refuse_deleted_doc_id(doc_id, t_entry)
    will_replace = bool(doc_id and _doc_exists_anywhere(docs_dir, doc_id))
    if will_replace and replace:
        _reject_unowned_replace(docs_dir, str(doc_id), actor)
    if will_replace and not replace:
        raise _doc_id_conflict(docs_dir, str(doc_id), store_only=store_only)
    dedup_status = "replaced" if will_replace else "miss"

    # Stream the upload into a scratch file so the in-memory buffer never
    # grows beyond one chunk; without this, requests queued on the per-doc
    # lock or _parse_sem would each pin MAX_UPLOAD_BYTES until parse ends.
    scratch_path: Path | None = None
    # Place the scratch tempfile on the docs volume rather than the system tmp
    # dir; in container/k8s setups /tmp is often a small tmpfs while docs_dir
    # is the durable mount where the upload would eventually land anyway.
    scratch_dir = docs_dir / ".upload-tmp"
    scratch_dir.mkdir(parents=True, exist_ok=True)
    # The raw channel's ceiling is per-type and far below the parse one, and it
    # is a contract AULO pre-checks against — so it has to bound the stream, not
    # be checked after 200 MiB have landed.
    upload_cap = _raw_max_bytes(suffix) if store_only else MAX_UPLOAD_BYTES
    async with _upload_sem:
        scratch_fd, scratch_path_str = tempfile.mkstemp(
            suffix=suffix, prefix="mantisfetch-upload-", dir=str(scratch_dir)
        )
        scratch_path = Path(scratch_path_str)
        total_size = 0
        upload_ok = False
        try:
            # Wrap the fd in a Python file object so `.write()` handles partial
            # writes internally — raw `os.write` may return short on some
            # filesystems and silently truncate.
            with os.fdopen(scratch_fd, "wb") as dst:
                while True:
                    chunk = await file.read(1024 * 1024)
                    if not chunk:
                        break
                    total_size += len(chunk)
                    if total_size > upload_cap:
                        raise HTTPException(
                            413,
                            f"file too large: {total_size} bytes (max {upload_cap})",
                        )
                    dst.write(chunk)
            upload_ok = True
        finally:
            # The outer try/finally below only catches errors raised after
            # upload completes. Clean up the scratch file here if the upload
            # itself failed (413, read error, etc.) so /tmp doesn't accumulate
            # `mantisfetch-upload-*` files from rejected requests.
            if not upload_ok:
                try:
                    scratch_path.unlink()
                except OSError:
                    pass
                scratch_path = None

    # The bytes are ours now (in scratch_path) and the request's UploadFile is
    # no longer touched, so from here a client disconnect must not discard the
    # work — see _survives_client_disconnect.
    _allow_running_detached()

    scratch_counted = False
    try:
        # Close the multipart spool now rather than at request teardown, minutes
        # away for a parse, so that giving back the admission is true: the bytes
        # it was reserved for are no longer on disk. Inside this try, whose
        # finally owns the scratch file: closing a spool that rolled to disk
        # awaits a thread, and nothing may leave the scratch behind there.
        with contextlib.suppress(Exception):
            await file.close()
        _release_upload_admission()

        # An upload with no bytes is not a document. It parsed to a section
        # titled "Full document" with char_count 0, took a doc_id, and joined
        # the library and every tag index — an entry whose only content is that
        # it has none, and which the caller cannot tell from a real one without
        # opening it. Same judgement /web/capture makes for a page that yields
        # nothing.
        #
        # Size is a property of the upload, known before any parser runs, so
        # this refuses ahead of the doc_id and writes no failure record: a file
        # with nothing in it is a rejected request, not a parse that failed.
        if total_size == 0:
            raise HTTPException(422, f"{filename} is empty (0 bytes); nothing to parse")

        # A queued parse keeps its staged upload on disk for the whole wait, so
        # the queue is bounded by bytes rather than by count — the resource it
        # actually consumes. Refused before the doc_id, like the other checks
        # here, and counted for the request's whole life in the finally below.
        global _scratch_bytes_held
        queue_cap = _parse_queue_max_bytes()
        if _scratch_bytes_held + total_size > queue_cap:
            raise HTTPException(
                429,
                f"parse queue is holding {_scratch_bytes_held} bytes of staged "
                f"uploads, and this {total_size}-byte upload would put it over the "
                f"{queue_cap}-byte limit",
                headers={"Retry-After": "30"},
            )
        _scratch_bytes_held += total_size
        scratch_counted = True

        # Nothing below this point applies to a raw file: no parser to validate
        # for, nothing to estimate, and no slot to wait for.
        if store_only:
            return await _store_only_ingest(
                docs_dir,
                filename=filename,
                suffix=suffix,
                scratch_path=scratch_path,
                total_size=total_size,
                doc_id=doc_id,
                id_strategy=id_strategy,
                requested_content_type=requested_content_type,
                parsed_metadata=parsed_metadata,
                tags=tags,
                replace=replace,
                will_replace=will_replace,
                t_entry=t_entry,
                actor=actor,
                shared=shared,
            )

        # Inside this try: its finally removes the staged upload, so a refusal
        # does not strand up to MAX_UPLOAD_BYTES in .upload-tmp.
        estimate = await _precheck_upload(
            scratch_path,
            filename=filename,
            suffix=suffix,
            budget_seconds=budget_seconds,
            parse_mode=parse_mode,
            metadata=metadata,
            document_profile=document_profile,
            field_ocr_config=field_ocr_config,
            force_ocr=force_ocr,
            ocr_pages=ocr_pages,
            concurrency=concurrency,
            extract_images=extract_images,
            ocr_images=ocr_images,
            max_images=max_images,
            max_ocr_images=max_ocr_images,
        )
        d_id, d_id_lock = await _reserve_doc_id(docs_dir, filename, doc_id, id_strategy)

        # Lock outside _parse_sem so waiters don't burn a parse slot — otherwise
        # unrelated documents get 429'd while one same-id queue drains. Both
        # waits come out of the same budget, or the same queue ceiling.
        async with (
            _doc_id_lock_within(
                d_id_lock, budget_seconds=budget_seconds, t_entry=t_entry, estimate=estimate
            ) as queued_since,
            # Under the lock and before the slot wait: a write that a recorded
            # delete has made stale is told so now, not answered 429 / budget
            # 422 after queueing, which would invite a retry past the grace.
            _unless_deleted(d_id if doc_id else None, t_entry),
            _parse_slot(
                budget_seconds=budget_seconds,
                t_entry=t_entry,
                estimate=estimate,
                queued_since=queued_since,
            ),
        ):
            t0 = time.time()
            # Guard against silent overwrite when the caller pins an explicit
            # Re-check existence inside d_id_lock to close the TOCTOU race
            # between the early check (before upload) and this point: two
            # concurrent same-explicit-id requests both saw the id as free
            # before either had written a manifest, then one acquired the
            # lock and wrote — the second must not silently overwrite.
            if doc_id:
                exists_now = _doc_exists_anywhere(docs_dir, d_id)
                if exists_now and not replace:
                    raise HTTPException(
                        409,
                        f"doc_id '{doc_id}' already exists in the library — read it "
                        f"directly by doc_id (doc_manifest / doc_digest). Pass "
                        f"replace=true only to overwrite.",
                    )
                if exists_now and not will_replace:
                    will_replace = True
                    dedup_status = "replaced"
            if will_replace:
                # Always, not only when the flag flipped just now. The
                # pre-upload check can have passed for a document that was
                # deleted and recreated under the same id while this request
                # waited, and that new document may belong to someone else.
                _reject_unowned_replace(docs_dir, d_id, actor)
                # Preserve the existing doc's content_type so replace=true can't
                # leave orphans in a different category directory. The caller's
                # content_type is silently overridden because they already
                # asked to replace this specific doc.
                existing_content_type = _doc_content_type(docs_dir, doc_id)
                if requested_content_type != existing_content_type:
                    logger.info(
                        "replace=true: overriding requested content_type '%s' with existing '%s' for doc_id %s",
                        requested_content_type, existing_content_type, doc_id,
                    )
                selected_content_type = existing_content_type
                parsed_metadata["content_type"] = selected_content_type
            else:
                selected_content_type = requested_content_type
                parsed_metadata.setdefault("content_type", selected_content_type)
            # Effective parse mode (incl. env fallback) — also drives summary-mode
            # selection, so it must reflect env. A bad *client* parse_mode is
            # already rejected with 422 in the early form validation above.
            # Shared with the cost preflight above — see _resolve_plan_inputs.
            requested_parse_mode, field_ocr_profile, requested_field_ocr_config = (
                _resolve_plan_inputs(
                    parse_mode=parse_mode,
                    document_profile=document_profile,
                    field_ocr_config=field_ocr_config,
                    metadata=parsed_metadata,
                )
            )
            if field_ocr_profile:
                canonical_profile = _DOCUMENT_PROFILE_ALIASES.get(
                    field_ocr_profile, field_ocr_profile
                )
                if canonical_profile != field_ocr_profile:
                    field_ocr_profile = canonical_profile
                    if parsed_metadata.get("document_profile"):
                        parsed_metadata["document_profile"] = canonical_profile
            requested_summary_mode = (
                str(summary_mode or parsed_metadata.get("summary_mode") or "").strip()
                or None
            )
            for key, value in {
                "summary_mode": requested_summary_mode,
                "document_profile": field_ocr_profile,
                "field_ocr_config": requested_field_ocr_config,
                "parse_mode": requested_parse_mode,
                "id_strategy": id_strategy,
                "skip_ocr_pages": skip_ocr_pages,
                "extract_images": str(bool(extract_images)).lower() if extract_images else "",
                "ocr_images": str(bool(ocr_images)).lower() if ocr_images else "",
                "image_ocr_backend": image_ocr_backend if ocr_images else "",
                "max_images": str(max_images) if extract_images else "",
                "max_ocr_images": str(max_ocr_images) if ocr_images else "",
            }.items():
                if value:
                    parsed_metadata.setdefault(key, value)
            max_images = max(0, min(int(max_images), 1000))
            max_ocr_images = max(0, min(int(max_ocr_images), 1000))
            manual_blank_pages_spec = (
                _metadata_page_range_spec(skip_ocr_pages)
                or _metadata_page_range_spec(parsed_metadata.get("skip_ocr_pages"))
                or _metadata_page_range_spec(parsed_metadata.get("blank_pages"))
                or _metadata_page_range_spec(parsed_metadata.get("near_blank_pages"))
                or _metadata_page_range_spec(parsed_metadata.get("manual_blank_pages"))
            )

            profile = _load_document_profile(field_ocr_profile, requested_field_ocr_config)
            summary_mode = _resolve_summary_mode(
                profile=profile,
                parse_mode=requested_parse_mode,
                generate_summary=want_summary,
                requested_mode=requested_summary_mode,
            )
            if budget_seconds is not None and summary_mode == "sync":
                # A declared budget has to mean something. Summarization is an
                # LLM round-trip whose duration cannot be estimated at all, so
                # leaving it inside the call would make "estimate <= budget" a
                # statement about a fraction of the work — the timeout it exists
                # to prevent would still happen. Hand it to the background writer
                # instead: extraction returns inside the budget, the digest lands
                # shortly after (doc_digest reports it as pending until then).
                logger.info(
                    "Deferring summary for %s: the call declared a %.0fs budget",
                    d_id,
                    budget_seconds,
                )
                summary_mode = "defer"
                parsed_metadata.setdefault("summary_deferred_reason", "budget_declared")

            parsed_tags = _parse_tags(tags)

            # Resolved outside the try so the failure recorders below always have
            # a directory to write into — it is a pure path computation.
            doc_storage_dir = _doc_storage_dir(docs_dir, d_id, selected_content_type)
            if will_replace:
                await asyncio.to_thread(_settle_before_replacing, docs_dir, d_id, doc_storage_dir)
            try:
                tmp_dir = doc_storage_dir / ".tmp"
                tmp_dir.mkdir(parents=True, exist_ok=True)
                # Sanitize to a basename: the raw multipart filename is
                # attacker-controlled and must never be joined onto a path
                # (e.g. "../../../etc/x.pdf" would escape the scratch dir).
                tmp_path = tmp_dir / _safe_source_filename(filename)
                shutil.move(str(scratch_path), str(tmp_path))
                scratch_path = None
            except HTTPException as e:
                _record_parse_failure(
                    doc_storage_dir, d_id, "save", str(e.detail),
                    docs_dir=docs_dir, replacing=will_replace,
                )
                raise
            except Exception as e:
                _record_parse_failure(
                    doc_storage_dir, d_id, "save", str(e),
                    docs_dir=docs_dir, replacing=will_replace,
                )
                raise HTTPException(500, t("file_save_failed", err=str(e)))

            # Parse
            try:
                loop = asyncio.get_event_loop()
                parsed = await _parse_by_suffix(
                    tmp_path,
                    suffix,
                    doc_storage_dir=doc_storage_dir,
                    parsed_metadata=parsed_metadata,
                    profile=profile,
                    requested_parse_mode=requested_parse_mode,
                    field_ocr_profile=field_ocr_profile,
                    requested_field_ocr_config=requested_field_ocr_config,
                    manual_blank_pages_spec=manual_blank_pages_spec,
                    force_ocr=force_ocr,
                    ocr_pages=ocr_pages,
                    extract_tables=want_tables,
                    max_tables_per_page=max_tables_per_page,
                    concurrency=concurrency,
                    extract_images=extract_images,
                    ocr_images=ocr_images,
                    max_images=max_images,
                    max_ocr_images=max_ocr_images,
                    selected_image_ocr_backend=selected_image_ocr_backend,
                )
                # Persist the source while tmp_path still exists; the finally
                # below removes tmp_dir, and we no longer hold the bytes in
                # memory after the streaming upload. A replacement moves the
                # source it is about to overwrite aside first, so a failure
                # further down can put the whole document back (#212).
                if STORE_SOURCE_FILES and will_replace:
                    await loop.run_in_executor(
                        None, _stash_source_locked, docs_dir, d_id, doc_storage_dir
                    )
                source_record = (
                    await loop.run_in_executor(
                        None, _persist_source_file, doc_storage_dir, filename, tmp_path
                    )
                    if STORE_SOURCE_FILES else {}
                )
            except HTTPException as e:
                _record_parse_failure(
                    doc_storage_dir, d_id, "parse", str(e.detail),
                    docs_dir=docs_dir, replacing=will_replace,
                )
                raise
            except Exception as e:
                _record_parse_failure(
                    doc_storage_dir, d_id, "parse", str(e),
                    docs_dir=docs_dir, replacing=will_replace,
                )
                # 500 says the server broke. For a file that is not the format
                # its extension claims — 68 bytes of binary named .pdf — nothing
                # broke: the request is well-formed and the document is not
                # readable, which is 422, the same answer /web/capture gives a
                # dead URL. Getting this wrong costs a caller a retry loop
                # against a file that will never parse.
                #
                # Only the unambiguous cases are remapped. A missing
                # LibreOffice, an OOM or a bug in a parser is a server fault and
                # stays 500 — a blanket remap would tell every caller their file
                # was bad whenever this service was.
                status = 422 if _is_unreadable_document(e) else 500
                raise HTTPException(status, t("parse_failed", err=str(e)))
            finally:
                # Cleanup temp file
                try:
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                except Exception:
                    pass

            parsed.filename = filename
            parsed.file_type = suffix.lstrip(".")
            if suffix in {".doc", ".ppt"}:
                parsed.metadata["converted_to"] = "docx" if suffix == ".doc" else "pptx"
            parsed_locale = _parsed_document_locale(parsed)

            # Summarize + write
            digest = _summary_placeholder_text("pending", locale=parsed_locale)
            try:
                if summary_mode == "sync":
                    _set_summary_metadata(parsed, mode="sync", status="running")
                    digest_text, brief_text, _ = await loop.run_in_executor(
                        None, lambda: generate_summaries(parsed, concurrency=concurrency)
                    )
                    digest = digest_text
                    _set_summary_metadata(parsed, mode="sync", status="completed")
                    await loop.run_in_executor(
                        None,
                        lambda: write_output(
                            d_id,
                            parsed,
                            digest_text,
                            brief_text,
                            docs_dir,
                            tags=parsed_tags,
                            source="upload",
                            original_path=str(filename),
                            metadata=parsed_metadata,
                            source_record=source_record,
                            content_type=selected_content_type,
                            actor=actor,
                            shared=shared,
                        ),
                    )
                else:
                    status = "disabled" if summary_mode == "off" else "pending"
                    _set_summary_metadata(parsed, mode=summary_mode, status=status)
                    await loop.run_in_executor(
                        None,
                        lambda: write_output_extract_only(
                            d_id,
                            parsed,
                            docs_dir,
                            tags=parsed_tags,
                            source="upload",
                            metadata=parsed_metadata,
                            source_record=source_record,
                            content_type=selected_content_type,
                            actor=actor,
                            shared=shared,
                        ),
                    )
                    if summary_mode == "defer":
                        # Before the worker exists: it rewrites this document,
                        # and a stash still here would read as its own — a
                        # summary rewrite that then died would put the
                        # previous upload's source back under this one.
                        await loop.run_in_executor(
                            None, _discard_stashed_source_locked, docs_dir, d_id, doc_storage_dir
                        )
                        worker = threading.Thread(
                            target=_generate_deferred_summary,
                            args=(
                                d_id,
                                parsed,
                                docs_dir,
                                concurrency,
                                parsed_tags,
                                parsed_metadata,
                                source_record,
                                selected_content_type,
                            ),
                            daemon=True,
                        )
                        worker.start()
                        logger.info("Deferred summary scheduled: %s", d_id)
            except Exception as e:
                _record_parse_failure(
                    doc_storage_dir, d_id, "write", str(e),
                    docs_dir=docs_dir, replacing=will_replace,
                )
                raise HTTPException(500, t("write_failed", err=str(e)))

            # This doc_id parsed successfully now, so any marker a previous
            # attempt left behind is stale and would keep reporting "failed",
            # and the source this replacement set aside is no longer needed.
            _clear_parse_failure(doc_storage_dir)
            _discard_stashed_source(doc_storage_dir)

            elapsed = round(time.time() - t0, 2)
            return ParseResponse(
                doc_id=d_id,
                filename=parsed.filename,
                file_type=parsed.file_type,
                total_pages=parsed.total_pages,
                section_count=len(parsed.sections),
                table_count=parsed.table_count,
                image_count=len(parsed.images),
                ocr_page_count=parsed.ocr_page_count,
                ocr_failed_page_count=len(parsed.ocr_failed_pages),
                ocr_failed_pages=list(parsed.ocr_failed_pages),
                digest=digest[:300],
                manifest_path=f"docs/{_doc_storage_rel_path(d_id, selected_content_type)}/manifest.json",
                processing_time_sec=elapsed,
                source_ref=source_record.get("ref"),
                content_type=selected_content_type,
                storage_path=_doc_storage_rel_path(d_id, selected_content_type),
                dedup=dedup_status,
            )
    finally:
        if scratch_counted:
            _scratch_bytes_held -= total_size
        if scratch_path is not None and scratch_path.exists():
            try:
                scratch_path.unlink()
            except OSError:
                pass


# ---- Library query endpoints ----


@app.get("/library/search", response_model=SearchResponse)
async def library_search(
    request: Request,
    q: str | None = None,
    tags: str | None = None,
    file_type: str | None = None,
    content_type: str | None = None,
    limit: int = 20,
):
    """Search document library."""
    limit = max(1, min(limit, SEARCH_LIMIT_MAX))  # clamp: negative dropped results
    docs_dir = _get_docs_dir()
    metadata_filters = _metadata_filters_from_request(request)
    documents = _visible_documents(
        _filter_documents(
            _load_doc_index(docs_dir),
            file_type=file_type,
            content_type=content_type,
            tags=tags,
            metadata_filters=metadata_filters,
        ),
        actor_from_headers(request.headers),
    )

    if q:
        q_lower = q.lower()
        scored = []
        for d in documents:
            score = 0.0
            if q_lower in (d.get("filename") or "").lower():
                score += 2.0
            if q_lower in (d.get("digest") or "").lower():
                score += 1.0
            if q_lower in (d.get("source_filename") or "").lower():
                score += 1.0
            for tag in d.get("tags") or []:
                if q_lower in tag.lower():
                    score += 1.5
            for val in (d.get("metadata") or {}).values():
                if isinstance(val, list):
                    if any(q_lower in str(item).lower() for item in val):
                        score += 1.0
                elif q_lower in str(val).lower():
                    score += 1.0
            if score > 0:
                scored.append((d, score))
        scored.sort(key=lambda x: x[1], reverse=True)
        total = len(scored)  # true match count, before the page limit
        documents = [d for d, _ in scored[:limit]]
        scores = {d.get("id"): s for d, s in scored[:limit]}
    else:
        total = len(documents)
        documents = documents[:limit]
        scores = {}

    hint: str | None = None
    if q and total == 0:
        # This endpoint reads filenames, digests, tags and metadata — never the
        # body. A term that appears only in the text returns zero here, which
        # reads exactly like "not in the library" and is the wrong conclusion.
        hint = (
            "no metadata match; this endpoint does not read document bodies — "
            "try /library/search_text (doc_search_text) for a word that appears "
            "only in the text"
        )

    results = [
        SearchResult(
            doc_id=d.get("id", ""),
            filename=d.get("filename", ""),
            file_type=d.get("file_type", ""),
            kind=d.get("kind") or "parsed",
            content_type=d.get("content_type", "General"),
            storage_path=d.get("storage_path"),
            digest=d.get("digest", ""),
            tags=d.get("tags", []),
            source=d.get("source", "upload"),
            created_at=d.get("created_at"),
            score=scores.get(d.get("id"), 1.0),
            **_ownership_kwargs(d),
            metadata=d.get("metadata") or {},
            source_ref=d.get("source_ref") or None,
            source_filename=d.get("source_filename") or None,
            source_available=bool(d.get("source_available")),
            summary_mode=d.get("summary_mode") or None,
            summary_status=d.get("summary_status") or None,
            summary_error_code=d.get("summary_error_code") or None,
            body_chars=d.get("body_chars"),
            table_chars=d.get("table_chars"),
        )
        for d in documents
    ]
    return SearchResponse(results=results, total=total, hint=hint)


@app.get("/library/search_text", response_model=SearchResponse)
async def library_search_text(
    request: Request,
    q: str,
    tags: str | None = None,
    file_type: str | None = None,
    content_type: str | None = None,
    doc_id: str | None = None,
    limit: int = 20,
    scope: str = "all",
):
    """Search full text and/or section text with snippets and page hints."""
    limit = max(1, min(limit, SEARCH_LIMIT_MAX))  # clamp: negative dropped results
    query = q.strip()
    if not query:
        raise HTTPException(422, "q is required")
    if doc_id:
        _validate_doc_id(doc_id)
    if scope not in SEARCH_TEXT_SCOPES:
        raise HTTPException(422, "scope must be one of: " + ", ".join(SEARCH_TEXT_SCOPES))

    docs_dir = _get_docs_dir()
    metadata_filters = _metadata_filters_from_request(request)
    documents = _filter_documents(
        _load_doc_index(docs_dir),
        file_type=file_type,
        content_type=content_type,
        tags=tags,
        metadata_filters=metadata_filters,
    )
    # A named doc_id is a by-id read: the caller already has the number, and
    # advisors have no human identity. Library-wide search is the filtered one.
    if not doc_id:
        documents = _visible_documents(documents, actor_from_headers(request.headers))
    if doc_id:
        documents = [d for d in documents if d.get("id") == doc_id]
        if not documents:
            fallback_doc = _doc_entry_from_manifest(docs_dir, doc_id)
            if fallback_doc:
                documents = _filter_documents(
                    [fallback_doc],
                    file_type=file_type,
                    content_type=content_type,
                    tags=tags,
                    metadata_filters=metadata_filters,
                )

    q_lower = query.lower()

    def _search_sync() -> SearchResponse:
        results: list[SearchResult] = []
        from mantisfetch_common.search_cache import read_full_lower, read_sections_lower

        # Note: FTS is populated as an optimization side-channel but is not yet
        # used as an exclusive shortlist (web captures / pre-FTS docs may lack
        # rows). Full scan still runs; B2 lowercase cache keeps it cheap.
        skipped = 0
        for d in documents:
            current_doc_id = d.get("id", "")
            if not isinstance(current_doc_id, str) or not _DOC_ID_RE.match(current_doc_id):
                continue
            try:
                # `d` is this document's index row, already in hand from the
                # scan above. Without it every iteration reloaded and decoded
                # the entire index to find the row it was standing on.
                doc_dir = _resolve_doc_dir(docs_dir, current_doc_id, entry=d)
            except HTTPException:
                continue
            manifest_path = doc_dir / "manifest.json"
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception:
                continue

            # One unreadable document must not fail the whole scan. This walks
            # every document in the library and reads files off disk: an
            # undecodable section, a permission error or a manifest whose shape
            # surprises the response model would otherwise turn a search into a
            # 500 with no partial results and no indication of which document
            # caused it. The doc_id is logged so the next person has somewhere
            # to look.
            hits_before = len(results)
            try:

                if scope in {"all", "full"}:
                    full_path = doc_dir / "full.md"
                    if full_path.exists():
                        # B2: prefer pre-lowercased cache; fall back to live full.md.
                        full_lower = read_full_lower(doc_dir)
                        full_text: str | None = None
                        if full_lower is None:
                            full_text = full_path.read_text(encoding="utf-8")
                            full_lower = full_text.lower()
                        if q_lower in full_lower:
                            if full_text is None:
                                full_text = full_path.read_text(encoding="utf-8")
                            results.append(
                                SearchResult(
                                    doc_id=current_doc_id,
                                    filename=d.get("filename", ""),
                                    file_type=d.get("file_type", ""),
                                    content_type=d.get("content_type", "General"),
                                    storage_path=d.get("storage_path"),
                                    digest=d.get("digest", ""),
                                    tags=d.get("tags", []),
                                    source=d.get("source", "upload"),
                                    created_at=d.get("created_at"),
                                    **_ownership_kwargs(d),
                                    score=_search_score((True, 1.0)),
                                    metadata=d.get("metadata") or {},
                                    source_ref=d.get("source_ref") or None,
                                    source_filename=d.get("source_filename") or None,
                                    source_available=bool(d.get("source_available")),
                                    summary_mode=d.get("summary_mode") or None,
                                    summary_status=d.get("summary_status") or None,
                                    summary_error_code=d.get("summary_error_code") or None,
                                    body_chars=d.get("body_chars"),
                                    table_chars=d.get("table_chars"),
                                    snippet=_make_snippet(full_text, query),
                                )
                            )

                if scope in {"all", "section"}:
                    cached_sections = read_sections_lower(doc_dir)
                    if cached_sections is not None:
                        for sec in cached_sections:
                            title = sec.get("title") or ""
                            title_hit = q_lower in (sec.get("title_lower") or title.lower())
                            text_hit = q_lower in (sec.get("text_lower") or "")
                            if not (title_hit or text_hit):
                                continue
                            # Snippet from original section file when possible.
                            section_text = title
                            rel_path = sec.get("file")
                            if text_hit and rel_path:
                                section_path = _resolve_manifest_section_path(doc_dir, rel_path)
                                if section_path and section_path.exists():
                                    section_text = section_path.read_text(encoding="utf-8")
                            page_start = sec.get("page_start")
                            page_end = sec.get("page_end")
                            if page_start is None and page_end is None:
                                page_start, page_end = _page_bounds(sec.get("page_range"))
                            results.append(
                                SearchResult(
                                    doc_id=current_doc_id,
                                    filename=d.get("filename", ""),
                                    file_type=d.get("file_type", ""),
                                    content_type=d.get("content_type", "General"),
                                    storage_path=d.get("storage_path"),
                                    digest=d.get("digest", ""),
                                    tags=d.get("tags", []),
                                    source=d.get("source", "upload"),
                                    created_at=d.get("created_at"),
                                    **_ownership_kwargs(d),
                                    score=_search_score((title_hit, 2.0), (text_hit, 1.5)),
                                    metadata=d.get("metadata") or {},
                                    source_ref=d.get("source_ref") or None,
                                    source_filename=d.get("source_filename") or None,
                                    source_available=bool(d.get("source_available")),
                                    summary_mode=d.get("summary_mode") or None,
                                    summary_status=d.get("summary_status") or None,
                                    summary_error_code=d.get("summary_error_code") or None,
                                    body_chars=d.get("body_chars"),
                                    table_chars=d.get("table_chars"),
                                    sid=sec.get("sid"),
                                    section_title=title,
                                    page_range=sec.get("page_range"),
                                    page_start=page_start,
                                    page_end=page_end,
                                    snippet=_make_snippet(
                                        section_text if text_hit else title, query
                                    ),
                                )
                            )
                    else:
                        for sec in manifest.get("sections", []):
                            rel_path = sec.get("file")
                            if not rel_path:
                                continue
                            section_path = _resolve_manifest_section_path(doc_dir, rel_path)
                            if not section_path:
                                continue
                            if not section_path.exists():
                                continue
                            section_text = section_path.read_text(encoding="utf-8")
                            # `or ""`, not a get() default: the key is present
                            # and holds null in manifests written before the
                            # capture side stopped emitting it, and get() returns
                            # the stored None rather than the default. That is
                            # the AttributeError that took down whole-library
                            # searches — one such document 500'd the query for
                            # every other.
                            title = sec.get("title") or ""
                            title_hit = q_lower in title.lower()
                            text_hit = q_lower in section_text.lower()
                            if not (title_hit or text_hit):
                                continue
                            page_start = sec.get("page_start")
                            page_end = sec.get("page_end")
                            if page_start is None and page_end is None:
                                page_start, page_end = _page_bounds(sec.get("page_range"))
                            results.append(
                                SearchResult(
                                    doc_id=current_doc_id,
                                    filename=d.get("filename", ""),
                                    file_type=d.get("file_type", ""),
                                    content_type=d.get("content_type", "General"),
                                    storage_path=d.get("storage_path"),
                                    digest=d.get("digest", ""),
                                    tags=d.get("tags", []),
                                    source=d.get("source", "upload"),
                                    created_at=d.get("created_at"),
                                    **_ownership_kwargs(d),
                                    score=_search_score((title_hit, 2.0), (text_hit, 1.5)),
                                    metadata=d.get("metadata") or {},
                                    source_ref=d.get("source_ref") or None,
                                    source_filename=d.get("source_filename") or None,
                                    source_available=bool(d.get("source_available")),
                                    summary_mode=d.get("summary_mode") or None,
                                    summary_status=d.get("summary_status") or None,
                                    summary_error_code=d.get("summary_error_code") or None,
                                    body_chars=d.get("body_chars"),
                                    table_chars=d.get("table_chars"),
                                    sid=sec.get("sid"),
                                    section_title=title,
                                    page_range=sec.get("page_range"),
                                    page_start=page_start,
                                    page_end=page_end,
                                    snippet=_make_snippet(
                                        section_text if text_hit else title, query
                                    ),
                                )
                            )
            except Exception as exc:  # noqa: BLE001 - one document, not the query
                # Only a document that contributed nothing counts as skipped. A
                # full.md hit already appended before the section scan threw is
                # still in the results, and reporting it as skipped would tell
                # the caller to distrust an answer they did get.
                if len(results) == hits_before:
                    skipped += 1
                logger.warning(
                    "search_text degraded on %s: %s: %s",
                    current_doc_id, type(exc).__name__, exc,
                )

        results.sort(key=lambda item: item.score, reverse=True)
        total = len(results)
        return SearchResponse(results=results[:limit], total=total, skipped=skipped)

    return await asyncio.to_thread(_search_sync)


@app.get("/library/{doc_id}/manifest")
async def get_manifest(doc_id: str):
    """Get document manifest."""
    _validate_doc_id(doc_id)
    p = _resolve_doc_dir(_get_docs_dir(), doc_id) / "manifest.json"
    if not p.exists():
        raise HTTPException(404, t("doc_not_found", doc_id=doc_id))
    return json.loads(p.read_text(encoding="utf-8"))


class SharedUpdate(BaseModel):
    shared: bool


@app.put("/library/{doc_id}/shared")
async def update_document_shared(doc_id: str, body: SharedUpdate, request: Request):
    """Set whether discovery treats this document as shared.

    Only the recorded ``created_by`` may change it (IRP 20261003 D3). An
    empty owner is 403. Not registered as an MCP tool. The switch does not
    have to be on: this only records the flag.
    """
    _validate_doc_id(doc_id)
    actor = actor_from_headers(request.headers)
    docs_dir = _get_docs_dir()

    def _apply() -> dict[str, Any]:
        with _document_writer_lock(docs_dir, doc_id):
            doc_dir = _resolve_doc_dir(docs_dir, doc_id)
            manifest_path = doc_dir / "manifest.json"
            if not manifest_path.exists():
                raise HTTPException(404, t("doc_not_found", doc_id=doc_id))
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise HTTPException(404, t("doc_not_found", doc_id=doc_id)) from exc
            if not isinstance(manifest, dict):
                raise HTTPException(404, t("doc_not_found", doc_id=doc_id))
            created_by, created_via = _read_manifest_actor(doc_dir)
            caller = actor[0] if actor else None
            if (
                not isinstance(caller, str)
                or not isinstance(created_by, str)
                or caller != created_by
            ):
                raise HTTPException(403, "only the document owner can change sharing")
            previous = manifest_path.read_bytes()
            manifest["shared"] = body.shared
            _write_json(manifest_path, manifest)
            try:
                updated = _patch_doc_index(
                    docs_dir,
                    doc_id,
                    shared=body.shared,
                    created_by=created_by,
                    created_via=created_via,
                )
                if not updated:
                    raise OSError(f"no index row for {doc_id}")
            except Exception:
                # A summary rewrite reads shared from the manifest. Leaving
                # the file ahead of the index would publish a share the
                # index update did not commit.
                manifest_path.write_bytes(previous)
                raise
        return {"doc_id": doc_id, "shared": body.shared}

    return await asyncio.to_thread(_apply)


@app.get("/library/{doc_id}/sidecars")
async def discover_sidecars(doc_id: str):
    """Discover optional sidecars without returning large geometry payloads."""
    _validate_doc_id(doc_id)
    doc_dir = _resolve_doc_dir(_get_docs_dir(), doc_id)
    manifest_path = doc_dir / "manifest.json"
    if not manifest_path.exists():
        raise HTTPException(404, t("doc_not_found", doc_id=doc_id))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    layout = manifest.get("layout") if isinstance(manifest.get("layout"), dict) else {}
    sidecar_path = doc_dir / OCR_BLOCKS_SIDECAR_PATH
    layout_summary = {
        "available": sidecar_path.exists(),
        "path": OCR_BLOCKS_SIDECAR_PATH if sidecar_path.exists() else "",
        "coordinate_system": layout.get("coordinate_system") or OCR_BLOCKS_COORDINATE_SYSTEM,
        "version": int(layout.get("version") or OCR_BLOCKS_SIDECAR_VERSION),
        "pages_endpoint": f"/library/{doc_id}/layout/pages" if sidecar_path.exists() else "",
        "page_endpoint_template": f"/library/{doc_id}/layout/page/{{page}}" if sidecar_path.exists() else "",
    }
    if sidecar_path.exists():
        sidecar = _load_ocr_sidecar_payload(doc_dir, doc_id)
        page_summaries = _sidecar_page_summaries(sidecar)
        layout_summary["page_count"] = len(page_summaries)
        layout_summary["block_count"] = sum(page["block_count"] for page in page_summaries)
    else:
        layout_summary["page_count"] = 0
        layout_summary["block_count"] = 0

    tables = _load_tables_sidecar(doc_dir)
    table_summaries = [
        {
            "table_id": str(table.get("table_id") or ""),
            "page": table.get("page"),
            "row_count": table.get("row_count"),
            "column_count": table.get("column_count"),
            "source": table.get("source"),
            "file": table.get("file"),
            "json_file": table.get("json_file") or "",
            "bbox_available": bool(table.get("bbox")),
        }
        for table in tables
    ]
    return {
        "doc_id": doc_id,
        "layout": layout_summary,
        "tables": {
            "available": bool(tables),
            "path": "tables.json" if tables else "",
            "count": len(tables),
            "items": table_summaries,
            "json_endpoint_template": f"/library/{doc_id}/table/{{table_id}}/json",
        },
    }


@app.get("/library/{doc_id}/layout/pages")
async def list_layout_pages(doc_id: str):
    """List OCR layout pages and block counts without returning block geometry."""
    _validate_doc_id(doc_id)
    doc_dir = _resolve_doc_dir(_get_docs_dir(), doc_id)
    if not (doc_dir / "manifest.json").exists():
        raise HTTPException(404, t("doc_not_found", doc_id=doc_id))
    sidecar = _load_ocr_sidecar_payload(doc_dir, doc_id)
    return {
        "doc_id": doc_id,
        "coordinate_system": sidecar.get("coordinate_system") or OCR_BLOCKS_COORDINATE_SYSTEM,
        "version": int(sidecar.get("version") or OCR_BLOCKS_SIDECAR_VERSION),
        "pages": _sidecar_page_summaries(sidecar),
    }


@app.get("/library/{doc_id}/layout/page/{page_num}")
async def get_layout_page(doc_id: str, page_num: int):
    """Read OCR geometry for one page only."""
    _validate_doc_id(doc_id)
    if page_num < 1:
        raise HTTPException(422, "page_num must be a 1-based positive integer")
    doc_dir = _resolve_doc_dir(_get_docs_dir(), doc_id)
    if not (doc_dir / "manifest.json").exists():
        raise HTTPException(404, t("doc_not_found", doc_id=doc_id))
    sidecar = _load_ocr_sidecar_payload(doc_dir, doc_id)
    for page in sidecar.get("pages") or []:
        if isinstance(page, dict) and int(page.get("page") or 0) == page_num:
            return {
                "doc_id": doc_id,
                "coordinate_system": sidecar.get("coordinate_system") or OCR_BLOCKS_COORDINATE_SYSTEM,
                "version": int(sidecar.get("version") or OCR_BLOCKS_SIDECAR_VERSION),
                "page": page,
            }
    raise HTTPException(404, f"layout page not found: {page_num}")


@app.post("/library/{doc_id}/search_sections", response_model=SearchResponse)
async def search_sections(doc_id: str, request: SectionSearchRequest):
    """Search within one document's section files and return sid/page provenance."""
    query = request.q.strip()
    if not query:
        raise HTTPException(422, "q is required")

    docs_dir = _get_docs_dir()
    manifest, records = _load_section_records(docs_dir, doc_id)
    needle = query if request.case_sensitive else query.lower()
    results: list[SearchResult] = []
    for record in records:
        title = str(record.get("title") or "")
        text = str(record.get("text") or "")
        title_haystack = title if request.case_sensitive else title.lower()
        text_haystack = text if request.case_sensitive else text.lower()
        title_hit = needle in title_haystack
        text_hit = needle in text_haystack
        if not (title_hit or text_hit):
            continue
        results.append(
            SearchResult(
                doc_id=doc_id,
                filename=str(manifest.get("filename") or ""),
                file_type=str(manifest.get("file_type") or ""),
                content_type=str(manifest.get("content_type") or "General"),
                storage_path=manifest.get("storage_path") if isinstance(manifest.get("storage_path"), str) else None,
                digest="",
                tags=[],
                source=str(manifest.get("source") or "upload"),
                score=_search_score((title_hit, 2.0), (text_hit, 1.5)),
                metadata=manifest.get("metadata") if isinstance(manifest.get("metadata"), dict) else {},
                source_ref=(manifest.get("source_file") or {}).get("ref") if isinstance(manifest.get("source_file"), dict) else None,
                source_filename=(manifest.get("source_file") or {}).get("filename") if isinstance(manifest.get("source_file"), dict) else None,
                source_available=bool((manifest.get("source_file") or {}).get("ref")) if isinstance(manifest.get("source_file"), dict) else False,
                sid=record.get("sid"),
                section_title=title,
                page_range=record.get("page_range"),
                page_start=record.get("page_start"),
                page_end=record.get("page_end"),
                snippet=_make_snippet(text if text_hit else title, query),
                content=text if request.include_content else None,
            )
        )
    results.sort(key=lambda item: item.score, reverse=True)
    total = len(results)
    return SearchResponse(results=results[: request.limit], total=total)


@app.post("/library/{doc_id}/chunks")
async def chunk_document(doc_id: str, request: ChunkRequest):
    """Build generic section-boundary chunks for downstream skills."""
    docs_dir = _get_docs_dir()
    _, records = _load_section_records(docs_dir, doc_id)
    chunks = _chunk_sections(doc_id, records, request)
    return {
        "doc_id": doc_id,
        "chunk_count": len(chunks),
        "chunks": chunks,
        "config": request.model_dump() if hasattr(request, "model_dump") else request.dict(),
    }


@app.get("/library/{doc_id}/summary")
async def get_summary_status(doc_id: str):
    _validate_doc_id(doc_id)
    manifest_path = _resolve_doc_dir(_get_docs_dir(), doc_id) / "manifest.json"
    if not manifest_path.exists():
        raise HTTPException(404, t("doc_not_found", doc_id=doc_id))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    parse_metadata = (
        manifest.get("parse_metadata") if isinstance(manifest.get("parse_metadata"), dict) else {}
    )
    summary = (
        parse_metadata.get("summary") if isinstance(parse_metadata.get("summary"), dict) else {}
    )
    return {
        "doc_id": doc_id,
        # A raw document has no summary and never will; without this the empty
        # object reads as "not generated yet" and invites a POST.
        "kind": manifest.get("kind") or "parsed",
        "summary": summary,
        "paths": manifest.get("paths") or {},
    }


@app.post("/library/{doc_id}/summary")
async def retry_summary(doc_id: str, concurrency: int = 3, force: bool = False):
    _validate_doc_id(doc_id)
    docs_dir = _get_docs_dir()
    # Serialize on the per-doc_id lock (the same registry /parse uses) so the
    # load → status check → placeholder write is atomic w.r.t. a concurrent
    # parse/retry of the same doc — otherwise two callers both pass the
    # "running" check and double-schedule, or clobber each other's output.
    async with _optional_doc_id_lock(doc_id):
        parsed, metadata, source_record = _load_parsed_document_from_storage(docs_dir, doc_id)
        # A web capture must not be reconstructed and rewritten here. This path
        # ends in write_output_extract_only(source="upload"), which would rewrite
        # full.md, copy the capture's table markdown into sections/, and relabel
        # the document as an upload. /web/capture owns its own deferred-summary
        # path (summary_mode="defer"); re-running an upload's retry over a capture
        # was never meaningful, it merely used to fail loudly for captures that
        # had tables, because their manifest entries pointed at tables/ and the
        # section resolver rejected those. Now that the resolver accepts tables/,
        # the loud failure would have become a silent destructive rewrite.
        if parsed.file_type == "web_capture":
            raise HTTPException(
                409,
                f"{doc_id} is a web capture; re-run /web/capture with "
                'summary_mode="defer" instead of retrying an upload summary',
            )
        # Same class of destructive rewrite, one channel further along. A raw
        # document reconstructs as a parsed one with no sections, and this path
        # would write digest/brief/full over it and re-index it without its
        # kind — turning "the original file is all there is" into a document
        # that claims to be parsed and has nothing in it. Reachable by an agent
        # doing the obvious thing: digest 404s, so ask for a summary.
        if _doc_kind(docs_dir, doc_id) == "raw":
            raise HTTPException(
                409,
                f"{doc_id} is a raw document — it was stored, not parsed, so "
                f"there is nothing to summarize. Read it with "
                f"GET /library/{doc_id}/source",
            )
        tags = _load_doc_tags(docs_dir, doc_id)
        content_type = _doc_content_type(docs_dir, doc_id)

        summary_meta = parsed.metadata.get("summary") if isinstance(parsed.metadata, dict) else {}
        current_status = summary_meta.get("status") if isinstance(summary_meta, dict) else None
        attempts = _current_summary_attempts(parsed)
        if current_status == "running" and not force:
            raise HTTPException(409, f"summary already running for {doc_id}")
        if attempts >= DEFERRED_SUMMARY_MAX_ATTEMPTS and not force:
            raise HTTPException(409, f"summary attempt limit reached for {doc_id}")

        # Claim the slot by marking running *under the lock* before starting the
        # worker. A concurrent retry then sees "running" and 409s, closing the
        # double-schedule window — without rejecting the legit "pending" state a
        # parse leaves behind (which must stay retryable).
        _set_summary_metadata(parsed, mode="defer", status="running", attempts=attempts)
        # preserve_extracted: parsed was reconstructed from storage and has no
        # tables/images/ocr_blocks, so regenerating would wipe them — keep the
        # existing on-disk artifacts (both here and in the worker's writes).
        write_output_extract_only(
            doc_id,
            parsed,
            docs_dir,
            tags=tags,
            source="upload",
            metadata=metadata,
            source_record=source_record,
            content_type=content_type,
            preserve_extracted=True,
            summary_placeholder=_summary_placeholder_text(
                "running", locale=_parsed_document_locale(parsed)
            ),
        )
        worker = threading.Thread(
            target=_generate_deferred_summary,
            args=(
                doc_id,
                parsed,
                docs_dir,
                concurrency,
                tags,
                metadata,
                source_record,
                content_type,
            ),
            kwargs={"preserve_extracted": True},
            daemon=True,
        )
        worker.start()
    logger.info("Deferred summary retry scheduled: %s", doc_id)
    return {
        "doc_id": doc_id,
        "scheduled": True,
        "summary": parsed.metadata.get("summary"),
        "limits": {
            "max_attempts": DEFERRED_SUMMARY_MAX_ATTEMPTS,
            "timeout_sec": DEFERRED_SUMMARY_TIMEOUT_SEC,
            "max_concurrent": DEFERRED_SUMMARY_MAX_CONCURRENT,
        },
    }


@app.get("/library/{doc_id}/digest")
async def get_digest(doc_id: str):
    """Get document digest (lowest token cost)."""
    _validate_doc_id(doc_id)
    docs_dir = _get_docs_dir()
    p = _resolve_doc_dir(docs_dir, doc_id) / "digest.md"
    if not p.exists():
        if _doc_kind(docs_dir, doc_id) == "raw":
            raise _raw_document_refusal(doc_id, "digest")
        raise HTTPException(404, t("digest_not_found", doc_id=doc_id))
    return {"doc_id": doc_id, "content": p.read_text(encoding="utf-8")}


@app.get("/library/{doc_id}/brief")
async def get_brief(doc_id: str):
    """Get document brief (medium token cost)."""
    _validate_doc_id(doc_id)
    docs_dir = _get_docs_dir()
    p = _resolve_doc_dir(docs_dir, doc_id) / "brief.md"
    if not p.exists():
        if _doc_kind(docs_dir, doc_id) == "raw":
            raise _raw_document_refusal(doc_id, "brief")
        raise HTTPException(404, t("brief_not_found", doc_id=doc_id))
    return {"doc_id": doc_id, "content": p.read_text(encoding="utf-8")}


@app.get("/library/{doc_id}/full")
async def get_full(doc_id: str):
    """Get full document text (high token cost, use sparingly)."""
    _validate_doc_id(doc_id)
    docs_dir = _get_docs_dir()
    p = _resolve_doc_dir(docs_dir, doc_id) / "full.md"
    if not p.exists():
        if _doc_kind(docs_dir, doc_id) == "raw":
            raise _raw_document_refusal(doc_id, "full text")
        raise HTTPException(404, t("full_not_found", doc_id=doc_id))
    return {"doc_id": doc_id, "content": p.read_text(encoding="utf-8")}


def _manifest_provenance_for(docs_dir: Path, doc_id: str) -> dict[str, Any]:
    """The document's recorded provenance, or ``{}`` when there is none to read."""
    try:
        doc_dir = _resolve_doc_dir(docs_dir, doc_id)
        manifest = json.loads((doc_dir / "manifest.json").read_text(encoding="utf-8"))
    except (HTTPException, OSError, ValueError):
        return {}
    provenance = manifest.get("provenance") if isinstance(manifest, dict) else None
    return provenance if isinstance(provenance, dict) else {}


def _created_before(provenance: dict[str, Any], cutoff: datetime) -> bool:
    """Whether the document, as it is on disk right now, is older than ``cutoff``.

    Undatable means no: a missing or unparseable created_at is a reason to keep.
    """
    raw = provenance.get("created_at")
    if not raw:
        return False
    try:
        created = datetime.strptime(str(raw), _MANIFEST_TIME_FORMAT).replace(tzinfo=UTC)
    except ValueError:
        return False
    return created < cutoff


# A confirmed DELETE has to stay confirmed (#345). A /parse that pinned the
# same doc_id and was already on its way — upload streaming, queued, or read
# by the MCP server from a staging file the caller had not removed yet — used
# to take the lock after the delete and create the document again. So a REST
# delete records when it happened, even one that found nothing to delete, and a
# write for that doc_id that arrived before it, or within the grace after it,
# is refused. The grace covers what the arrival time cannot see: the time
# before it, spent receiving the body, and the caller's own cleanup after the
# delete. In memory, because a restart ends every in-flight parse anyway.
_DELETE_GRACE_SECONDS = 60.0
# Far longer than anything can sit between arriving and taking the lock.
_DELETE_RECORD_SECONDS = 24 * 3600.0
_deleted_at: dict[str, float] = {}


def _record_delete(doc_id: str) -> None:
    """Remember that ``doc_id`` was deleted now. Call under its per-doc lock."""
    now = time.monotonic()
    for stale in [k for k, at in _deleted_at.items() if now - at > _DELETE_RECORD_SECONDS]:
        del _deleted_at[stale]
    _deleted_at[doc_id] = now


def _refuse_deleted_doc_id(doc_id: str | None, t_entry: float) -> None:
    """410 if a REST delete of ``doc_id`` makes this write stale.

    Only an explicit doc_id is checked: that is how a writer names one
    particular document. An id the library picks — a counter, or a filename
    under id_strategy=source_filename — is the library's to hand out again.
    """
    if not doc_id:
        return
    deleted_at = _deleted_at.get(doc_id)
    if deleted_at is None or t_entry >= deleted_at + _DELETE_GRACE_SECONDS:
        return
    raise HTTPException(
        410,
        {
            "error": "doc_id_deleted",
            "doc_id": doc_id,
            "message": (
                f"{doc_id} was deleted from the library while this write was on its "
                f"way, or within {_DELETE_GRACE_SECONDS:g}s before it arrived. The "
                f"write is refused so the delete stands: treat the document as "
                f"deleted and do not retry."
            ),
        },
    )


@contextlib.asynccontextmanager
async def _unless_deleted(doc_id: str | None, t_entry: float) -> AsyncGenerator[None, None]:
    """`_refuse_deleted_doc_id` as a step between two context managers."""
    _refuse_deleted_doc_id(doc_id, t_entry)
    yield


async def _delete_document_locked(
    docs_dir: Path,
    doc_id: str,
    *,
    actor: Actor | None,
    trigger: str,
    only_if_created_before: datetime | None = None,
) -> bool:
    """Delete one document under every lock a delete needs, and say who did it.

    The single delete path: the REST endpoint and the retention sweep both come
    through here, so neither can be the one that forgot a lock.

    ``only_if_created_before`` is the retention sweep's guard against its own
    staleness. It picks candidates from the index without any lock, and between
    that read and this delete a ``/parse`` with ``replace=true`` can put a new
    document under the same id with a fresh created_at. The parse holds the
    per-doc lock while it writes, so re-reading the age here, under that lock,
    sees either the old document or the finished new one — never the gap. A
    document that is no longer old is kept, and nothing is logged as deleted.

    Hold the per-doc_id parse lock so a delete can't race a concurrent same-doc
    /doc/parse: parse writes its product dir under this lock but its index entry
    only at the end, so a delete holding only _doc_index_lock could rmtree the
    just-written dir and leave the index pointing at missing artifacts. It is an
    asyncio lock, which is why a sweep has to run on the loop and not in a thread.

    And the writer lock, which that one cannot stand in for: a deferred-summary
    write runs in a plain thread that can never take an asyncio lock. It decides
    whether to write by looking for the manifest, so a delete landing between
    that look and the write is undone — the document comes back after the caller
    was told it was gone (#168). In an executor because the wait is for a summary
    write to finish, which is not something to hold the event loop for.
    """
    loop = asyncio.get_running_loop()
    async with _optional_doc_id_lock(doc_id):
        provenance = await loop.run_in_executor(None, _manifest_provenance_for, docs_dir, doc_id)
        created_by, created_via = provenance.get("created_by"), provenance.get("created_via")
        if only_if_created_before is not None and not _created_before(
            provenance, only_if_created_before
        ):
            logger.info(
                "library_delete doc_id=%s trigger=%s skipped=no_longer_expired", doc_id, trigger
            )
            return False
        removed = await loop.run_in_executor(None, _delete_doc_serialized, docs_dir, doc_id)
        # Only a caller is told "deleted"; the retention sweep tells no one.
        if trigger == "rest":
            _record_delete(doc_id)
    # SharedSpecs IRP 20260908 D6: the library-side audit line, the dual of the
    # one Harness writes for its own deletes. Every field on one line, so the
    # deletes no writer sees — an Agent's capture, a Channel attachment — are
    # attributable after the fact. ``actor`` is what the request asserted;
    # ``created_by``/``created_via`` are what the document recorded.
    logger.info(
        "library_delete doc_id=%s trigger=%s actor=%s created_by=%s created_via=%s deleted=%s",
        doc_id,
        trigger,
        actor_label(actor),
        created_by,
        created_via,
        removed,
    )
    return removed


@app.delete("/library/{doc_id}")
async def delete_document(doc_id: str, request: Request):
    """Delete a document from the library by doc_id: removes its doc-index entry
    and all on-disk products, atomically under the shared index lock.

    Idempotent — deleting a doc_id that isn't in the library succeeds (200,
    deleted=false) rather than 404, so a caller's retries and periodic GC sweeps
    are safe (a doc already gone stays a success). Drives the chat
    attachment lifecycle (session archive/reset delete + retention sweep).

    Either way the delete stands: a /parse pinning this doc_id that arrived
    before it, or within a short grace after it, is refused with 410
    ``doc_id_deleted`` instead of creating the document again (#345)."""
    _validate_doc_id(doc_id)
    removed = await _delete_document_locked(
        _get_docs_dir(), doc_id, actor=actor_from_headers(request.headers), trigger="rest"
    )
    return {"doc_id": doc_id, "deleted": removed}


@app.get("/library/{doc_id}/section/{sid}")
async def get_section(doc_id: str, sid: str):
    """Read a single section by sid."""
    _validate_doc_id(doc_id)
    doc_dir = _resolve_doc_dir(_get_docs_dir(), doc_id)
    manifest_path = doc_dir / "manifest.json"
    if not manifest_path.exists():
        raise HTTPException(404, t("doc_not_found", doc_id=doc_id))

    # Match the sid EXACTLY against the manifest (the old substring scan of
    # filenames "NN-{sid}-{title}.md" matched the index prefix or title too,
    # returning the wrong section). The file path is resolved + bounds-checked.
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("kind") == "raw":
        raise _raw_document_refusal(doc_id, "sections")
    for sec in manifest.get("sections", []):
        if isinstance(sec, dict) and sec.get("sid") == sid:
            path = _resolve_manifest_section_path(doc_dir, sec.get("file"))
            if path and path.exists():
                return {"doc_id": doc_id, "sid": sid, "content": path.read_text(encoding="utf-8")}
            break

    raise HTTPException(404, t("section_not_found", sid=sid))


@app.post("/library/{doc_id}/sections/batch")
async def get_sections_batch(doc_id: str, request: SectionBatchRequest):
    """Read multiple sections by sid in one call — fewer round-trips than
    repeated /section/{sid} (matters for cross-host MCP clients). Returns the
    sections found plus any requested sids that didn't resolve."""
    if not request.sids:
        raise HTTPException(422, "sids must be a non-empty list")
    if len(request.sids) > 100:
        raise HTTPException(422, "sids accepts at most 100 ids")
    _validate_doc_id(doc_id)
    doc_dir = _resolve_doc_dir(_get_docs_dir(), doc_id)
    manifest_path = doc_dir / "manifest.json"
    if not manifest_path.exists():
        raise HTTPException(404, t("doc_not_found", doc_id=doc_id))

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files_by_sid = {
        sec["sid"]: sec.get("file")
        for sec in manifest.get("sections", [])
        if isinstance(sec, dict) and sec.get("sid")
    }
    sections: list[dict[str, str]] = []
    missing: list[str] = []
    seen: set[str] = set()
    for sid in request.sids:
        if sid in seen:  # dedupe requested ids; don't read the same file twice
            continue
        seen.add(sid)
        file = files_by_sid.get(sid)
        path = _resolve_manifest_section_path(doc_dir, file) if file else None
        if path and path.exists():
            sections.append({"sid": sid, "content": path.read_text(encoding="utf-8")})
        else:
            missing.append(sid)
    return {"doc_id": doc_id, "sections": sections, "missing": missing}


@app.get("/library/{doc_id}/table/{table_id}")
async def get_table(doc_id: str, table_id: str):
    """Read a single table."""
    _validate_doc_id(doc_id)
    _validate_table_id(table_id)
    docs_dir = _get_docs_dir()
    tables_dir = _resolve_doc_dir(docs_dir, doc_id) / "tables"
    if not tables_dir.exists():
        if _doc_kind(docs_dir, doc_id) == "raw":
            raise _raw_document_refusal(doc_id, "tables")
        raise HTTPException(404, t("tables_dir_not_found", doc_id=doc_id))

    # table_id: "table-01" or "01"
    tid = table_id if table_id.startswith("table-") else f"table-{table_id}"
    p = tables_dir / f"{tid}.md"
    if not p.exists():
        raise HTTPException(404, t("table_not_found", table_id=table_id))
    return {"doc_id": doc_id, "table_id": table_id, "content": p.read_text(encoding="utf-8")}


@app.get("/library/{doc_id}/table/{table_id}/json")
async def get_table_json(doc_id: str, table_id: str):
    """Read structured JSON for one table when available."""
    _validate_doc_id(doc_id)
    _validate_table_id(table_id)
    docs_dir = _get_docs_dir()
    doc_dir = _resolve_doc_dir(docs_dir, doc_id)
    if not (doc_dir / "manifest.json").exists():
        raise HTTPException(404, t("doc_not_found", doc_id=doc_id))
    tid = table_id if table_id.startswith("table-") else f"table-{table_id}"
    for table in _load_tables_sidecar(doc_dir):
        if table.get("table_id") != tid:
            continue
        json_file = str(table.get("json_file") or "")
        path = _resolve_table_json_path(doc_dir, json_file)
        if path is None or not path.exists():
            raise HTTPException(404, f"table JSON not found: {table_id}")
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise HTTPException(500, f"table JSON unreadable for {table_id}: {exc}") from exc
        return {"doc_id": doc_id, "table_id": tid, "table": payload}
    if _doc_kind(docs_dir, doc_id) == "raw":
        raise _raw_document_refusal(doc_id, "tables")
    raise HTTPException(404, f"table JSON not found: {table_id}")


@app.get("/library/{doc_id}/images")
async def list_images(doc_id: str):
    """List embedded images extracted from a document."""
    _validate_doc_id(doc_id)
    doc_dir = _resolve_doc_dir(_get_docs_dir(), doc_id)
    manifest_path = doc_dir / "manifest.json"
    if not manifest_path.exists():
        raise HTTPException(404, t("doc_not_found", doc_id=doc_id))
    images_path = doc_dir / "images.json"
    if not images_path.exists():
        return {"doc_id": doc_id, "images": []}
    images = json.loads(images_path.read_text(encoding="utf-8"))
    if not isinstance(images, list):
        raise HTTPException(500, f"images metadata unreadable for {doc_id}")
    return {"doc_id": doc_id, "images": images}


@app.get("/library/{doc_id}/image/{image_id}")
async def get_image_record(doc_id: str, image_id: str):
    """Read one embedded image metadata record and OCR text when available."""
    _validate_doc_id(doc_id)
    normalized_id = _normalize_image_id(image_id)
    doc_dir = _resolve_doc_dir(_get_docs_dir(), doc_id)
    images_path = doc_dir / "images.json"
    if not images_path.exists():
        raise HTTPException(404, f"images not found for {doc_id}")
    images = json.loads(images_path.read_text(encoding="utf-8"))
    if not isinstance(images, list):
        raise HTTPException(500, f"images metadata unreadable for {doc_id}")
    for image in images:
        if not isinstance(image, dict) or image.get("image_id") != normalized_id:
            continue
        ocr = image.get("ocr") if isinstance(image.get("ocr"), dict) else {}
        text_path = str(ocr.get("text_path") or "")
        if text_path:
            path = (doc_dir / text_path).resolve()
            doc_root = doc_dir.resolve()
            if path.is_relative_to(doc_root) and path.exists() and path.is_file():
                image = dict(image)
                image["ocr"] = dict(ocr)
                image["ocr"]["text"] = path.read_text(encoding="utf-8")
        return {"doc_id": doc_id, "image_id": normalized_id, "image": image}
    raise HTTPException(404, f"image not found: {image_id}")


@app.get("/library/{doc_id}/image/{image_id}/raw")
async def get_image_bytes(doc_id: str, image_id: str, variant: str = "rendered"):
    """Return the raw image bytes for one embedded image.

    The /image/{id} record endpoint only returns metadata + OCR text; this serves
    the actual file so cross-host tool code can do visual reads (e.g. stamp /
    signature recognition) without a shared filesystem. ``variant`` is
    ``rendered`` (normalized PNG, default; falls back to original) or ``original``.
    """
    _validate_doc_id(doc_id)
    if variant not in {"rendered", "original"}:
        raise HTTPException(422, "variant must be 'rendered' or 'original'")
    normalized_id = _normalize_image_id(image_id)
    doc_dir = _resolve_doc_dir(_get_docs_dir(), doc_id)
    images_path = doc_dir / "images.json"
    if not images_path.exists():
        raise HTTPException(404, f"images not found for {doc_id}")
    images = json.loads(images_path.read_text(encoding="utf-8"))
    if not isinstance(images, list):
        raise HTTPException(500, f"images metadata unreadable for {doc_id}")
    for image in images:
        if not isinstance(image, dict) or image.get("image_id") != normalized_id:
            continue
        media = image.get("media") if isinstance(image.get("media"), dict) else {}
        if variant == "original":
            rel = media.get("original_path") or ""
        else:  # rendered, fall back to original when no normalized render exists
            rel = media.get("rendered_path") or media.get("original_path") or ""
        if not rel:
            raise HTTPException(404, f"image bytes not available: {image_id}")
        # Resolve + containment-check (the path comes from images.json, not the URL).
        path = (doc_dir / rel).resolve()
        if not path.is_relative_to(doc_dir.resolve()) or not path.is_file():
            raise HTTPException(404, f"image bytes not found: {image_id}")
        media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        return Response(content=path.read_bytes(), media_type=media_type)
    raise HTTPException(404, f"image not found: {image_id}")


#: One response of the text window never exceeds this. Lines are not a length:
#: a single-line 2 MiB markdown file is legal, and paging it by line count alone
#: would hand a model the whole thing in one call.
RAW_TEXT_WINDOW_MAX_BYTES = 65536


def _resolve_source_file(doc_dir: Path, manifest: dict[str, Any], doc_id: str) -> tuple[Path, str]:
    """The stored original for a document, with the media type to serve it as.

    Media type comes from the manifest for raw documents — the type the file was
    admitted as is part of the contract, so it is recorded at ingest rather than
    re-guessed here from a name the uploader chose.
    """
    source_file = (
        manifest.get("source_file") if isinstance(manifest.get("source_file"), dict) else {}
    )
    ref = source_file.get("ref") or ""
    if not ref:
        raise HTTPException(
            404,
            f"no original file stored for {doc_id} — it was ingested with "
            f"MANTISFETCH_STORE_SOURCE_FILES off",
        )
    # The ref comes from the manifest rather than the URL, but resolve and
    # contain it anyway: it is written from an uploaded filename.
    path = (doc_dir / ref).resolve()
    if not path.is_relative_to(doc_dir.resolve()) or not path.is_file():
        raise HTTPException(404, f"original file missing for {doc_id}: {ref}")
    media_type = (
        manifest.get("media_type")
        or mimetypes.guess_type(path.name)[0]
        or "application/octet-stream"
    )
    return path, str(media_type)


def _doc_id_conflict(docs_dir: Path, doc_id: str, *, store_only: bool) -> HTTPException:
    """The 409 for a doc_id that is already taken.

    Harness treats this as first-writer-wins success and then has to say which
    terminal state the document reached, which it reads off ``kind``
    (SharedSpecs 20260708 amendment-1 H1). With no kind on the body a raw
    document that lost the race, or a retry of one already stored, is recorded
    as parsed — and AULO only forwards attachments it believes were stored, so
    the image never reaches the model.

    Only the raw channel answers with an object. The parse channel's 409 has
    HTTP callers reading its text, and the raw channel is new enough to have
    none — so the shape changes where nothing depends on it, and the field
    lands where the product that needs it is already looking.
    """
    if not store_only:
        return HTTPException(
            409,
            f"doc_id '{doc_id}' already exists in the library — read it directly by "
            f"doc_id (doc_manifest / doc_digest). Pass replace=true only to overwrite.",
        )
    kind = _doc_kind(docs_dir, doc_id)
    return HTTPException(
        409,
        {
            "error": "doc_id_exists",
            "doc_id": doc_id,
            # The occupant's kind, not this request's: a raw upload onto an id
            # holding a parsed document is a parsed document that is already
            # there, and saying otherwise would misreport the library.
            "kind": kind,
            "message": (
                f"doc_id '{doc_id}' already exists in the library — read it directly "
                f"by doc_id ({'doc_source' if kind == 'raw' else 'doc_manifest'}). "
                f"Pass replace=true only to overwrite."
            ),
        },
    )


def _doc_kind(docs_dir: Path, doc_id: str) -> str:
    """ "raw" for a stored original, "parsed" for everything else (and for a
    document whose manifest cannot be read — the conservative answer, since
    every reader's default is parsed)."""
    try:
        manifest_path = _resolve_doc_dir(docs_dir, doc_id) / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        return "raw" if isinstance(manifest, dict) and manifest.get("kind") == "raw" else "parsed"
    except Exception:
        return "parsed"


def _raw_document_refusal(doc_id: str, product: str) -> HTTPException:
    """The 404 a parse product answers with when the document is a raw one.

    Without it a raw document's missing digest looks exactly like a summary
    still being generated, and an agent that follows the deferred advice spends
    a doc_manifest call finding out the kind (MantisFetch #329). Still a 404 —
    the product does not exist — with the same object shape as the raw
    channel's 409, so the reason and the next call are in the error itself.
    """
    return HTTPException(
        404,
        {
            "error": "raw_document",
            "doc_id": doc_id,
            "kind": "raw",
            "message": (
                f"{doc_id} is a raw document: it was stored, not parsed, so it has "
                f"no {product}. Read the original with doc_source (offset=0 reads "
                f"from the start), or GET /library/{doc_id}/source/info?offset=0."
            ),
        },
    )


def _read_manifest_or_404(doc_id: str) -> tuple[Path, dict[str, Any]]:
    _validate_doc_id(doc_id)
    doc_dir = _resolve_doc_dir(_get_docs_dir(), doc_id)
    manifest_path = doc_dir / "manifest.json"
    if not manifest_path.exists():
        raise HTTPException(404, t("doc_not_found", doc_id=doc_id))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise HTTPException(500, f"manifest unreadable for {doc_id}")
    return doc_dir, manifest


@app.get("/library/{doc_id}/source")
async def get_source_bytes(doc_id: str):
    """Return the stored original file, with the media type it was admitted as.

    The byte face of the raw channel (SharedSpecs 20260708 amendment-1 M2): the
    runtime assembling a turn fetches the attachment here by doc_id and puts it
    in front of the model — markdown as text, an image as an image part. It
    serves a parsed document's stored original on the same rule, which costs
    nothing and saves a second endpoint; only ``kind: raw`` is contract.
    """
    doc_dir, manifest = _read_manifest_or_404(doc_id)
    path, media_type = _resolve_source_file(doc_dir, manifest, doc_id)
    # FileResponse rather than reading it here: a raw original is at most 8 MiB,
    # but this also serves a parsed document's stored source, which can be the
    # whole MANTISFETCH_MAX_UPLOAD_MB. Buffering that on the event loop would
    # stall every other request on the worker.
    return FileResponse(
        path,
        media_type=media_type,
        # Same two headers the deliverables byte face sets, for the same reason:
        # this surface is loopback-open, and a parsed document's stored original
        # can be .html — a browser pointed at this URL would otherwise run
        # uploaded markup in the API's own origin. Programmatic readers key off
        # Content-Type and do not notice either header.
        headers={
            "X-Content-Type-Options": "nosniff",
            # Built rather than handed to FileResponse's `filename=`: it emits
            # only the RFC 5987 form, and a client that does not read that form
            # is left with no name at all. This also keeps FileResponse from
            # writing the header itself (it only does so when given a filename),
            # so there is exactly one writer.
            "Content-Disposition": content_disposition("attachment", path.name),
        },
    )


@app.get("/library/{doc_id}/source/info")
async def get_source_info(
    doc_id: str,
    offset: int | None = Query(None, ge=0, description="0-based first line of the window"),
    limit: int | None = Query(None, ge=1, description="how many lines"),
):
    """Describe the stored original, and optionally read a window of its text.

    Without ``offset``/``limit`` this answers metadata only — the shape an agent
    can afford to hold: enough to decide whether to read further, no bytes. With
    either of them it also returns a line window of a text original, so a model
    can page a markdown file too large to inline.

    Window rules (the contract, SharedSpecs 20260708 amendment-1 M2):

    - ``offset`` is a 0-based line index and defaults to 0; ``limit`` runs to the
      end of the file.
    - the returned text never exceeds RAW_TEXT_WINDOW_MAX_BYTES encoded as UTF-8;
      it is cut at the last whole line that fits, and ``truncated`` says so.
      A single line longer than the window is served cut mid-line rather than
      empty — a paging caller must never be handed nothing and told to continue.
      The remainder of such a line is not paged.
    - ``next_offset`` is null once the window reached the end of the file.
    - bytes are decoded as UTF-8 with replacement, so a U+FFFD in the text is
      this endpoint's, not the file's.
    - an image has no text window: asking for one is a 422, not a silent
      metadata answer, because it almost always means the wrong doc_id.
    """
    doc_dir, manifest = _read_manifest_or_404(doc_id)
    path, media_type = _resolve_source_file(doc_dir, manifest, doc_id)
    size_bytes = path.stat().st_size
    info: dict[str, Any] = {
        "doc_id": doc_id,
        "filename": manifest.get("filename") or path.name,
        "media_type": media_type,
        "size_bytes": size_bytes,
        "kind": manifest.get("kind") or "parsed",
    }
    if offset is None and limit is None:
        return info

    # The window is a raw-channel face. A parsed document's original can be a
    # 200 MiB .txt under MANTISFETCH_MAX_UPLOAD_MB, and reading one whole to
    # answer with 64 KiB would stall the loop — while the thing that document
    # actually has, and this one does not, is sections. The raw ceilings are
    # what bound the read below.
    if info["kind"] != "raw":
        raise HTTPException(
            422,
            f"{doc_id} is a parsed document; read it with digest / brief / "
            f"sections, or GET /library/{doc_id}/source for the original file",
        )
    if not media_type.startswith("text/"):
        raise HTTPException(
            422,
            f"{doc_id} is {media_type} and has no text window; read it with "
            f"GET /library/{doc_id}/source",
        )

    start = offset or 0
    text = (await asyncio.to_thread(path.read_bytes)).decode("utf-8", errors="replace")
    lines = text.splitlines(keepends=True)
    window = lines[start : start + limit] if limit is not None else lines[start:]

    kept: list[str] = []
    used = 0
    truncated = False
    for line in window:
        line_bytes = len(line.encode("utf-8"))
        if used + line_bytes > RAW_TEXT_WINDOW_MAX_BYTES:
            if not kept:
                # Never return an empty window with more to read: the caller
                # would ask again from the same offset forever.
                cut = line.encode("utf-8")[:RAW_TEXT_WINDOW_MAX_BYTES]
                kept.append(cut.decode("utf-8", errors="ignore"))
            truncated = True
            break
        kept.append(line)
        used += line_bytes

    consumed = max(1, len(kept)) if window else 0
    next_offset = start + consumed
    info.update(
        {
            "text": "".join(kept),
            "offset": start,
            "next_offset": next_offset if next_offset < len(lines) else None,
            "total_lines": len(lines),
            "truncated": truncated,
        }
    )
    return info


@app.get("/library/{doc_id}/sections")
async def list_sections(doc_id: str):
    """List all sections from manifest."""
    _validate_doc_id(doc_id)
    manifest_path = _resolve_doc_dir(_get_docs_dir(), doc_id) / "manifest.json"
    if not manifest_path.exists():
        raise HTTPException(404, t("doc_not_found", doc_id=doc_id))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    return {
        "doc_id": doc_id,
        # Unlike digest/brief/full, this one answers for a raw document: it has
        # no sections, and an empty list is the true answer. The kind is what
        # tells the caller that reading the original is the next move rather
        # than that the document came out empty.
        "kind": manifest.get("kind") or "parsed",
        "sections": manifest.get("sections", []),
    }


# ═══════════════════════════════════════════
# Startup
# ═══════════════════════════════════════════

if __name__ == "__main__":
    import uvicorn

    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8090"))

    DEFAULT_DOCS_DIR.mkdir(parents=True, exist_ok=True)
    logger.info(f"MantisFetch DocReader API v1.0 starting: {host}:{port}")
    logger.info(f"Docs directory: {DEFAULT_DOCS_DIR}")

    uvicorn.run(app, host=host, port=port)


# Public names stay what callers import; the impl functions carry the rewrite guard.
write_output = _write_output_impl
write_output_extract_only = _write_output_extract_only_impl
