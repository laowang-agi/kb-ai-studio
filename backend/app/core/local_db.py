"""
Local SQLite storage utilities.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


BASE_DIR = Path(__file__).resolve().parents[2]
DEFAULT_SQLITE_BUSY_TIMEOUT_MS = 30000

_storage_dirs_ready = False
_storage_dirs_lock = threading.Lock()
_db_initialized_path: Path | None = None
_db_init_lock = threading.Lock()


def get_data_dir() -> Path:
    raw = os.getenv("APP_DATA_DIR", "").strip()
    return Path(raw).resolve() if raw else BASE_DIR / "data"


def get_db_path() -> Path:
    raw = os.getenv("APP_DB_PATH", "").strip()
    return Path(raw).resolve() if raw else get_data_dir() / "app.db"


def get_sqlite_busy_timeout_ms() -> int:
    raw = os.getenv("APP_SQLITE_BUSY_TIMEOUT_MS", "").strip()
    if not raw:
        return DEFAULT_SQLITE_BUSY_TIMEOUT_MS
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_SQLITE_BUSY_TIMEOUT_MS
    return max(value, 1000)


def ensure_local_storage_dirs() -> None:
    global _storage_dirs_ready
    if _storage_dirs_ready:
        return

    with _storage_dirs_lock:
        if _storage_dirs_ready:
            return

        data_dir = get_data_dir()
        for path in [
            data_dir,
            get_db_path().parent,
            data_dir / "cookies",
            data_dir / "exports",
            data_dir / "media",
            data_dir / "media" / "generated",
            data_dir / "media" / "raw",
            data_dir / "media" / "temp",
            BASE_DIR / "logs",
        ]:
            path.mkdir(parents=True, exist_ok=True)

        _storage_dirs_ready = True


def connect() -> sqlite3.Connection:
    ensure_local_storage_dirs()
    busy_timeout_ms = get_sqlite_busy_timeout_ms()
    conn = sqlite3.connect(get_db_path(), timeout=busy_timeout_ms / 1000)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute(f"PRAGMA busy_timeout = {busy_timeout_ms}")
    return conn


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_local_db() -> None:
    global _db_initialized_path

    db_path = get_db_path()
    if _db_initialized_path == db_path:
        return

    with _db_init_lock:
        db_path = get_db_path()
        if _db_initialized_path == db_path:
            return

        _initialize_local_db_schema()
        _db_initialized_path = db_path


def _initialize_local_db_schema() -> None:
    ensure_local_storage_dirs()
    with get_connection() as conn:
        _ensure_existing_multi_user_columns(conn)
        _migrate_legacy_global_unique_constraints(conn)
        _migrate_desktop_releases_multi_target(conn)
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS app_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS auth_users (
                id TEXT PRIMARY KEY,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'user',
                status TEXT NOT NULL DEFAULT 'active',
                expires_at TEXT NOT NULL DEFAULT '',
                activated_at TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_login_at TEXT NOT NULL DEFAULT '',
                legal_agreement_version TEXT NOT NULL DEFAULT '',
                legal_agreement_accepted_at TEXT NOT NULL DEFAULT '',
                legal_agreement_ip TEXT NOT NULL DEFAULT '',
                legal_agreement_user_agent TEXT NOT NULL DEFAULT ''
            );

            CREATE INDEX IF NOT EXISTS idx_auth_users_status_updated
            ON auth_users(status, datetime(updated_at) DESC);

            CREATE TABLE IF NOT EXISTS auth_sessions (
                token_hash TEXT PRIMARY KEY,
                session_id TEXT NOT NULL DEFAULT '',
                user_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL DEFAULT '',
                revoked_at TEXT NOT NULL DEFAULT '',
                user_agent TEXT NOT NULL DEFAULT '',
                ip_address TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (user_id) REFERENCES auth_users(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_auth_sessions_user_expires
            ON auth_sessions(user_id, datetime(expires_at) DESC);

            CREATE TABLE IF NOT EXISTS legal_documents (
                id TEXT PRIMARY KEY,
                document_key TEXT NOT NULL,
                version TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'legal',
                title TEXT NOT NULL,
                subtitle TEXT NOT NULL DEFAULT '',
                content_json TEXT NOT NULL,
                content_sha256 TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'draft',
                required_for_session INTEGER NOT NULL DEFAULT 0,
                sort_order INTEGER NOT NULL DEFAULT 0,
                effective_at TEXT NOT NULL DEFAULT '',
                published_at TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE(document_key, version)
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_legal_documents_active_key
            ON legal_documents(document_key)
            WHERE status = 'active';

            CREATE INDEX IF NOT EXISTS idx_legal_documents_current
            ON legal_documents(category, status, required_for_session, sort_order);

            CREATE TABLE IF NOT EXISTS legal_acceptances (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                document_id TEXT NOT NULL,
                document_key TEXT NOT NULL,
                document_version TEXT NOT NULL,
                content_sha256 TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'legal',
                accepted_at TEXT NOT NULL,
                ip_address TEXT NOT NULL DEFAULT '',
                user_agent TEXT NOT NULL DEFAULT '',
                request_id TEXT NOT NULL,
                scene TEXT NOT NULL DEFAULT '',
                metadata_json TEXT NOT NULL DEFAULT '{}',
                FOREIGN KEY (user_id) REFERENCES auth_users(id),
                FOREIGN KEY (document_id) REFERENCES legal_documents(id)
            );

            CREATE INDEX IF NOT EXISTS idx_legal_acceptances_user_document
            ON legal_acceptances(
                user_id,
                category,
                document_id,
                document_key,
                document_version,
                content_sha256,
                datetime(accepted_at) DESC
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_legal_acceptances_request_document
            ON legal_acceptances(user_id, request_id, document_id);

            CREATE TRIGGER IF NOT EXISTS trg_legal_acceptances_no_update
            BEFORE UPDATE ON legal_acceptances
            BEGIN
                SELECT RAISE(ABORT, 'legal_acceptances is append-only');
            END;

            CREATE TRIGGER IF NOT EXISTS trg_legal_acceptances_no_delete
            BEFORE DELETE ON legal_acceptances
            BEGIN
                SELECT RAISE(ABORT, 'legal_acceptances is append-only');
            END;

            CREATE TABLE IF NOT EXISTS sensitive_data_deletion_audits (
                id TEXT PRIMARY KEY,
                audit_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                document_key TEXT NOT NULL,
                event TEXT NOT NULL,
                occurred_at TEXT NOT NULL,
                deleted_record_count INTEGER NOT NULL DEFAULT 0,
                deleted_file_count INTEGER NOT NULL DEFAULT 0,
                paths_json TEXT NOT NULL DEFAULT '[]',
                errors_json TEXT NOT NULL DEFAULT '[]',
                request_id TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (user_id) REFERENCES auth_users(id)
            );

            CREATE INDEX IF NOT EXISTS idx_sensitive_deletion_audits_user
            ON sensitive_data_deletion_audits(user_id, occurred_at DESC, id DESC);

            CREATE INDEX IF NOT EXISTS idx_sensitive_deletion_audits_audit
            ON sensitive_data_deletion_audits(audit_id, occurred_at ASC, id ASC);

            CREATE TRIGGER IF NOT EXISTS trg_sensitive_deletion_audits_no_update
            BEFORE UPDATE ON sensitive_data_deletion_audits
            BEGIN
                SELECT RAISE(ABORT, 'sensitive_data_deletion_audits is append-only');
            END;

            CREATE TRIGGER IF NOT EXISTS trg_sensitive_deletion_audits_no_delete
            BEFORE DELETE ON sensitive_data_deletion_audits
            BEGIN
                SELECT RAISE(ABORT, 'sensitive_data_deletion_audits is append-only');
            END;

            CREATE TABLE IF NOT EXISTS activation_codes (
                id TEXT PRIMARY KEY,
                code_hash TEXT NOT NULL UNIQUE,
                code_display TEXT NOT NULL DEFAULT '',
                label TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active',
                user_id TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL DEFAULT '',
                expires_at TEXT NOT NULL DEFAULT '',
                used_at TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                notes TEXT NOT NULL DEFAULT ''
            );

            CREATE INDEX IF NOT EXISTS idx_activation_codes_status_created
            ON activation_codes(status, datetime(created_at) DESC);

            CREATE TABLE IF NOT EXISTS benchmark_libraries (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                name TEXT NOT NULL,
                platform TEXT NOT NULL DEFAULT '抖音',
                source_creator_url TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_benchmark_libraries_name
            ON benchmark_libraries(name);

            CREATE INDEX IF NOT EXISTS idx_benchmark_libraries_updated_at
            ON benchmark_libraries(updated_at DESC);

            CREATE TABLE IF NOT EXISTS benchmark_titles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                library_id TEXT NOT NULL,
                title TEXT NOT NULL,
                order_no INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (library_id) REFERENCES benchmark_libraries(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_benchmark_titles_library
            ON benchmark_titles(library_id, order_no);

            CREATE TABLE IF NOT EXISTS style_templates (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                name TEXT NOT NULL,
                source_link TEXT NOT NULL DEFAULT '',
                prompt TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                source_text TEXT NOT NULL DEFAULT '',
                platform TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_style_templates_updated_at
            ON style_templates(updated_at DESC);

            CREATE TABLE IF NOT EXISTS subtitle_templates (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                style_json TEXT NOT NULL DEFAULT '{}',
                preview_mode TEXT NOT NULL DEFAULT 'standard',
                preview_video_path TEXT NOT NULL DEFAULT '',
                preview_cover_path TEXT NOT NULL DEFAULT '',
                preview_srt_path TEXT NOT NULL DEFAULT '',
                preview_title_text TEXT NOT NULL DEFAULT '',
                preview_duration_sec REAL NOT NULL DEFAULT 0,
                is_default INTEGER NOT NULL DEFAULT 0,
                is_system INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_subtitle_templates_user_name
            ON subtitle_templates(user_id, name);

            CREATE INDEX IF NOT EXISTS idx_subtitle_templates_user_updated_at
            ON subtitle_templates(user_id, is_default DESC, datetime(updated_at) DESC, datetime(created_at) DESC);

            CREATE TABLE IF NOT EXISTS subtitle_presets (
                user_id TEXT NOT NULL DEFAULT 'default_user',
                preset_id TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                style_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (user_id, preset_id)
            );

            CREATE INDEX IF NOT EXISTS idx_subtitle_presets_user_updated_at
            ON subtitle_presets(user_id, datetime(updated_at) DESC, preset_id ASC);

            CREATE TABLE IF NOT EXISTS cover_templates (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                style_json TEXT NOT NULL DEFAULT '{}',
                layout_version INTEGER NOT NULL DEFAULT 1,
                text_layout_json TEXT NOT NULL DEFAULT '{}',
                source_mode TEXT NOT NULL DEFAULT 'clean_first_frame',
                custom_cover_mode TEXT NOT NULL DEFAULT 'overlay_text',
                cover_image_path TEXT NOT NULL DEFAULT '',
                preview_title_text TEXT NOT NULL DEFAULT '',
                preview_class_name TEXT NOT NULL DEFAULT '',
                composition_template TEXT NOT NULL DEFAULT 'classic-title',
                is_default INTEGER NOT NULL DEFAULT 0,
                is_system INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_cover_templates_user_name
            ON cover_templates(user_id, name);

            CREATE INDEX IF NOT EXISTS idx_cover_templates_user_updated_at
            ON cover_templates(user_id, is_default DESC, datetime(updated_at) DESC, datetime(created_at) DESC);

            CREATE TABLE IF NOT EXISTS general_settings_configs (
                user_id TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_general_settings_configs_updated_at
            ON general_settings_configs(datetime(updated_at) DESC);

            CREATE TABLE IF NOT EXISTS rewrite_templates (
                user_id TEXT NOT NULL DEFAULT 'default_user',
                name TEXT NOT NULL,
                content TEXT NOT NULL DEFAULT '',
                is_system INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_rewrite_templates_user_name
            ON rewrite_templates(user_id, name);

            CREATE INDEX IF NOT EXISTS idx_rewrite_templates_updated_at
            ON rewrite_templates(is_system DESC, updated_at DESC, name ASC);

            CREATE TABLE IF NOT EXISTS title_templates (
                user_id TEXT NOT NULL DEFAULT 'default_user',
                name TEXT NOT NULL,
                content TEXT NOT NULL DEFAULT '',
                is_system INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_title_templates_user_name
            ON title_templates(user_id, name);

            CREATE INDEX IF NOT EXISTS idx_title_templates_user_updated_at
            ON title_templates(user_id, is_system DESC, datetime(updated_at) DESC, name ASC);

            CREATE TABLE IF NOT EXISTS forbidden_word_templates (
                user_id TEXT NOT NULL DEFAULT 'default_user',
                name TEXT NOT NULL,
                content TEXT NOT NULL DEFAULT '',
                is_system INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_forbidden_word_templates_user_name
            ON forbidden_word_templates(user_id, name);

            CREATE INDEX IF NOT EXISTS idx_forbidden_word_templates_user_updated_at
            ON forbidden_word_templates(user_id, is_system DESC, datetime(updated_at) DESC, name ASC);

            CREATE TABLE IF NOT EXISTS forbidden_word_dictionary (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                word TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_forbidden_word_dictionary_user_word
            ON forbidden_word_dictionary(user_id, word);

            CREATE INDEX IF NOT EXISTS idx_forbidden_word_dictionary_user_created_at
            ON forbidden_word_dictionary(user_id, datetime(created_at) DESC, id ASC);

            CREATE TABLE IF NOT EXISTS topic_templates (
                user_id TEXT NOT NULL DEFAULT 'default_user',
                name TEXT NOT NULL,
                content TEXT NOT NULL DEFAULT '',
                template_type TEXT NOT NULL DEFAULT 'ideas',
                is_system INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_topic_templates_user_type_name
            ON topic_templates(user_id, template_type, name);

            CREATE INDEX IF NOT EXISTS idx_topic_templates_user_updated_at
            ON topic_templates(user_id, template_type, is_system DESC, datetime(updated_at) DESC, name ASC);

            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                name TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                description TEXT NOT NULL DEFAULT '',
                project_dir TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_opened_at TEXT NOT NULL DEFAULT ''
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_projects_user_name
            ON projects(user_id, name);

            CREATE UNIQUE INDEX IF NOT EXISTS idx_projects_user_project_dir
            ON projects(user_id, project_dir);

            CREATE INDEX IF NOT EXISTS idx_projects_user_updated_at
            ON projects(user_id, datetime(updated_at) DESC, datetime(created_at) DESC);

            CREATE TABLE IF NOT EXISTS project_steps (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                step_key TEXT NOT NULL,
                completed INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'pending',
                error_message TEXT NOT NULL DEFAULT '',
                payload_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_project_steps_project_step
            ON project_steps(project_id, step_key);

            CREATE INDEX IF NOT EXISTS idx_project_steps_updated_at
            ON project_steps(project_id, datetime(updated_at) DESC);

            CREATE INDEX IF NOT EXISTS idx_project_steps_user_updated_at
            ON project_steps(user_id, datetime(updated_at) DESC);

            CREATE TABLE IF NOT EXISTS project_files (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                step_key TEXT NOT NULL,
                file_type TEXT NOT NULL,
                file_path TEXT NOT NULL,
                original_name TEXT NOT NULL DEFAULT '',
                mime_type TEXT NOT NULL DEFAULT '',
                size_bytes INTEGER NOT NULL DEFAULT 0,
                metadata_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_project_files_project_step
            ON project_files(project_id, step_key, datetime(updated_at) DESC);

            CREATE INDEX IF NOT EXISTS idx_project_files_user_step
            ON project_files(user_id, step_key, datetime(updated_at) DESC);

            CREATE TABLE IF NOT EXISTS async_tasks (
                task_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                project_name TEXT NOT NULL DEFAULT '',
                step_key TEXT NOT NULL DEFAULT '',
                task_type TEXT NOT NULL,
                queue_name TEXT NOT NULL DEFAULT 'default',
                handler_name TEXT NOT NULL DEFAULT '',
                payload_json TEXT NOT NULL DEFAULT '{}',
                priority INTEGER NOT NULL DEFAULT 0,
                worker_id TEXT NOT NULL DEFAULT '',
                lease_expires_at TEXT NOT NULL DEFAULT '',
                started_at TEXT NOT NULL DEFAULT '',
                finished_at TEXT NOT NULL DEFAULT '',
                attempts INTEGER NOT NULL DEFAULT 0,
                max_attempts INTEGER NOT NULL DEFAULT 1,
                idempotency_key TEXT NOT NULL DEFAULT '',
                admission_counted INTEGER NOT NULL DEFAULT 1,
                fair_cost_estimate REAL NOT NULL DEFAULT 0,
                fair_claim_started_at TEXT NOT NULL DEFAULT '',
                scheduler_delay_seconds REAL NOT NULL DEFAULT 0,
                effective_priority INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'pending',
                message TEXT NOT NULL DEFAULT '',
                progress REAL NOT NULL DEFAULT 0,
                context_json TEXT NOT NULL DEFAULT '{}',
                result_json TEXT NOT NULL DEFAULT 'null',
                error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_async_tasks_project_status
            ON async_tasks(project_name, status, datetime(updated_at) DESC);

            CREATE INDEX IF NOT EXISTS idx_async_tasks_user_status
            ON async_tasks(user_id, status, datetime(updated_at) DESC);

            CREATE INDEX IF NOT EXISTS idx_async_tasks_status_updated
            ON async_tasks(status, datetime(updated_at) DESC);

            CREATE TABLE IF NOT EXISTS workflow_queue_fairness (
                queue_name TEXT NOT NULL,
                user_id TEXT NOT NULL,
                last_claimed_at TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (queue_name, user_id)
            );

            CREATE INDEX IF NOT EXISTS idx_workflow_queue_fairness_last_claimed
            ON workflow_queue_fairness(queue_name, last_claimed_at, user_id);

            CREATE TABLE IF NOT EXISTS task_queue_user_state (
                queue_name TEXT NOT NULL,
                user_id TEXT NOT NULL,
                virtual_runtime REAL NOT NULL DEFAULT 0,
                claimed_count INTEGER NOT NULL DEFAULT 0,
                completed_count INTEGER NOT NULL DEFAULT 0,
                total_runtime_seconds REAL NOT NULL DEFAULT 0,
                consecutive_claims INTEGER NOT NULL DEFAULT 0,
                max_consecutive_claims INTEGER NOT NULL DEFAULT 0,
                throttled_submissions INTEGER NOT NULL DEFAULT 0,
                last_claimed_at TEXT NOT NULL DEFAULT '',
                last_completed_at TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL,
                PRIMARY KEY (queue_name, user_id)
            );

            CREATE INDEX IF NOT EXISTS idx_task_queue_user_state_queue_vruntime
            ON task_queue_user_state(queue_name, virtual_runtime ASC, last_claimed_at ASC);

            CREATE TABLE IF NOT EXISTS task_type_runtime_stats (
                queue_name TEXT NOT NULL,
                task_type TEXT NOT NULL,
                sample_count INTEGER NOT NULL DEFAULT 0,
                total_runtime_seconds REAL NOT NULL DEFAULT 0,
                ewma_runtime_seconds REAL NOT NULL DEFAULT 0,
                min_runtime_seconds REAL NOT NULL DEFAULT 0,
                max_runtime_seconds REAL NOT NULL DEFAULT 0,
                last_runtime_seconds REAL NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (queue_name, task_type)
            );

            CREATE TABLE IF NOT EXISTS async_task_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT NOT NULL,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                project_name TEXT NOT NULL DEFAULT '',
                step_key TEXT NOT NULL DEFAULT '',
                task_type TEXT NOT NULL DEFAULT '',
                queue_name TEXT NOT NULL DEFAULT '',
                worker_id TEXT NOT NULL DEFAULT '',
                event TEXT NOT NULL,
                message TEXT NOT NULL DEFAULT '',
                detail TEXT NOT NULL DEFAULT '',
                level TEXT NOT NULL DEFAULT 'user',
                stage TEXT NOT NULL DEFAULT '',
                fields_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_async_task_events_task_created
            ON async_task_events(task_id, id ASC);

            CREATE INDEX IF NOT EXISTS idx_async_task_events_user_id
            ON async_task_events(user_id, id DESC);

            CREATE TABLE IF NOT EXISTS gpu_task_slots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                worker_id TEXT NOT NULL,
                task_id TEXT NOT NULL DEFAULT '',
                task_attempt INTEGER NOT NULL DEFAULT 0,
                claim_token TEXT NOT NULL DEFAULT '',
                task_kind TEXT NOT NULL DEFAULT 'other',
                model_family TEXT NOT NULL DEFAULT '',
                gpu_index TEXT NOT NULL DEFAULT '0',
                memory_reservation_mb INTEGER NOT NULL DEFAULT 0,
                memory_reservation_realized INTEGER NOT NULL DEFAULT 1,
                acquired_at TEXT NOT NULL,
                lease_expires_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_gpu_task_slots_gpu_lease
            ON gpu_task_slots(gpu_index, datetime(lease_expires_at));

            CREATE TABLE IF NOT EXISTS publish_accounts (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                platform TEXT NOT NULL,
                account_name TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT '未验证',
                storage_state_json TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_validated_at TEXT NOT NULL DEFAULT '',
                last_error TEXT NOT NULL DEFAULT ''
            );

            CREATE INDEX IF NOT EXISTS idx_publish_accounts_updated_at
            ON publish_accounts(datetime(updated_at) DESC, datetime(created_at) DESC);

            CREATE TABLE IF NOT EXISTS material_libraries (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                name TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_material_libraries_updated_at
            ON material_libraries(updated_at DESC, created_at DESC);

            CREATE TABLE IF NOT EXISTS material_assets (
                id TEXT PRIMARY KEY,
                library_id TEXT NOT NULL,
                file_name TEXT NOT NULL,
                file_path TEXT NOT NULL UNIQUE,
                thumbnail_path TEXT NOT NULL DEFAULT '',
                mime_type TEXT NOT NULL DEFAULT '',
                size_bytes INTEGER NOT NULL DEFAULT 0,
                duration_ms INTEGER NOT NULL DEFAULT 0,
                width INTEGER NOT NULL DEFAULT 0,
                height INTEGER NOT NULL DEFAULT 0,
                fps REAL NOT NULL DEFAULT 0,
                uploaded_at TEXT NOT NULL,
                analysis_status TEXT NOT NULL DEFAULT 'pending',
                analysis_timestamp TEXT NOT NULL DEFAULT '',
                analysis_model TEXT NOT NULL DEFAULT '',
                analysis_content_json TEXT NOT NULL DEFAULT '',
                analysis_confidence REAL NOT NULL DEFAULT 0,
                analysis_error TEXT NOT NULL DEFAULT '',
                user_tags_json TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL DEFAULT 'active',
                usage_count INTEGER NOT NULL DEFAULT 0,
                last_used_at TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (library_id) REFERENCES material_libraries(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_material_assets_library
            ON material_assets(library_id, datetime(updated_at) DESC, datetime(created_at) DESC);

            CREATE TABLE IF NOT EXISTS video_assets (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                kind TEXT NOT NULL,
                file_path TEXT NOT NULL UNIQUE,
                file_name TEXT NOT NULL DEFAULT '',
                mime_type TEXT NOT NULL DEFAULT '',
                size_bytes INTEGER NOT NULL DEFAULT 0,
                duration_ms INTEGER NOT NULL DEFAULT 0,
                width INTEGER NOT NULL DEFAULT 0,
                height INTEGER NOT NULL DEFAULT 0,
                sha256 TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'ready',
                source_library_id TEXT NOT NULL DEFAULT '',
                metadata_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_video_assets_kind
            ON video_assets(kind, updated_at DESC);

            CREATE INDEX IF NOT EXISTS idx_video_assets_user_kind
            ON video_assets(user_id, kind, updated_at DESC);

            CREATE TABLE IF NOT EXISTS voice_library_entries (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                reference_text TEXT NOT NULL DEFAULT '',
                audio_path TEXT NOT NULL UNIQUE,
                tts_reference_audio_path TEXT NOT NULL DEFAULT '',
                tts_reference_text TEXT NOT NULL DEFAULT '',
                tts_reference_duration REAL NOT NULL DEFAULT 0,
                source_audio_filename TEXT NOT NULL DEFAULT '',
                supported_engines_json TEXT NOT NULL DEFAULT '["indextts2","cosyvoice3"]',
                purification_enabled INTEGER NOT NULL DEFAULT 1,
                recognition_enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_voice_library_entries_updated_at
            ON voice_library_entries(datetime(updated_at) DESC, datetime(created_at) DESC);

            CREATE TABLE IF NOT EXISTS emotion_reference_entries (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                audio_path TEXT NOT NULL UNIQUE,
                source_audio_filename TEXT NOT NULL DEFAULT '',
                purification_enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_emotion_reference_entries_updated_at
            ON emotion_reference_entries(datetime(updated_at) DESC, datetime(created_at) DESC);

            CREATE TABLE IF NOT EXISTS bgm_library_entries (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                audio_path TEXT NOT NULL UNIQUE,
                source_audio_filename TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_bgm_library_entries_user_updated_at
            ON bgm_library_entries(user_id, datetime(updated_at) DESC, datetime(created_at) DESC);

            CREATE TABLE IF NOT EXISTS digital_human_entries (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                tags_json TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL DEFAULT 'ready',
                original_filename TEXT NOT NULL DEFAULT '',
                video_path TEXT NOT NULL UNIQUE,
                thumbnail_path TEXT NOT NULL DEFAULT '',
                duration REAL NOT NULL DEFAULT 0,
                resolution TEXT NOT NULL DEFAULT '',
                fps REAL NOT NULL DEFAULT 0,
                file_size INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_digital_human_entries_user
            ON digital_human_entries(user_id, updated_at DESC, created_at DESC);

            CREATE TABLE IF NOT EXISTS digital_human_temp_uploads (
                temp_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                original_name TEXT NOT NULL DEFAULT '',
                suggested_name TEXT NOT NULL DEFAULT '',
                video_path TEXT NOT NULL,
                thumbnail_path TEXT NOT NULL DEFAULT '',
                duration REAL NOT NULL DEFAULT 0,
                resolution TEXT NOT NULL DEFAULT '',
                fps REAL NOT NULL DEFAULT 0,
                file_size INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_digital_human_temp_uploads_user
            ON digital_human_temp_uploads(user_id, created_at DESC);

            CREATE TABLE IF NOT EXISTS video_group_entries (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                name TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'ready',
                videos_json TEXT NOT NULL DEFAULT '[]',
                total_duration REAL NOT NULL DEFAULT 0,
                total_file_size INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_video_group_entries_user_name
            ON video_group_entries(user_id, name);

            CREATE INDEX IF NOT EXISTS idx_video_group_entries_user_updated_at
            ON video_group_entries(user_id, updated_at DESC, created_at DESC);

            CREATE TABLE IF NOT EXISTS video_group_temp_uploads (
                temp_group_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                videos_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_video_group_temp_uploads_user
            ON video_group_temp_uploads(user_id, created_at DESC);

            CREATE TABLE IF NOT EXISTS content_safety_scans (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                source_type TEXT NOT NULL,
                source_id TEXT NOT NULL DEFAULT '',
                media_type TEXT NOT NULL DEFAULT '',
                file_path TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL,
                model_name TEXT NOT NULL DEFAULT '',
                device TEXT NOT NULL DEFAULT '',
                threshold REAL NOT NULL DEFAULT 0,
                score REAL NOT NULL DEFAULT 0,
                label TEXT NOT NULL DEFAULT '',
                sampled_frames INTEGER NOT NULL DEFAULT 0,
                duration_sec REAL NOT NULL DEFAULT 0,
                details_json TEXT NOT NULL DEFAULT '{}',
                error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_content_safety_scans_user_created
            ON content_safety_scans(user_id, created_at DESC);

            CREATE INDEX IF NOT EXISTS idx_content_safety_scans_source
            ON content_safety_scans(source_type, source_id, created_at DESC);

            CREATE INDEX IF NOT EXISTS idx_content_safety_scans_created
            ON content_safety_scans(created_at DESC, id DESC);

            CREATE INDEX IF NOT EXISTS idx_content_safety_scans_status_created
            ON content_safety_scans(status, created_at DESC, id DESC);

            CREATE TABLE IF NOT EXISTS content_safety_config_audit (
                id TEXT PRIMARY KEY,
                admin_user_id TEXT NOT NULL,
                admin_username TEXT NOT NULL DEFAULT '',
                action TEXT NOT NULL,
                previous_override_value TEXT NOT NULL DEFAULT '',
                new_override_value TEXT NOT NULL DEFAULT '',
                previous_enabled INTEGER NOT NULL,
                new_enabled INTEGER NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                ip_address TEXT NOT NULL DEFAULT '',
                user_agent TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_content_safety_config_audit_created
            ON content_safety_config_audit(created_at DESC);

            CREATE TRIGGER IF NOT EXISTS trg_content_safety_config_audit_no_update
            BEFORE UPDATE ON content_safety_config_audit
            BEGIN
                SELECT RAISE(ABORT, 'content safety config audit is append-only');
            END;

            CREATE TRIGGER IF NOT EXISTS trg_content_safety_config_audit_no_delete
            BEFORE DELETE ON content_safety_config_audit
            BEGIN
                SELECT RAISE(ABORT, 'content safety config audit is append-only');
            END;

            CREATE TABLE IF NOT EXISTS content_safety_runtime_policy_audit (
                id TEXT PRIMARY KEY,
                admin_user_id TEXT NOT NULL,
                admin_username TEXT NOT NULL DEFAULT '',
                action TEXT NOT NULL,
                previous_device_override TEXT NOT NULL DEFAULT '',
                new_device_override TEXT NOT NULL DEFAULT '',
                previous_gpu_idle_release_seconds_override TEXT NOT NULL DEFAULT '',
                new_gpu_idle_release_seconds_override TEXT NOT NULL DEFAULT '',
                previous_effective_device TEXT NOT NULL,
                new_effective_device TEXT NOT NULL,
                previous_effective_gpu_idle_release_seconds INTEGER NOT NULL,
                new_effective_gpu_idle_release_seconds INTEGER NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                ip_address TEXT NOT NULL DEFAULT '',
                user_agent TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_content_safety_runtime_policy_audit_created
            ON content_safety_runtime_policy_audit(created_at DESC);

            CREATE TRIGGER IF NOT EXISTS trg_content_safety_runtime_policy_audit_no_update
            BEFORE UPDATE ON content_safety_runtime_policy_audit
            BEGIN
                SELECT RAISE(ABORT, 'content safety runtime policy audit is append-only');
            END;

            CREATE TRIGGER IF NOT EXISTS trg_content_safety_runtime_policy_audit_no_delete
            BEFORE DELETE ON content_safety_runtime_policy_audit
            BEGIN
                SELECT RAISE(ABORT, 'content safety runtime policy audit is append-only');
            END;

            CREATE TABLE IF NOT EXISTS product_releases (
                id TEXT PRIMARY KEY,
                version TEXT NOT NULL UNIQUE,
                display_version TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'draft'
                    CHECK (status IN ('draft', 'validated', 'published', 'paused', 'replaced')),
                channel TEXT NOT NULL DEFAULT 'stable'
                    CHECK (channel IN ('stable', 'beta')),
                update_policy TEXT NOT NULL DEFAULT 'optional'
                    CHECK (update_policy IN ('optional', 'recommended', 'required')),
                min_supported_desktop_version TEXT NOT NULL DEFAULT '',
                force_after TEXT NOT NULL DEFAULT '',
                force_scope TEXT NOT NULL DEFAULT 'local_features'
                    CHECK (force_scope IN ('local_features', 'client')),
                staging_percentage INTEGER NOT NULL DEFAULT 100
                    CHECK (staging_percentage BETWEEN 0 AND 100),
                online_commit TEXT NOT NULL DEFAULT '',
                desktop_commit TEXT NOT NULL DEFAULT '',
                contains_desktop_update INTEGER NOT NULL DEFAULT 0
                    CHECK (contains_desktop_update IN (0, 1)),
                release_date TEXT NOT NULL DEFAULT '',
                validation_json TEXT NOT NULL DEFAULT '{}',
                created_by_actor_type TEXT NOT NULL DEFAULT 'admin'
                    CHECK (created_by_actor_type IN ('admin', 'codex', 'ci', 'migration', 'system')),
                created_by_actor_id TEXT NOT NULL DEFAULT '',
                created_by_actor_name TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                validated_at TEXT NOT NULL DEFAULT '',
                published_at TEXT NOT NULL DEFAULT '',
                paused_at TEXT NOT NULL DEFAULT '',
                replaced_at TEXT NOT NULL DEFAULT '',
                withdrawn_at TEXT NOT NULL DEFAULT ''
            );

            CREATE INDEX IF NOT EXISTS idx_product_releases_status_published
            ON product_releases(channel, status, datetime(published_at) DESC, id DESC);

            CREATE INDEX IF NOT EXISTS idx_product_releases_created
            ON product_releases(datetime(created_at) DESC, id DESC);

            CREATE TABLE IF NOT EXISTS product_release_entries (
                id TEXT PRIMARY KEY,
                release_id TEXT NOT NULL,
                section_title TEXT NOT NULL DEFAULT '',
                section_type TEXT NOT NULL DEFAULT 'other',
                scope TEXT NOT NULL DEFAULT 'all',
                title TEXT NOT NULL,
                detail TEXT NOT NULL DEFAULT '',
                section_order INTEGER NOT NULL DEFAULT 0,
                entry_order INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (release_id) REFERENCES product_releases(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_product_release_entries_order
            ON product_release_entries(release_id, section_order ASC, entry_order ASC, id ASC);

            -- Published release rows remain immutable audit truth.  Public-copy
            -- revisions are append-only so user-facing wording can be corrected
            -- without rewriting or deleting the original release record.
            CREATE TABLE IF NOT EXISTS product_release_public_overrides (
                id TEXT PRIMARY KEY,
                release_id TEXT NOT NULL,
                is_visible INTEGER NOT NULL DEFAULT 1
                    CHECK (is_visible IN (0, 1)),
                public_title TEXT,
                public_summary TEXT,
                reason TEXT NOT NULL DEFAULT '',
                actor_type TEXT NOT NULL DEFAULT 'system',
                actor_name TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY (release_id) REFERENCES product_releases(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_product_release_public_overrides_latest
            ON product_release_public_overrides(release_id, created_at DESC, id DESC);

            CREATE TRIGGER IF NOT EXISTS trg_product_release_public_overrides_no_update
            BEFORE UPDATE ON product_release_public_overrides
            BEGIN
                SELECT RAISE(ABORT, 'release public overrides are append-only');
            END;

            CREATE TRIGGER IF NOT EXISTS trg_product_release_public_overrides_no_delete
            BEFORE DELETE ON product_release_public_overrides
            BEGIN
                SELECT RAISE(ABORT, 'release public overrides are append-only');
            END;

            CREATE TABLE IF NOT EXISTS product_release_entry_public_overrides (
                id TEXT PRIMARY KEY,
                entry_id TEXT NOT NULL,
                is_visible INTEGER NOT NULL DEFAULT 1
                    CHECK (is_visible IN (0, 1)),
                public_section_title TEXT,
                public_section_type TEXT,
                public_title TEXT,
                public_detail TEXT,
                reason TEXT NOT NULL DEFAULT '',
                actor_type TEXT NOT NULL DEFAULT 'system',
                actor_name TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY (entry_id) REFERENCES product_release_entries(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_product_release_entry_public_overrides_latest
            ON product_release_entry_public_overrides(entry_id, created_at DESC, id DESC);

            CREATE TRIGGER IF NOT EXISTS trg_product_release_entry_public_overrides_no_update
            BEFORE UPDATE ON product_release_entry_public_overrides
            BEGIN
                SELECT RAISE(ABORT, 'release entry public overrides are append-only');
            END;

            CREATE TRIGGER IF NOT EXISTS trg_product_release_entry_public_overrides_no_delete
            BEFORE DELETE ON product_release_entry_public_overrides
            BEGIN
                SELECT RAISE(ABORT, 'release entry public overrides are append-only');
            END;

            CREATE TABLE IF NOT EXISTS desktop_releases (
                id TEXT PRIMARY KEY,
                release_id TEXT NOT NULL,
                desktop_version TEXT NOT NULL,
                platform TEXT NOT NULL DEFAULT 'windows',
                architecture TEXT NOT NULL DEFAULT 'x64',
                installer_path TEXT NOT NULL,
                installer_filename TEXT NOT NULL,
                installer_size INTEGER NOT NULL DEFAULT 0 CHECK (installer_size >= 0),
                installer_sha256 TEXT NOT NULL DEFAULT '',
                installer_sha512 TEXT NOT NULL DEFAULT '',
                installer_url TEXT NOT NULL DEFAULT '',
                blockmap_path TEXT NOT NULL DEFAULT '',
                blockmap_size INTEGER NOT NULL DEFAULT 0 CHECK (blockmap_size >= 0),
                blockmap_sha512 TEXT NOT NULL DEFAULT '',
                blockmap_url TEXT NOT NULL DEFAULT '',
                metadata_path TEXT NOT NULL DEFAULT '',
                metadata_url TEXT NOT NULL DEFAULT '',
                signature_status TEXT NOT NULL DEFAULT 'unknown'
                    CHECK (signature_status IN ('unknown', 'unsigned', 'valid', 'invalid')),
                signer_subject TEXT NOT NULL DEFAULT '',
                validation_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (release_id, platform, architecture),
                UNIQUE (platform, architecture, desktop_version),
                FOREIGN KEY (release_id) REFERENCES product_releases(id) ON DELETE RESTRICT
            );

            CREATE INDEX IF NOT EXISTS idx_desktop_releases_version
            ON desktop_releases(platform, architecture, desktop_version);

            CREATE TRIGGER IF NOT EXISTS trg_product_releases_published_identity_immutable
            BEFORE UPDATE ON product_releases
            WHEN OLD.status IN ('published', 'paused', 'replaced') AND (
                NEW.version IS NOT OLD.version OR
                NEW.display_version IS NOT OLD.display_version OR
                NEW.title IS NOT OLD.title OR
                NEW.summary IS NOT OLD.summary OR
                NEW.channel IS NOT OLD.channel OR
                NEW.online_commit IS NOT OLD.online_commit OR
                NEW.desktop_commit IS NOT OLD.desktop_commit OR
                NEW.contains_desktop_update IS NOT OLD.contains_desktop_update OR
                NEW.release_date IS NOT OLD.release_date
            )
            BEGIN
                SELECT RAISE(ABORT, 'published release identity is immutable');
            END;

            CREATE TRIGGER IF NOT EXISTS trg_product_release_entries_locked_update
            BEFORE UPDATE ON product_release_entries
            WHEN EXISTS (
                SELECT 1 FROM product_releases
                WHERE id = OLD.release_id AND status != 'draft'
            )
            BEGIN
                SELECT RAISE(ABORT, 'validated or published release entries are immutable');
            END;

            CREATE TRIGGER IF NOT EXISTS trg_product_release_entries_locked_delete
            BEFORE DELETE ON product_release_entries
            WHEN EXISTS (
                SELECT 1 FROM product_releases
                WHERE id = OLD.release_id AND status != 'draft'
            )
            BEGIN
                SELECT RAISE(ABORT, 'validated or published release entries are immutable');
            END;

            CREATE TRIGGER IF NOT EXISTS trg_desktop_releases_published_update
            BEFORE UPDATE ON desktop_releases
            WHEN EXISTS (
                SELECT 1 FROM product_releases
                WHERE id = OLD.release_id AND status IN ('published', 'paused', 'replaced')
            )
            BEGIN
                SELECT RAISE(ABORT, 'published desktop artifact is immutable');
            END;

            CREATE TRIGGER IF NOT EXISTS trg_desktop_releases_published_delete
            BEFORE DELETE ON desktop_releases
            WHEN EXISTS (
                SELECT 1 FROM product_releases
                WHERE id = OLD.release_id AND status IN ('published', 'paused', 'replaced')
            )
            BEGIN
                SELECT RAISE(ABORT, 'published desktop artifact is immutable');
            END;

            CREATE TABLE IF NOT EXISTS desktop_release_audits (
                id TEXT PRIMARY KEY,
                release_id TEXT NOT NULL DEFAULT '',
                desktop_release_id TEXT NOT NULL DEFAULT '',
                actor_type TEXT NOT NULL,
                actor_id TEXT NOT NULL DEFAULT '',
                actor_name TEXT NOT NULL DEFAULT '',
                action TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                before_json TEXT NOT NULL DEFAULT '{}',
                after_json TEXT NOT NULL DEFAULT '{}',
                git_commit TEXT NOT NULL DEFAULT '',
                ip_address TEXT NOT NULL DEFAULT '',
                user_agent TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_desktop_release_audits_release
            ON desktop_release_audits(release_id, datetime(created_at) DESC, id DESC);

            CREATE INDEX IF NOT EXISTS idx_desktop_release_audits_created
            ON desktop_release_audits(datetime(created_at) DESC, id DESC);

            CREATE TRIGGER IF NOT EXISTS trg_desktop_release_audits_no_update
            BEFORE UPDATE ON desktop_release_audits
            BEGIN
                SELECT RAISE(ABORT, 'desktop release audits are append-only');
            END;

            CREATE TRIGGER IF NOT EXISTS trg_desktop_release_audits_no_delete
            BEFORE DELETE ON desktop_release_audits
            BEGIN
                SELECT RAISE(ABORT, 'desktop release audits are append-only');
            END;

            CREATE TABLE IF NOT EXISTS desktop_update_events (
                id TEXT PRIMARY KEY,
                installation_id_hash TEXT NOT NULL DEFAULT '',
                from_version TEXT NOT NULL DEFAULT '',
                to_version TEXT NOT NULL DEFAULT '',
                event TEXT NOT NULL,
                error_code TEXT NOT NULL DEFAULT '',
                error_summary TEXT NOT NULL DEFAULT '',
                occurred_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_desktop_update_events_target
            ON desktop_update_events(to_version, event, datetime(occurred_at) DESC, id DESC);

            CREATE TABLE IF NOT EXISTS desktop_update_event_dedup (
                idempotency_key TEXT PRIMARY KEY,
                event_id TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS desktop_update_event_rate_limits (
                bucket_key TEXT NOT NULL,
                window_start TEXT NOT NULL,
                event_count INTEGER NOT NULL DEFAULT 0 CHECK (event_count >= 0),
                PRIMARY KEY (bucket_key, window_start)
            );

            CREATE TABLE IF NOT EXISTS workflow_presets (
                preset_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                source_project_name TEXT NOT NULL DEFAULT '',
                snapshot_json TEXT NOT NULL,
                version INTEGER NOT NULL DEFAULT 0 CHECK (version >= 0),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (preset_id, user_id)
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_workflow_presets_user_name
            ON workflow_presets(user_id, name);

            CREATE INDEX IF NOT EXISTS idx_workflow_presets_user_updated
            ON workflow_presets(user_id, updated_at DESC, preset_id DESC);

            CREATE TABLE IF NOT EXISTS workflow_runs (
                run_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                name TEXT NOT NULL DEFAULT '',
                preset_id TEXT,
                preset_name TEXT NOT NULL DEFAULT '',
                client_request_id TEXT NOT NULL DEFAULT '',
                preset_snapshot_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK (status IN ('active', 'paused', 'completed', 'failed', 'cancelled')),
                item_total INTEGER NOT NULL CHECK (item_total BETWEEN 1 AND 20),
                item_pending INTEGER NOT NULL DEFAULT 0 CHECK (item_pending >= 0),
                item_running INTEGER NOT NULL DEFAULT 0 CHECK (item_running >= 0),
                item_done INTEGER NOT NULL DEFAULT 0 CHECK (item_done >= 0),
                item_failed INTEGER NOT NULL DEFAULT 0 CHECK (item_failed >= 0),
                item_paused INTEGER NOT NULL DEFAULT 0 CHECK (item_paused >= 0),
                item_cancelled INTEGER NOT NULL DEFAULT 0 CHECK (item_cancelled >= 0),
                cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK (cancel_requested IN (0, 1)),
                cancel_reason TEXT NOT NULL DEFAULT '',
                cancelled_at TEXT NOT NULL DEFAULT '',
                completed_at TEXT NOT NULL DEFAULT '',
                failed_at TEXT NOT NULL DEFAULT '',
                archived_at TEXT NOT NULL DEFAULT '',
                deleted_at TEXT NOT NULL DEFAULT '',
                version INTEGER NOT NULL DEFAULT 0 CHECK (version >= 0),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (
                    item_pending + item_running + item_done + item_failed + item_paused + item_cancelled
                    = item_total
                ),
                UNIQUE (run_id, user_id),
                FOREIGN KEY (preset_id) REFERENCES workflow_presets(preset_id) ON DELETE SET NULL
            );

            CREATE INDEX IF NOT EXISTS idx_workflow_runs_user_status_updated
            ON workflow_runs(user_id, status, updated_at DESC, run_id DESC);

            CREATE INDEX IF NOT EXISTS idx_workflow_runs_preset
            ON workflow_runs(preset_id, created_at DESC);

            CREATE TABLE IF NOT EXISTS workflow_run_items (
                item_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                item_index INTEGER NOT NULL CHECK (item_index BETWEEN 0 AND 19),
                project_name TEXT NOT NULL,
                copy_text TEXT NOT NULL,
                generated_title TEXT NOT NULL DEFAULT '',
                current_step INTEGER NOT NULL DEFAULT 1 CHECK (current_step BETWEEN 1 AND 7),
                current_phase TEXT NOT NULL DEFAULT 'copy_persist',
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'running', 'paused', 'failed', 'completed', 'cancelled')),
                failed_step INTEGER CHECK (failed_step IS NULL OR failed_step BETWEEN 1 AND 7),
                failed_phase TEXT NOT NULL DEFAULT '',
                error_summary TEXT NOT NULL DEFAULT '',
                retry_blocked INTEGER NOT NULL DEFAULT 0 CHECK (retry_blocked IN (0, 1)),
                failure_code TEXT NOT NULL DEFAULT '',
                current_task_id TEXT NOT NULL DEFAULT '',
                task_bound_at TEXT NOT NULL DEFAULT '',
                attempt INTEGER NOT NULL DEFAULT 0 CHECK (attempt >= 0),
                forbidden_rewrite_count INTEGER NOT NULL DEFAULT 0 CHECK (forbidden_rewrite_count >= 0),
                version INTEGER NOT NULL DEFAULT 0 CHECK (version >= 0),
                pause_requested INTEGER NOT NULL DEFAULT 0 CHECK (pause_requested IN (0, 1)),
                pause_reason TEXT NOT NULL DEFAULT '',
                paused_at TEXT NOT NULL DEFAULT '',
                cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK (cancel_requested IN (0, 1)),
                cancel_reason TEXT NOT NULL DEFAULT '',
                cancelled_at TEXT NOT NULL DEFAULT '',
                takeover_requested INTEGER NOT NULL DEFAULT 0 CHECK (takeover_requested IN (0, 1)),
                takeover_at TEXT NOT NULL DEFAULT '',
                completed_at TEXT NOT NULL DEFAULT '',
                failed_at TEXT NOT NULL DEFAULT '',
                finalized_at TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (run_id, item_index),
                UNIQUE (user_id, project_name),
                FOREIGN KEY (run_id, user_id)
                    REFERENCES workflow_runs(run_id, user_id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_workflow_items_run_order
            ON workflow_run_items(run_id, item_index ASC);

            CREATE INDEX IF NOT EXISTS idx_workflow_items_user_status_updated
            ON workflow_run_items(user_id, status, updated_at DESC, item_id DESC);

            CREATE INDEX IF NOT EXISTS idx_workflow_items_user_project
            ON workflow_run_items(user_id, project_name);

            CREATE INDEX IF NOT EXISTS idx_workflow_items_current_task
            ON workflow_run_items(current_task_id)
            WHERE current_task_id != '';

            CREATE TABLE IF NOT EXISTS project_write_leases (
                lease_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                project_name TEXT NOT NULL,
                owner_id TEXT NOT NULL DEFAULT '',
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (user_id, project_name)
            );

            CREATE INDEX IF NOT EXISTS idx_project_write_leases_expiry
            ON project_write_leases(expires_at);
            """
        )
        _ensure_auth_session_ids(conn)
        _ensure_table_columns(
            conn,
            "product_releases",
            {
                "withdrawn_at": "TEXT NOT NULL DEFAULT ''",
            },
        )
        _ensure_table_columns(
            conn,
            "workflow_runs",
            {
                "client_request_id": "TEXT NOT NULL DEFAULT ''",
                "failed_at": "TEXT NOT NULL DEFAULT ''",
                "archived_at": "TEXT NOT NULL DEFAULT ''",
                "deleted_at": "TEXT NOT NULL DEFAULT ''",
            },
        )
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_workflow_runs_user_client_request
            ON workflow_runs(user_id, client_request_id)
            WHERE client_request_id != ''
            """
        )
        _ensure_table_columns(
            conn,
            "workflow_run_items",
            {
                "retry_blocked": "INTEGER NOT NULL DEFAULT 0 CHECK (retry_blocked IN (0, 1))",
                "failure_code": "TEXT NOT NULL DEFAULT ''",
                "finalized_at": "TEXT NOT NULL DEFAULT ''",
                "forbidden_rewrite_count": "INTEGER NOT NULL DEFAULT 0 CHECK (forbidden_rewrite_count >= 0)",
                "pause_requested": "INTEGER NOT NULL DEFAULT 0 CHECK (pause_requested IN (0, 1))",
                "pause_reason": "TEXT NOT NULL DEFAULT ''",
                "paused_at": "TEXT NOT NULL DEFAULT ''",
                "failed_at": "TEXT NOT NULL DEFAULT ''",
            },
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_workflow_runs_user_visibility_updated
            ON workflow_runs(user_id, deleted_at, archived_at, status, updated_at DESC, run_id DESC)
            """
        )
        _ensure_table_columns(
            conn,
            "async_tasks",
            {
                "queue_name": "TEXT NOT NULL DEFAULT 'default'",
                "handler_name": "TEXT NOT NULL DEFAULT ''",
                "payload_json": "TEXT NOT NULL DEFAULT '{}'",
                "priority": "INTEGER NOT NULL DEFAULT 0",
                "worker_id": "TEXT NOT NULL DEFAULT ''",
                "lease_expires_at": "TEXT NOT NULL DEFAULT ''",
                "started_at": "TEXT NOT NULL DEFAULT ''",
                "finished_at": "TEXT NOT NULL DEFAULT ''",
                "attempts": "INTEGER NOT NULL DEFAULT 0",
                "max_attempts": "INTEGER NOT NULL DEFAULT 1",
                "idempotency_key": "TEXT NOT NULL DEFAULT ''",
                "admission_counted": "INTEGER NOT NULL DEFAULT 1",
                "fair_cost_estimate": "REAL NOT NULL DEFAULT 0",
                "fair_claim_started_at": "TEXT NOT NULL DEFAULT ''",
                "scheduler_delay_seconds": "REAL NOT NULL DEFAULT 0",
                "effective_priority": "INTEGER NOT NULL DEFAULT 0",
            },
        )
        _ensure_table_columns(
            conn,
            "project_steps",
            {
                "user_id": "TEXT NOT NULL DEFAULT 'default_user'",
            },
        )
        conn.execute(
            """
            UPDATE project_steps
            SET user_id = COALESCE((SELECT user_id FROM projects WHERE projects.id = project_steps.project_id), user_id)
            WHERE user_id = '' OR user_id = 'default_user'
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_project_steps_user_updated_at
            ON project_steps(user_id, datetime(updated_at) DESC)
            """
        )
        conn.execute("DROP INDEX IF EXISTS idx_legal_acceptances_request_document")
        conn.execute(
            """
            CREATE UNIQUE INDEX idx_legal_acceptances_request_document
            ON legal_acceptances(user_id, request_id, document_id)
            """
        )
        _ensure_table_columns(
            conn,
            "project_files",
            {
                "user_id": "TEXT NOT NULL DEFAULT 'default_user'",
            },
        )
        conn.execute(
            """
            UPDATE project_files
            SET user_id = COALESCE((SELECT user_id FROM projects WHERE projects.id = project_files.project_id), user_id)
            WHERE user_id = '' OR user_id = 'default_user'
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_project_files_user_step
            ON project_files(user_id, step_key, datetime(updated_at) DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_async_tasks_queue_status
            ON async_tasks(queue_name, status, priority DESC, datetime(created_at) ASC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_async_tasks_status_updated
            ON async_tasks(status, datetime(updated_at) DESC)
            """
        )
        conn.executescript(
            """
            CREATE INDEX IF NOT EXISTS idx_async_tasks_user_idempotency_active
            ON async_tasks(user_id, idempotency_key, status)
            WHERE idempotency_key != '';

            CREATE INDEX IF NOT EXISTS idx_async_tasks_queue_user_status_created
            ON async_tasks(queue_name, user_id, status, datetime(created_at) ASC);

            CREATE INDEX IF NOT EXISTS idx_async_tasks_user_admission_created
            ON async_tasks(user_id, admission_counted, datetime(created_at) DESC);

            CREATE INDEX IF NOT EXISTS idx_async_tasks_queue_started_delay
            ON async_tasks(queue_name, started_at DESC)
            WHERE scheduler_delay_seconds > 0;

            CREATE TABLE IF NOT EXISTS task_queue_user_state (
                queue_name TEXT NOT NULL,
                user_id TEXT NOT NULL,
                virtual_runtime REAL NOT NULL DEFAULT 0,
                claimed_count INTEGER NOT NULL DEFAULT 0,
                completed_count INTEGER NOT NULL DEFAULT 0,
                total_runtime_seconds REAL NOT NULL DEFAULT 0,
                consecutive_claims INTEGER NOT NULL DEFAULT 0,
                max_consecutive_claims INTEGER NOT NULL DEFAULT 0,
                throttled_submissions INTEGER NOT NULL DEFAULT 0,
                last_claimed_at TEXT NOT NULL DEFAULT '',
                last_completed_at TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL,
                PRIMARY KEY (queue_name, user_id)
            );

            CREATE INDEX IF NOT EXISTS idx_task_queue_user_state_queue_vruntime
            ON task_queue_user_state(queue_name, virtual_runtime ASC, last_claimed_at ASC);

            CREATE TABLE IF NOT EXISTS task_type_runtime_stats (
                queue_name TEXT NOT NULL,
                task_type TEXT NOT NULL,
                sample_count INTEGER NOT NULL DEFAULT 0,
                total_runtime_seconds REAL NOT NULL DEFAULT 0,
                ewma_runtime_seconds REAL NOT NULL DEFAULT 0,
                min_runtime_seconds REAL NOT NULL DEFAULT 0,
                max_runtime_seconds REAL NOT NULL DEFAULT 0,
                last_runtime_seconds REAL NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (queue_name, task_type)
            );
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS async_task_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT NOT NULL,
                user_id TEXT NOT NULL DEFAULT 'default_user',
                project_name TEXT NOT NULL DEFAULT '',
                step_key TEXT NOT NULL DEFAULT '',
                task_type TEXT NOT NULL DEFAULT '',
                queue_name TEXT NOT NULL DEFAULT '',
                worker_id TEXT NOT NULL DEFAULT '',
                event TEXT NOT NULL,
                message TEXT NOT NULL DEFAULT '',
                detail TEXT NOT NULL DEFAULT '',
                level TEXT NOT NULL DEFAULT 'user',
                stage TEXT NOT NULL DEFAULT '',
                fields_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_async_task_events_task_created
            ON async_task_events(task_id, id ASC)
            """
        )
        _ensure_async_task_events_user_index(conn)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS gpu_task_slots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                worker_id TEXT NOT NULL,
                task_id TEXT NOT NULL DEFAULT '',
                task_attempt INTEGER NOT NULL DEFAULT 0,
                claim_token TEXT NOT NULL DEFAULT '',
                task_kind TEXT NOT NULL DEFAULT 'other',
                model_family TEXT NOT NULL DEFAULT '',
                gpu_index TEXT NOT NULL DEFAULT '0',
                memory_reservation_mb INTEGER NOT NULL DEFAULT 0,
                memory_reservation_realized INTEGER NOT NULL DEFAULT 1,
                acquired_at TEXT NOT NULL,
                lease_expires_at TEXT NOT NULL
            )
            """
        )
        _ensure_table_columns(
            conn,
            "gpu_task_slots",
            {
                "task_attempt": "INTEGER NOT NULL DEFAULT 0",
                "claim_token": "TEXT NOT NULL DEFAULT ''",
                "model_family": "TEXT NOT NULL DEFAULT ''",
                "memory_reservation_mb": "INTEGER NOT NULL DEFAULT 0",
                "memory_reservation_realized": "INTEGER NOT NULL DEFAULT 1",
            },
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_gpu_task_slots_gpu_lease
            ON gpu_task_slots(gpu_index, datetime(lease_expires_at))
            """
        )
        _ensure_table_columns(
            conn,
            "benchmark_libraries",
            {
                "user_id": "TEXT NOT NULL DEFAULT 'default_user'",
            },
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_benchmark_libraries_user_updated_at
            ON benchmark_libraries(user_id, datetime(updated_at) DESC, datetime(created_at) DESC)
            """
        )
        _ensure_table_columns(
            conn,
            "style_templates",
            {
                "user_id": "TEXT NOT NULL DEFAULT 'default_user'",
            },
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_style_templates_user_updated_at
            ON style_templates(user_id, datetime(updated_at) DESC, datetime(created_at) DESC)
            """
        )
        _ensure_table_columns(
            conn,
            "subtitle_templates",
            {
                "user_id": "TEXT NOT NULL DEFAULT 'default_user'",
                "description": "TEXT NOT NULL DEFAULT ''",
                "style_json": "TEXT NOT NULL DEFAULT '{}'",
                "preview_mode": "TEXT NOT NULL DEFAULT 'standard'",
                "preview_video_path": "TEXT NOT NULL DEFAULT ''",
                "preview_cover_path": "TEXT NOT NULL DEFAULT ''",
                "preview_srt_path": "TEXT NOT NULL DEFAULT ''",
                "preview_title_text": "TEXT NOT NULL DEFAULT ''",
                "preview_duration_sec": "REAL NOT NULL DEFAULT 0",
                "is_default": "INTEGER NOT NULL DEFAULT 0",
                "is_system": "INTEGER NOT NULL DEFAULT 0",
                "created_at": "TEXT NOT NULL DEFAULT ''",
                "updated_at": "TEXT NOT NULL DEFAULT ''",
            },
        )
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_subtitle_templates_user_name
            ON subtitle_templates(user_id, name)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_subtitle_templates_user_updated_at
            ON subtitle_templates(user_id, is_default DESC, datetime(updated_at) DESC, datetime(created_at) DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_subtitle_templates_user_system
            ON subtitle_templates(user_id, is_system)
            """
        )
        _ensure_table_columns(
            conn,
            "subtitle_presets",
            {
                "user_id": "TEXT NOT NULL DEFAULT 'default_user'",
                "preset_id": "TEXT NOT NULL DEFAULT ''",
                "name": "TEXT NOT NULL DEFAULT ''",
                "description": "TEXT NOT NULL DEFAULT ''",
                "style_json": "TEXT NOT NULL DEFAULT '{}'",
                "created_at": "TEXT NOT NULL DEFAULT ''",
                "updated_at": "TEXT NOT NULL DEFAULT ''",
            },
        )
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_subtitle_presets_user_preset
            ON subtitle_presets(user_id, preset_id)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_subtitle_presets_user_updated_at
            ON subtitle_presets(user_id, datetime(updated_at) DESC, preset_id ASC)
            """
        )
        _ensure_table_columns(
            conn,
            "cover_templates",
            {
                "user_id": "TEXT NOT NULL DEFAULT 'default_user'",
                "description": "TEXT NOT NULL DEFAULT ''",
                "style_json": "TEXT NOT NULL DEFAULT '{}'",
                "source_mode": "TEXT NOT NULL DEFAULT 'clean_first_frame'",
                "custom_cover_mode": "TEXT NOT NULL DEFAULT 'overlay_text'",
                "cover_image_path": "TEXT NOT NULL DEFAULT ''",
                "preview_title_text": "TEXT NOT NULL DEFAULT ''",
                "preview_class_name": "TEXT NOT NULL DEFAULT ''",
                "composition_template": "TEXT NOT NULL DEFAULT 'classic-title'",
                "is_default": "INTEGER NOT NULL DEFAULT 0",
                "is_system": "INTEGER NOT NULL DEFAULT 0",
                "created_at": "TEXT NOT NULL DEFAULT ''",
                "updated_at": "TEXT NOT NULL DEFAULT ''",
            },
        )
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_cover_templates_user_name
            ON cover_templates(user_id, name)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_cover_templates_user_updated_at
            ON cover_templates(user_id, is_default DESC, datetime(updated_at) DESC, datetime(created_at) DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_cover_templates_user_system
            ON cover_templates(user_id, is_system)
            """
        )
        _ensure_table_columns(
            conn,
            "rewrite_templates",
            {
                "user_id": "TEXT NOT NULL DEFAULT 'default_user'",
            },
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_rewrite_templates_user_updated_at
            ON rewrite_templates(user_id, is_system DESC, datetime(updated_at) DESC, name ASC)
            """
        )
        _ensure_table_columns(
            conn,
            "publish_accounts",
            {
                "user_id": "TEXT NOT NULL DEFAULT 'default_user'",
            },
        )
        conn.execute("DROP INDEX IF EXISTS idx_publish_accounts_platform_name")
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_publish_accounts_user_platform_name
            ON publish_accounts(user_id, platform, account_name)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_publish_accounts_user_updated_at
            ON publish_accounts(user_id, datetime(updated_at) DESC, datetime(created_at) DESC)
            """
        )
        _ensure_table_columns(
            conn,
            "material_libraries",
            {
                "user_id": "TEXT NOT NULL DEFAULT 'default_user'",
            },
        )
        conn.execute("DROP INDEX IF EXISTS idx_material_libraries_updated_at")
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_material_libraries_user_name
            ON material_libraries(user_id, name)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_material_libraries_user_updated_at
            ON material_libraries(user_id, datetime(updated_at) DESC, datetime(created_at) DESC)
            """
        )
        _ensure_table_columns(
            conn,
            "material_assets",
            {
                "user_id": "TEXT NOT NULL DEFAULT 'default_user'",
            },
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_material_assets_user_library_updated_at
            ON material_assets(user_id, library_id, datetime(updated_at) DESC, datetime(created_at) DESC)
            """
        )
        _ensure_table_columns(
            conn,
            "material_assets",
            {
                "analysis_last_error": "TEXT NOT NULL DEFAULT ''",
                "analysis_last_failed_at": "TEXT NOT NULL DEFAULT ''",
            },
        )
        _ensure_table_columns(
            conn,
            "video_assets",
            {
                "user_id": "TEXT NOT NULL DEFAULT 'default_user'",
            },
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_video_assets_user_kind
            ON video_assets(user_id, kind, updated_at DESC)
            """
        )
        _ensure_table_columns(
            conn,
            "voice_library_entries",
            {
                "user_id": "TEXT NOT NULL DEFAULT 'default_user'",
                "tts_reference_audio_path": "TEXT NOT NULL DEFAULT ''",
                "tts_reference_text": "TEXT NOT NULL DEFAULT ''",
                "tts_reference_duration": "REAL NOT NULL DEFAULT 0",
            },
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_voice_library_entries_user_updated_at
            ON voice_library_entries(user_id, datetime(updated_at) DESC, datetime(created_at) DESC)
            """
        )
        _ensure_table_columns(
            conn,
            "emotion_reference_entries",
            {
                "user_id": "TEXT NOT NULL DEFAULT 'default_user'",
            },
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_emotion_reference_entries_user_updated_at
            ON emotion_reference_entries(user_id, datetime(updated_at) DESC, datetime(created_at) DESC)
            """
        )
        _seed_legal_documents(conn)
        _migrate_legacy_legal_acceptances(conn)
        _encrypt_sensitive_payload_columns(conn)


