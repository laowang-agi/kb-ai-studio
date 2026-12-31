"""SQLite-backed legal document and acceptance ledger services."""

from __future__ import annotations

import json
import hashlib
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any, Iterable

from app.core.legal_documents import REQUIRED_LEGAL_DOCUMENT_KEYS, get_current_legal_version
from app.core.local_db import get_connection, init_local_db


_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,200}$")


class LegalConsentError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _now_text() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def normalize_request_id(value: str = "") -> str:
    request_id = str(value or "").strip()
    if request_id and _REQUEST_ID_RE.fullmatch(request_id):
        return request_id
    return f"req_{uuid.uuid4().hex}"


def _agreement_value(item: Any, key: str) -> str:
    if isinstance(item, dict):
        return str(item.get(key) or "").strip()
    return str(getattr(item, key, "") or "").strip()


def _serialize_document(row: Any, *, include_content: bool = False) -> dict[str, Any]:
    category = str(row["category"] or "legal")
    route_prefix = (
        "/api/auth/sensitive-consents/documents"
        if category == "sensitive"
        else "/api/auth/legal/documents"
    )
    result: dict[str, Any] = {
        "document_id": str(row["id"] or ""),
        "document_key": str(row["document_key"] or ""),
        "title": str(row["title"] or ""),
        "subtitle": str(row["subtitle"] or ""),
        "version": str(row["version"] or ""),
        "content_sha256": str(row["content_sha256"] or ""),
        "category": category,
        "status": str(row["status"] or "draft"),
        "effective_at": str(row["effective_at"] or ""),
        "published_at": str(row["published_at"] or ""),
        "content_url": f"{route_prefix}/{row['document_key']}",
    }
    if include_content:
        try:
            normalized_content = json.loads(str(row["content_json"] or "{}"))
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Stored legal document {row['id']} has invalid content JSON") from exc
        result["content"] = {
            "sections": list(normalized_content.get("sections") or []),
        }
    return result