def _seed_legal_documents(conn: sqlite3.Connection) -> None:
    """Idempotently seed immutable approved document snapshots."""

    import hashlib

    from app.core.legal_documents import (
        get_current_legal_version,
        get_current_legal_document_seeds,
        get_legal_document_seeds,
    )

    current_version = get_current_legal_version()
    current_seeds = get_current_legal_document_seeds()
    current_keys = {item.document_key for item in current_seeds}
    for seed in get_legal_document_seeds():
        content_json = seed.normalized_content_json()
        content_sha256 = seed.content_sha256()
        document_id = "legal_doc_" + hashlib.sha256(
            f"{seed.document_key}\0{seed.version}".encode("utf-8")
        ).hexdigest()[:32]
        existing = conn.execute(
            "SELECT * FROM legal_documents WHERE document_key = ? AND version = ?",
            (seed.document_key, seed.version),
        ).fetchone()
        immutable_values = {
            "id": document_id,
            "category": seed.category,
            "title": seed.title,
            "subtitle": seed.subtitle,
            "content_json": content_json,
            "content_sha256": content_sha256,
            "effective_at": seed.effective_at,
            "published_at": seed.published_at,
            "sort_order": seed.sort_order,
            "created_at": seed.created_at,
        }
        if existing is not None:
            mismatched = [
                key
                for key, value in immutable_values.items()
                if str(existing[key] or "") != str(value)
            ]
            if mismatched:
                joined = ", ".join(mismatched)
                raise RuntimeError(
                    f"Legal document {seed.document_key}@{seed.version} changed immutable fields: {joined}"
                )
            continue
        conn.execute(
            """
            INSERT INTO legal_documents (
                id, document_key, version, category, title, subtitle,
                content_json, content_sha256, status, required_for_session,
                sort_order, effective_at, published_at, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                document_id,
                seed.document_key,
                seed.version,
                seed.category,
                seed.title,
                seed.subtitle,
                content_json,
                content_sha256,
                "draft",
                0,
                seed.sort_order,
                seed.effective_at,
                seed.published_at,
                seed.created_at,
            ),
        )

    placeholders = ", ".join("?" for _ in current_keys)
    conn.execute(
        f"""
        UPDATE legal_documents
        SET status = 'retired', required_for_session = 0
        WHERE category = 'legal'
          AND status = 'active'
          AND (version <> ? OR document_key NOT IN ({placeholders}))
        """,
        (current_version, *sorted(current_keys)),
    )
    for seed in current_seeds:
        conn.execute(
            """
            UPDATE legal_documents
            SET status = 'retired', required_for_session = 0
            WHERE document_key = ? AND version <> ? AND status = 'active'
            """,
            (seed.document_key, seed.version),
        )
        conn.execute(
            """
            UPDATE legal_documents
            SET status = 'active', required_for_session = ?, sort_order = ?,
                effective_at = ?
            WHERE document_key = ? AND version = ?
            """,
            (
                1 if seed.required_for_session else 0,
                seed.sort_order,
                seed.effective_at,
                seed.document_key,
                seed.version,
            ),
        )


def _ensure_async_task_events_user_index(conn: sqlite3.Connection) -> None:
    """Replace the cross-version expression index with the query-aligned index."""

    conn.execute("DROP INDEX IF EXISTS idx_async_task_events_user_created")

    index_rows = conn.execute(
        "PRAGMA index_xinfo('idx_async_task_events_user_id')"
    ).fetchall()
    key_columns = [
        (str(row[2] or ""), int(row[3] or 0))
        for row in index_rows
        if int(row[5] or 0) == 1
    ]
    if key_columns and key_columns != [("user_id", 0), ("id", 1)]:
        conn.execute("DROP INDEX IF EXISTS idx_async_task_events_user_id")

    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_async_task_events_user_id
        ON async_task_events(user_id, id DESC)
        """
    )


def _migrate_legacy_legal_acceptances(conn: sqlite3.Connection) -> None:
    """Copy the old auth_users agreement summary into the append-only ledger."""

    import hashlib
    import json

    rows = conn.execute(
        """
        SELECT
            id,
            created_at,
            legal_agreement_version,
            legal_agreement_accepted_at,
            legal_agreement_ip,
            legal_agreement_user_agent
        FROM auth_users
        WHERE legal_agreement_version <> ''
          AND legal_agreement_accepted_at <> ''
        """
    ).fetchall()
    for row in rows:
        user_id = str(row["id"] or "")
        version = str(row["legal_agreement_version"] or "")
        accepted_at = str(row["legal_agreement_accepted_at"] or row["created_at"] or "")
        request_id = f"legacy:{user_id}:{version}"[:200]
        for document_key in ("terms", "privacy", "ai-compliance"):
            document = conn.execute(
                """
                SELECT id, content_sha256
                FROM legal_documents
                WHERE document_key = ? AND version = ?
                """,
                (document_key, version),
            ).fetchone()
            if document is None:
                continue
            existing_acceptance = conn.execute(
                """
                SELECT 1
                FROM legal_acceptances
                WHERE user_id = ? AND document_id = ?
                LIMIT 1
                """,
                (user_id, str(document["id"])),
            ).fetchone()
            if existing_acceptance is not None:
                continue
            seed = f"{user_id}\0{document_key}\0{version}\0{accepted_at}"
            acceptance_id = "legal_" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:32]
            metadata = {
                "migrated_from": "auth_users",
                "evidence_level": "legacy_summary",
                "content_hash_source": "reconstructed_from_seed_at_migration",
            }
            conn.execute(
                """
                INSERT OR IGNORE INTO legal_acceptances (
                    id, user_id, document_id, document_key, document_version,
                    content_sha256, category, accepted_at, ip_address,
                    user_agent, request_id, scene, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, 'legal', ?, ?, ?, ?, ?, ?)
                """,
                (
                    acceptance_id,
                    user_id,
                    str(document["id"]),
                    document_key,
                    version,
                    str(document["content_sha256"]),
                    accepted_at,
                    str(row["legal_agreement_ip"] or "")[:80],
                    str(row["legal_agreement_user_agent"] or "")[:300],
                    request_id,
                    "legacy_registration_migration",
                    json.dumps(metadata, ensure_ascii=False, separators=(",", ":")),
                ),
            )