class LegalConsentService:
    @staticmethod
    def _configuration_error() -> LegalConsentError:
        return LegalConsentError(503, "当前协议配置异常，暂时无法继续，请联系管理员")

    def _validate_required_legal_documents(
        self,
        documents: list[Any],
        *,
        expected_version: str | None = None,
    ) -> None:
        try:
            required_version = str(expected_version or get_current_legal_version())
        except RuntimeError as exc:
            raise self._configuration_error() from exc
        keys = [str(row["document_key"] or "") for row in documents]
        versions = {str(row["version"] or "") for row in documents}
        if (
            len(documents) != len(REQUIRED_LEGAL_DOCUMENT_KEYS)
            or set(keys) != set(REQUIRED_LEGAL_DOCUMENT_KEYS)
            or len(keys) != len(set(keys))
            or versions != {required_version}
        ):
            raise self._configuration_error()
        for row in documents:
            try:
                content_json = str(row["content_json"] or "")
                content = json.loads(content_json)
            except (json.JSONDecodeError, TypeError) as exc:
                raise self._configuration_error() from exc
            if not isinstance(content, dict):
                raise self._configuration_error()
            expected_metadata = {
                "document_key": str(row["document_key"] or ""),
                "version": str(row["version"] or ""),
                "title": str(row["title"] or ""),
                "subtitle": str(row["subtitle"] or ""),
                "category": str(row["category"] or ""),
                "required_for_session": bool(row["required_for_session"]),
                "sort_order": int(row["sort_order"] or 0),
                "effective_at": str(row["effective_at"] or ""),
                "published_at": str(row["published_at"] or ""),
                "created_at": str(row["created_at"] or ""),
            }
            if any(content.get(key) != value for key, value in expected_metadata.items()):
                raise self._configuration_error()
            actual_hash = hashlib.sha256(content_json.encode("utf-8")).hexdigest()
            if actual_hash != str(row["content_sha256"] or ""):
                raise self._configuration_error()

    def _active_documents(
        self,
        conn,
        *,
        category: str,
        required_only: bool,
        expected_version: str | None = None,
    ) -> list[Any]:
        required_clause = "AND required_for_session = 1" if required_only else ""
        rows = conn.execute(
            f"""
            SELECT *
            FROM legal_documents
            WHERE category = ? AND status = 'active'
            {required_clause}
            ORDER BY sort_order ASC, document_key ASC
            """,
            (category,),
        ).fetchall()
        if category == "legal" and required_only:
            self._validate_required_legal_documents(rows, expected_version=expected_version)
        return rows

    def get_document(self, document_key: str, *, category: str | None = None) -> dict[str, Any] | None:
        init_local_db()
        query = "SELECT * FROM legal_documents WHERE document_key = ? AND status = 'active'"
        values: list[str] = [str(document_key or "").strip().lower()]
        if category:
            query += " AND category = ?"
            values.append(str(category))
        with get_connection() as conn:
            row = conn.execute(query, tuple(values)).fetchone()
        return _serialize_document(row, include_content=True) if row is not None else None

    @staticmethod
    def _acceptance_matches_document(acceptance: Any, document: Any) -> bool:
        try:
            metadata = json.loads(str(acceptance["metadata_json"] or "{}"))
        except (json.JSONDecodeError, TypeError):
            return False
        if not isinstance(metadata, dict) or metadata.get("evidence_level") == "legacy_summary":
            return False
        scene = str(acceptance["scene"] or "")
        category = str(document["category"] or "")
        if scene == "legacy_registration_migration":
            return False
        return bool(
            str(acceptance["document_key"] or "") == str(document["document_key"] or "")
            and str(acceptance["document_version"] or "") == str(document["version"] or "")
            and str(acceptance["content_sha256"] or "") == str(document["content_sha256"] or "")
            and str(acceptance["category"] or "") == category
        )

    @classmethod
    def _acceptance_is_qualified(cls, acceptance: Any, document: Any) -> bool:
        if not cls._acceptance_matches_document(acceptance, document):
            return False
        scene = str(acceptance["scene"] or "")
        category = str(document["category"] or "")
        if category == "legal":
            return scene in {"registration", "reacceptance"}
        return scene != "revoke"

    def get_status(
        self,
        user_id: str = "",
        *,
        category: str = "legal",
        required_only: bool = True,
    ) -> dict[str, Any]:
        init_local_db()
        normalized_user_id = str(user_id or "").strip()
        with get_connection() as conn:
            documents = self._active_documents(
                conn,
                category=category,
                required_only=required_only,
            )
            latest_event_by_document_id: dict[str, Any] = {}
            if normalized_user_id and documents:
                placeholders = ", ".join("?" for _ in documents)
                rows = conn.execute(
                    f"""
                    SELECT * FROM legal_acceptances
                    WHERE user_id = ?
                      AND document_id IN ({placeholders})
                    ORDER BY julianday(accepted_at) DESC, rowid DESC
                    """,
                    (normalized_user_id, *(str(row["id"]) for row in documents)),
                ).fetchall()
                documents_by_id = {str(row["id"]): row for row in documents}
                for row in rows:
                    document_id = str(row["document_id"] or "")
                    document = documents_by_id.get(document_id)
                    if document is not None and self._acceptance_matches_document(row, document):
                        latest_event_by_document_id.setdefault(document_id, row)

        document_statuses: list[dict[str, Any]] = []
        pending_keys: list[str] = []
        accepted_times: list[str] = []
        for row in documents:
            item = _serialize_document(row)
            acceptance = latest_event_by_document_id.get(str(row["id"]))
            is_accepted = acceptance is not None and self._acceptance_is_qualified(acceptance, row)
            accepted_at = str(acceptance["accepted_at"] or "") if is_accepted else ""
            item.update({"accepted": is_accepted, "accepted_at": accepted_at})
            document_statuses.append(item)
            if is_accepted:
                accepted_times.append(accepted_at)
            else:
                pending_keys.append(str(row["document_key"] or ""))

        versions = {str(row["version"] or "") for row in documents}
        current_version = versions.pop() if len(versions) == 1 else (
            get_current_legal_version() if category == "legal" else ""
        )
        return {
            "authenticated": bool(normalized_user_id),
            "current_version": current_version,
            "acceptance_required": bool(normalized_user_id and pending_keys),
            "pending_document_keys": pending_keys,
            "accepted_at": max(accepted_times) if documents and not pending_keys and accepted_times else "",
            "documents": document_statuses,
        }

    def user_requires_current_legal_acceptance(self, user_id: str) -> bool:
        return bool(self.get_status(user_id).get("acceptance_required"))

    def list_acceptances(self, user_id: str, *, category: str | None = None) -> list[dict[str, Any]]:
        init_local_db()
        query = "SELECT * FROM legal_acceptances WHERE user_id = ?"
        values: list[str] = [str(user_id or "")]
        if category:
            query += " AND category = ?"
            values.append(str(category))
        query += " ORDER BY julianday(accepted_at) ASC, rowid ASC"
        with get_connection() as conn:
            rows = conn.execute(query, tuple(values)).fetchall()
        return [dict(row) for row in rows]

    def _validate_agreements(
        self,
        documents: list[Any],
        agreements: Iterable[Any],
        *,
        require_all: bool,
    ) -> list[Any]:
        current_by_key = {str(row["document_key"]): row for row in documents}
        supplied_by_key: dict[str, Any] = {}
        for agreement in agreements:
            document_key = _agreement_value(agreement, "document_key").lower()
            if not document_key or document_key in supplied_by_key:
                raise LegalConsentError(400, "同意记录包含空白或重复的文档标识")
            supplied_by_key[document_key] = agreement
        if not supplied_by_key:
            raise LegalConsentError(400, "请提交需要同意的文档")
        if require_all and set(supplied_by_key) != set(current_by_key):
            raise LegalConsentError(400, "协议清单已更新，请刷新后重新阅读并同意全部当前协议")
        if not set(supplied_by_key).issubset(current_by_key):
            raise LegalConsentError(400, "同意记录包含未生效或不存在的文档")

        selected: list[Any] = []
        for document_key, agreement in supplied_by_key.items():
            document = current_by_key[document_key]
            matches = (
                _agreement_value(agreement, "document_id") == str(document["id"] or "")
                and _agreement_value(agreement, "version") == str(document["version"] or "")
                and _agreement_value(agreement, "content_sha256").lower()
                == str(document["content_sha256"] or "").lower()
            )
            if not matches:
                raise LegalConsentError(400, "协议版本或内容已更新，请刷新后重新阅读并同意")
            selected.append(document)
        return selected

    def _insert_acceptances(
        self,
        conn,
        *,
        user_id: str,
        documents: Iterable[Any],
        accepted_at: str,
        ip_address: str,
        user_agent: str,
        request_id: str,
        scene: str,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        selected_documents = list(documents)
        if not selected_documents:
            raise LegalConsentError(400, "请提交需要同意的文档")
        normalized_scene = str(scene or "")[:80]
        metadata_json = json.dumps(metadata or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

        def load_existing_evidence() -> dict[str, Any] | None:
            placeholders = ", ".join("?" for _ in selected_documents)
            rows = conn.execute(
                f"""
                SELECT *
                FROM legal_acceptances
                WHERE user_id = ? AND request_id = ?
                  AND document_id IN ({placeholders})
                """,
                (
                    user_id,
                    request_id,
                    *(str(document["id"]) for document in selected_documents),
                ),
            ).fetchall()
            if not rows:
                return None
            rows_by_document_id = {str(row["document_id"] or ""): row for row in rows}
            if len(rows) != len(selected_documents) or len(rows_by_document_id) != len(selected_documents):
                raise LegalConsentError(409, "请求标识已存在不完整的协议记录，请更换请求标识后重试")
            for document in selected_documents:
                document_id = str(document["id"] or "")
                row = rows_by_document_id.get(document_id)
                expected_identity = {
                    "document_id": document_id,
                    "document_key": str(document["document_key"] or ""),
                    "document_version": str(document["version"] or ""),
                    "content_sha256": str(document["content_sha256"] or ""),
                    "category": str(document["category"] or "legal"),
                    "scene": normalized_scene,
                }
                if row is None or any(
                    str(row[key] or "") != value for key, value in expected_identity.items()
                ):
                    raise LegalConsentError(409, "请求标识已用于不同的协议同意记录")
                try:
                    existing_metadata = json.loads(str(row["metadata_json"] or "{}"))
                    expected_metadata = json.loads(metadata_json)
                except (json.JSONDecodeError, TypeError) as exc:
                    raise LegalConsentError(409, "请求标识对应的协议元数据无效") from exc
                if existing_metadata != expected_metadata:
                    raise LegalConsentError(409, "请求标识已用于不同的协议同意场景")
            evidence_values = {
                (
                    str(row["accepted_at"] or ""),
                    str(row["ip_address"] or ""),
                    str(row["user_agent"] or ""),
                )
                for row in rows
            }
            if len(evidence_values) != 1:
                raise LegalConsentError(409, "同一请求标识下的协议证据不一致")
            original_accepted_at, original_ip, original_user_agent = evidence_values.pop()
            if not original_accepted_at:
                raise LegalConsentError(409, "协议证据缺少服务器接受时间")
            return {
                "accepted_at": original_accepted_at,
                "ip_address": original_ip,
                "user_agent": original_user_agent,
                "replayed": True,
            }

        existing_evidence = load_existing_evidence()
        if existing_evidence is not None:
            return existing_evidence

        try:
            for document in selected_documents:
                conn.execute(
                    """
                    INSERT INTO legal_acceptances (
                        id, user_id, document_id, document_key, document_version,
                        content_sha256, category, accepted_at, ip_address,
                        user_agent, request_id, scene, metadata_json
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"acceptance_{uuid.uuid4().hex}",
                        user_id,
                        str(document["id"] or ""),
                        str(document["document_key"] or ""),
                        str(document["version"] or ""),
                        str(document["content_sha256"] or ""),
                        str(document["category"] or "legal"),
                        accepted_at,
                        str(ip_address or "")[:80],
                        str(user_agent or "")[:300],
                        request_id,
                        normalized_scene,
                        metadata_json,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            concurrent_evidence = load_existing_evidence()
            if concurrent_evidence is not None:
                return concurrent_evidence
            raise LegalConsentError(409, "协议同意记录发生冲突，请重试") from exc

        inserted_evidence = load_existing_evidence()
        if inserted_evidence is None:
            raise LegalConsentError(409, "协议同意记录未完整保存，请重试")
        inserted_evidence["replayed"] = False
        return inserted_evidence

    def record_registration_acceptance(
        self,
        conn,
        *,
        user_id: str,
        accepted_at: str,
        ip_address: str,
        user_agent: str,
        request_id: str,
        expected_version: str,
    ) -> None:
        documents = self._active_documents(
            conn,
            category="legal",
            required_only=True,
            expected_version=expected_version,
        )
        self._insert_acceptances(
            conn,
            user_id=user_id,
            documents=documents,
            accepted_at=accepted_at,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=normalize_request_id(request_id),
            scene="registration",
            metadata={"acceptance_mode": "bundled_registration_checkbox"},
        )

    def accept_current_legal_documents(
        self,
        user_id: str,
        agreements: Iterable[Any],
        *,
        ip_address: str = "",
        user_agent: str = "",
        request_id: str = "",
    ) -> dict[str, Any]:
        init_local_db()
        now = _now_text()
        normalized_request_id = normalize_request_id(request_id)
        with get_connection() as conn:
            user = conn.execute("SELECT id FROM auth_users WHERE id = ?", (str(user_id or ""),)).fetchone()
            if user is None:
                raise LegalConsentError(404, "用户不存在")
            documents = self._active_documents(
                conn,
                category="legal",
                required_only=True,
            )
            selected = self._validate_agreements(documents, agreements, require_all=True)
            evidence = self._insert_acceptances(
                conn,
                user_id=str(user_id),
                documents=selected,
                accepted_at=now,
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=normalized_request_id,
                scene="reacceptance",
            )
            if not bool(evidence.get("replayed")):
                conn.execute(
                    """
                    UPDATE auth_users
                    SET legal_agreement_version = ?, legal_agreement_accepted_at = ?,
                        legal_agreement_ip = ?, legal_agreement_user_agent = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        str(selected[0]["version"] or ""),
                        str(evidence["accepted_at"]),
                        str(evidence["ip_address"]),
                        str(evidence["user_agent"]),
                        str(evidence["accepted_at"]),
                        str(user_id),
                    ),
                )
        status = self.get_status(str(user_id))
        if status.get("acceptance_required"):
            raise LegalConsentError(409, "协议同意记录未完整保存，请刷新后重试")
        return status

    def get_sensitive_status(self, user_id: str) -> dict[str, Any]:
        return self.get_status(user_id, category="sensitive", required_only=False)

    def accept_sensitive_documents(
        self,
        user_id: str,
        agreements: Iterable[Any],
        *,
        ip_address: str = "",
        user_agent: str = "",
        request_id: str = "",
        scene: str = "sensitive_feature",
    ) -> dict[str, Any]:
        init_local_db()
        with get_connection() as conn:
            user = conn.execute("SELECT id FROM auth_users WHERE id = ?", (str(user_id or ""),)).fetchone()
            if user is None:
                raise LegalConsentError(404, "用户不存在")
            documents = self._active_documents(conn, category="sensitive", required_only=False)
            selected = self._validate_agreements(documents, agreements, require_all=False)
            self._insert_acceptances(
                conn,
                user_id=str(user_id),
                documents=selected,
                accepted_at=_now_text(),
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=normalize_request_id(request_id),
                scene=scene,
            )
        return self.get_sensitive_status(str(user_id))

    def revoke_sensitive_documents(
        self,
        user_id: str,
        agreements: Iterable[Any],
        *,
        deletion_audit_id: str,
        ip_address: str = "",
        user_agent: str = "",
        request_id: str = "",
    ) -> dict[str, Any]:
        init_local_db()
        normalized_request_id = normalize_request_id(request_id)
        with get_connection() as conn:
            user = conn.execute("SELECT id FROM auth_users WHERE id = ?", (str(user_id or ""),)).fetchone()
            if user is None:
                raise LegalConsentError(404, "用户不存在")
            documents = self._active_documents(conn, category="sensitive", required_only=False)
            selected = self._validate_agreements(documents, agreements, require_all=False)
            self._insert_acceptances(
                conn,
                user_id=str(user_id),
                documents=selected,
                accepted_at=_now_text(),
                ip_address=ip_address,
                user_agent=user_agent,
                request_id=normalized_request_id,
                scene="revoke",
                metadata={"deletion_audit_id": str(deletion_audit_id or "")},
            )
        return self.get_sensitive_status(str(user_id))

    def has_sensitive_consent(self, user_id: str, document_key: str) -> bool:
        status = self.get_sensitive_status(user_id)
        for document in status["documents"]:
            if document["document_key"] == document_key:
                return bool(document["accepted"])
        return False


_legal_consent_service: LegalConsentService | None = None


def get_legal_consent_service() -> LegalConsentService:
    global _legal_consent_service
    if _legal_consent_service is None:
        _legal_consent_service = LegalConsentService()
    return _legal_consent_service