def _encrypt_sensitive_payload_columns(conn: sqlite3.Connection) -> None:
    try:
        from app.core.sensitive_crypto import (
            encryption_configured,
            encrypt_sensitive_text,
            is_encrypted_sensitive_text,
        )
    except Exception:
        return

    if not encryption_configured():
        return

    for row in conn.execute(
        """
        SELECT user_id, payload_json
        FROM general_settings_configs
        WHERE payload_json <> ''
        """
    ).fetchall():
        payload_json = str(row["payload_json"] or "")
        if is_encrypted_sensitive_text(payload_json):
            continue
        conn.execute(
            """
            UPDATE general_settings_configs
            SET payload_json = ?, updated_at = datetime('now')
            WHERE user_id = ?
            """,
            (encrypt_sensitive_text(payload_json), str(row["user_id"] or "")),
        )

    for row in conn.execute(
        """
        SELECT id, storage_state_json
        FROM publish_accounts
        WHERE storage_state_json <> ''
        """
    ).fetchall():
        storage_state_json = str(row["storage_state_json"] or "")
        if is_encrypted_sensitive_text(storage_state_json):
            continue
        conn.execute(
            """
            UPDATE publish_accounts
            SET storage_state_json = ?, updated_at = datetime('now')
            WHERE id = ?
            """,
            (encrypt_sensitive_text(storage_state_json), str(row["id"] or "")),
        )


def _ensure_existing_multi_user_columns(conn: sqlite3.Connection) -> None:
    _ensure_existing_table_columns(
        conn,
        "auth_users",
        {
            "legal_agreement_version": "TEXT NOT NULL DEFAULT ''",
            "legal_agreement_accepted_at": "TEXT NOT NULL DEFAULT ''",
            "legal_agreement_ip": "TEXT NOT NULL DEFAULT ''",
            "legal_agreement_user_agent": "TEXT NOT NULL DEFAULT ''",
        },
    )
    _ensure_existing_table_columns(
        conn,
        "auth_sessions",
        {
            "session_id": "TEXT NOT NULL DEFAULT ''",
        },
    )
    user_tables = (
        "activation_codes",
        "benchmark_libraries",
        "style_templates",
        "subtitle_templates",
        "subtitle_presets",
        "cover_templates",
        "general_settings_configs",
        "rewrite_templates",
        "title_templates",
        "forbidden_word_templates",
        "forbidden_word_dictionary",
        "topic_templates",
        "projects",
        "project_steps",
        "project_files",
        "async_tasks",
        "async_task_events",
        "publish_accounts",
        "material_libraries",
        "material_assets",
        "video_assets",
        "voice_library_entries",
        "emotion_reference_entries",
        "digital_human_entries",
        "digital_human_temp_uploads",
        "video_group_entries",
        "video_group_temp_uploads",
    )
    for table_name in user_tables:
        columns = {"user_id": "TEXT NOT NULL DEFAULT 'default_user'"}
        if table_name == "activation_codes":
            columns["code_display"] = "TEXT NOT NULL DEFAULT ''"
        if table_name == "cover_templates":
            columns.update(
                {
                    "layout_version": "INTEGER NOT NULL DEFAULT 1",
                    "text_layout_json": "TEXT NOT NULL DEFAULT '{}'",
                    "is_system": "INTEGER NOT NULL DEFAULT 0",
                }
            )
        if table_name == "subtitle_templates":
            columns["is_system"] = "INTEGER NOT NULL DEFAULT 0"
        if table_name == "async_task_events":
            columns.update(
                {
                    "step_key": "TEXT NOT NULL DEFAULT ''",
                    "queue_name": "TEXT NOT NULL DEFAULT ''",
                    "worker_id": "TEXT NOT NULL DEFAULT ''",
                    "level": "TEXT NOT NULL DEFAULT 'user'",
                    "stage": "TEXT NOT NULL DEFAULT ''",
                    "fields_json": "TEXT NOT NULL DEFAULT '{}'",
                }
            )
        _ensure_existing_table_columns(conn, table_name, columns)


def _ensure_auth_session_ids(conn: sqlite3.Connection) -> None:
    """Backfill opaque public ids before enforcing session-id uniqueness."""

    import secrets

    if not _table_exists(conn, "auth_sessions"):
        return

    rows = conn.execute(
        """
        SELECT rowid, session_id
        FROM auth_sessions
        ORDER BY rowid ASC
        """
    ).fetchall()
    reserved_ids = {
        str(row["session_id"] or "").strip()
        for row in rows
        if str(row["session_id"] or "").strip()
    }
    retained_ids: set[str] = set()
    for row in rows:
        current_id = str(row["session_id"] or "").strip()
        if current_id and current_id not in retained_ids:
            retained_ids.add(current_id)
            continue

        while True:
            replacement_id = "sess_" + secrets.token_urlsafe(24)
            if replacement_id not in reserved_ids and replacement_id not in retained_ids:
                break
        conn.execute(
            "UPDATE auth_sessions SET session_id = ? WHERE rowid = ?",
            (replacement_id, int(row["rowid"])),
        )
        retained_ids.add(replacement_id)

    conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_auth_sessions_session_id
        ON auth_sessions(session_id)
        """
    )


def _migrate_legacy_global_unique_constraints(conn: sqlite3.Connection) -> None:
    """Remove old single-column name uniqueness from user-scoped tables."""
    specs = [
        {
            "table": "rewrite_templates",
            "triggers": [("name",)],
            "create_sql": """
                CREATE TABLE rewrite_templates__constraint_new (
                    user_id TEXT NOT NULL DEFAULT 'default_user',
                    name TEXT NOT NULL,
                    content TEXT NOT NULL DEFAULT '',
                    is_system INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """,
            "columns": [
                ("user_id", "'default_user'"),
                ("name", "''"),
                ("content", "''"),
                ("is_system", "0"),
                ("created_at", "''"),
                ("updated_at", "''"),
            ],
        },
        {
            "table": "title_templates",
            "triggers": [("name",)],
            "create_sql": """
                CREATE TABLE title_templates__constraint_new (
                    user_id TEXT NOT NULL DEFAULT 'default_user',
                    name TEXT NOT NULL,
                    content TEXT NOT NULL DEFAULT '',
                    is_system INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """,
            "columns": [
                ("user_id", "'default_user'"),
                ("name", "''"),
                ("content", "''"),
                ("is_system", "0"),
                ("created_at", "''"),
                ("updated_at", "''"),
            ],
        },
        {
            "table": "forbidden_word_templates",
            "triggers": [("name",)],
            "create_sql": """
                CREATE TABLE forbidden_word_templates__constraint_new (
                    user_id TEXT NOT NULL DEFAULT 'default_user',
                    name TEXT NOT NULL,
                    content TEXT NOT NULL DEFAULT '',
                    is_system INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """,
            "columns": [
                ("user_id", "'default_user'"),
                ("name", "''"),
                ("content", "''"),
                ("is_system", "0"),
                ("created_at", "''"),
                ("updated_at", "''"),
            ],
        },
        {
            "table": "topic_templates",
            "triggers": [("name",)],
            "create_sql": """
                CREATE TABLE topic_templates__constraint_new (
                    user_id TEXT NOT NULL DEFAULT 'default_user',
                    name TEXT NOT NULL,
                    content TEXT NOT NULL DEFAULT '',
                    template_type TEXT NOT NULL DEFAULT 'ideas',
                    is_system INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """,
            "columns": [
                ("user_id", "'default_user'"),
                ("name", "''"),
                ("content", "''"),
                ("template_type", "'ideas'"),
                ("is_system", "0"),
                ("created_at", "''"),
                ("updated_at", "''"),
            ],
        },
        {
            "table": "projects",
            "triggers": [("name",), ("project_dir",)],
            "create_sql": """
                CREATE TABLE projects__constraint_new (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL DEFAULT 'default_user',
                    name TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    description TEXT NOT NULL DEFAULT '',
                    project_dir TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_opened_at TEXT NOT NULL DEFAULT ''
                )
            """,
            "columns": [
                ("id", "lower(hex(randomblob(16)))"),
                ("user_id", "'default_user'"),
                ("name", "''"),
                ("status", "'active'"),
                ("description", "''"),
                ("project_dir", "''"),
                ("created_at", "''"),
                ("updated_at", "''"),
                ("last_opened_at", "''"),
            ],
        },
        {
            "table": "material_libraries",
            "triggers": [("name",)],
            "create_sql": """
                CREATE TABLE material_libraries__constraint_new (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL DEFAULT 'default_user',
                    name TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """,
            "columns": [
                ("id", "lower(hex(randomblob(16)))"),
                ("user_id", "'default_user'"),
                ("name", "''"),
                ("created_at", "''"),
                ("updated_at", "''"),
            ],
        },
    ]

    pending_specs = [
        spec
        for spec in specs
        if _table_exists(conn, str(spec["table"]))
        and any(_has_unique_constraint(conn, str(spec["table"]), tuple(trigger)) for trigger in spec["triggers"])
    ]
    if not pending_specs:
        return

    if conn.in_transaction:
        conn.commit()

    previous_foreign_keys = int(conn.execute("PRAGMA foreign_keys").fetchone()[0] or 0)
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        for spec in pending_specs:
            _rebuild_constraint_table(
                conn,
                table_name=str(spec["table"]),
                create_sql=str(spec["create_sql"]),
                columns=list(spec["columns"]),
            )
        violations = conn.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            sample = ", ".join(
                f"{row[0]}:{row[1]}->{row[2]}" for row in violations[:5]
            )
            raise RuntimeError(f"SQLite foreign key check failed after constraint migration: {sample}")
        if conn.in_transaction:
            conn.commit()
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        if previous_foreign_keys:
            conn.execute("PRAGMA foreign_keys = ON")


def _migrate_desktop_releases_multi_target(conn: sqlite3.Connection) -> None:
    """Transactionally replace the legacy one-artifact-per-release table.

    Older databases made both ``release_id`` and ``desktop_version`` globally
    unique, which prevented one product release from carrying Windows and
    macOS artifacts.  Missing/blank target values are deliberately normalized
    to Windows x64 so old clients and old records retain their exact meaning.
    """

    table_name = "desktop_releases"
    if not _table_exists(conn, table_name):
        return
    legacy_release_unique = _has_unique_constraint(conn, table_name, ("release_id",))
    legacy_version_unique = _has_unique_constraint(conn, table_name, ("desktop_version",))
    target_release_unique = _has_unique_constraint(
        conn, table_name, ("release_id", "platform", "architecture")
    )
    target_version_unique = _has_unique_constraint(
        conn, table_name, ("platform", "architecture", "desktop_version")
    )
    if (
        not legacy_release_unique
        and not legacy_version_unique
        and target_release_unique
        and target_version_unique
    ):
        return

    if conn.in_transaction:
        conn.commit()
    previous_foreign_keys = int(conn.execute("PRAGMA foreign_keys").fetchone()[0] or 0)
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DROP TABLE IF EXISTS desktop_releases__multi_target_new")
        conn.execute(
            """
            CREATE TABLE desktop_releases__multi_target_new (
                id TEXT PRIMARY KEY,
                release_id TEXT NOT NULL,
                desktop_version TEXT NOT NULL,
                platform TEXT NOT NULL DEFAULT 'windows',
                architecture TEXT NOT NULL DEFAULT 'x64',
                installer_path TEXT NOT NULL,
                installer_filename TEXT NOT NULL,
                installer_size INTEGER NOT NULL DEFAULT 0 CHECK (installer_size >= 0),
                installer_sha256 TEXT NOT NULL DEFAULT '',
                installer_sha512 TEXT NOT NULL DEFAULT '',
                installer_url TEXT NOT NULL DEFAULT '',
                blockmap_path TEXT NOT NULL DEFAULT '',
                blockmap_size INTEGER NOT NULL DEFAULT 0 CHECK (blockmap_size >= 0),
                blockmap_sha512 TEXT NOT NULL DEFAULT '',
                blockmap_url TEXT NOT NULL DEFAULT '',
                metadata_path TEXT NOT NULL DEFAULT '',
                metadata_url TEXT NOT NULL DEFAULT '',
                signature_status TEXT NOT NULL DEFAULT 'unknown'
                    CHECK (signature_status IN ('unknown', 'unsigned', 'valid', 'invalid')),
                signer_subject TEXT NOT NULL DEFAULT '',
                validation_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (release_id, platform, architecture),
                UNIQUE (platform, architecture, desktop_version),
                FOREIGN KEY (release_id) REFERENCES product_releases(id) ON DELETE RESTRICT
            )
            """
        )
        conn.execute(
            """
            INSERT INTO desktop_releases__multi_target_new (
                id, release_id, desktop_version, platform, architecture,
                installer_path, installer_filename, installer_size,
                installer_sha256, installer_sha512, installer_url,
                blockmap_path, blockmap_size, blockmap_sha512, blockmap_url,
                metadata_path, metadata_url, signature_status, signer_subject,
                validation_json, created_at, updated_at
            )
            SELECT
                id, release_id, desktop_version,
                CASE WHEN lower(trim(COALESCE(platform, ''))) IN ('', 'win32') THEN 'windows'
                     WHEN lower(trim(COALESCE(platform, ''))) IN ('darwin', 'mac') THEN 'macos'
                     ELSE lower(trim(platform)) END,
                CASE WHEN lower(trim(COALESCE(architecture, ''))) IN ('', 'amd64') THEN 'x64'
                     ELSE lower(trim(architecture)) END,
                installer_path, installer_filename, installer_size,
                installer_sha256, installer_sha512, installer_url,
                blockmap_path, blockmap_size, blockmap_sha512, blockmap_url,
                metadata_path, metadata_url, signature_status, signer_subject,
                validation_json, created_at, updated_at
            FROM desktop_releases
            """
        )
        conn.execute("DROP TABLE desktop_releases")
        conn.execute(
            "ALTER TABLE desktop_releases__multi_target_new RENAME TO desktop_releases"
        )
        violations = conn.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            sample = ", ".join(
                f"{row[0]}:{row[1]}->{row[2]}" for row in violations[:5]
            )
            raise RuntimeError(
                f"SQLite foreign key check failed after desktop target migration: {sample}"
            )
        conn.commit()
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        if previous_foreign_keys:
            conn.execute("PRAGMA foreign_keys = ON")


def _rebuild_constraint_table(
    conn: sqlite3.Connection,
    *,
    table_name: str,
    create_sql: str,
    columns: list[tuple[str, str]],
) -> None:
    temp_table = f"{table_name}__constraint_new"
    column_names = [column for column, _fallback in columns]
    existing_columns = {
        str(row["name"])
        for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    }
    select_expressions = [
        column if column in existing_columns else f"{fallback} AS {column}"
        for column, fallback in columns
    ]
    conn.execute(f"DROP TABLE IF EXISTS {temp_table}")
    conn.execute(create_sql)
    conn.execute(
        f"""
        INSERT OR IGNORE INTO {temp_table} ({", ".join(column_names)})
        SELECT {", ".join(select_expressions)}
        FROM {table_name}
        """
    )
    conn.execute(f"DROP TABLE {table_name}")
    conn.execute(f"ALTER TABLE {temp_table} RENAME TO {table_name}")


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone() is not None


def _has_unique_constraint(
    conn: sqlite3.Connection,
    table_name: str,
    columns: tuple[str, ...],
) -> bool:
    for index in conn.execute(f"PRAGMA index_list({table_name})").fetchall():
        if not int(index["unique"] or 0):
            continue
        index_name = str(index["name"])
        indexed_columns = tuple(
            str(row["name"])
            for row in conn.execute(f"PRAGMA index_info({index_name})").fetchall()
        )
        if indexed_columns == columns:
            return True
    return False


def _ensure_existing_table_columns(conn: sqlite3.Connection, table_name: str, columns: dict[str, str]) -> None:
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    if exists is None:
        return
    _ensure_table_columns(conn, table_name, columns)


def _ensure_table_columns(conn: sqlite3.Connection, table_name: str, columns: dict[str, str]) -> None:
    existing = {
        str(row["name"])
        for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    }
    for name, definition in columns.items():
        if name in existing:
            continue
        conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {name} {definition}")
