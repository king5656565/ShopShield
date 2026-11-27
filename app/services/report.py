from __future__ import annotations

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.entities import AlertRecord, AgentRunTrace, CaseNote, ChatMessage, ChatSession, DeadLetterRecord, ExcelRecord, RiskReport, RiskCase, ToolAuditRecord, ToolJob, UserAccount
from app.schemas.dtos import AgentRunTraceResponse, CaseNoteResponse, ChatSessionSummaryResponse, ConversationMessageResponse, ConversationResponse, DeadLetterResponse, Page, ReportResponse, RiskCaseResponse, ToolAuditResponse, ToolJobResponse, ToolRecordResponse


def _paged(query, build, limit: int, offset: int) -> Page:
    total = query.count()
    rows = query.limit(limit).offset(offset).all()
    return Page(items=[build(row) for row in rows], total=total, limit=limit, offset=offset)


class ReportService:
    def __init__(self, db: Session):
        self.db = db

    def latest_reports(self, user_id: int | None = None, limit: int = 50, offset: int = 0) -> Page[ReportResponse]:
        query = self.db.query(RiskReport).order_by(RiskReport.created_at.desc())
        if user_id is not None:
            query = query.filter(RiskReport.user_id == user_id)
        return _paged(query, self._report_response, limit, offset)

    def excel_records(self, limit: int = 50, offset: int = 0) -> Page[ToolRecordResponse]:
        query = self.db.query(ExcelRecord).order_by(ExcelRecord.created_at.desc())
        return _paged(query, self._excel_response, limit, offset)

    def alert_records(self, limit: int = 50, offset: int = 0) -> Page[ToolRecordResponse]:
        query = self.db.query(AlertRecord).order_by(AlertRecord.created_at.desc())
        return _paged(query, self._alert_response, limit, offset)

    def risk_cases(self, limit: int = 50, offset: int = 0) -> Page[RiskCaseResponse]:
        query = self.db.query(RiskCase).order_by(RiskCase.updated_at.desc())
        return _paged(query, self._case_response, limit, offset)

    def case_notes(self, case_id: int) -> list[CaseNoteResponse]:
        rows = self.db.query(CaseNote).filter(CaseNote.case_id == case_id).order_by(CaseNote.created_at.asc()).all()
        return [
            CaseNoteResponse(id=row.id, caseId=row.case_id, actor=row.actor, note=row.note, createdAt=row.created_at)
            for row in rows
        ]

    def tool_jobs(self, limit: int = 50, offset: int = 0) -> Page[ToolJobResponse]:
        query = self.db.query(ToolJob).order_by(ToolJob.created_at.desc())
        return _paged(query, self._tool_job_response, limit, offset)

    def dead_letters(self, limit: int = 50, offset: int = 0) -> Page[DeadLetterResponse]:
        query = self.db.query(DeadLetterRecord).order_by(DeadLetterRecord.created_at.desc())
        return _paged(query, self._dead_letter_response, limit, offset)

    def agent_run_traces(self, limit: int = 50, offset: int = 0) -> Page[AgentRunTraceResponse]:
        query = self.db.query(AgentRunTrace).order_by(AgentRunTrace.created_at.desc())
        return _paged(query, self._trace_response, limit, offset)

    def tool_audits(self, limit: int = 50, offset: int = 0) -> Page[ToolAuditResponse]:
        query = self.db.query(ToolAuditRecord).order_by(ToolAuditRecord.created_at.desc())
        return _paged(query, self._audit_response, limit, offset)

    def conversation(self, public_id: str) -> ConversationResponse:
        session = self.db.query(ChatSession).filter(ChatSession.public_id == public_id).first()
        if session is None:
            raise ValueError("Session not found")
        return self._conversation_response(session)

    def student_sessions(self, user_id: int, limit: int = 50, offset: int = 0) -> Page[ChatSessionSummaryResponse]:
        query = (
            self.db.query(ChatSession, func.count(ChatMessage.id))
            .outerjoin(ChatMessage, ChatMessage.session_id == ChatSession.id)
            .filter(ChatSession.user_id == user_id)
            .group_by(ChatSession.id)
            .order_by(ChatSession.updated_at.desc(), ChatSession.id.desc())
        )
        total = query.count()
        rows = query.limit(limit).offset(offset).all()
        items = [
            ChatSessionSummaryResponse(
                sessionId=session.public_id,
                title=session.title,
                messageCount=message_count,
                createdAt=session.created_at,
                updatedAt=session.updated_at,
            )
            for session, message_count in rows
        ]
        return Page(items=items, total=total, limit=limit, offset=offset)

    def student_conversation(self, public_id: str, user_id: int) -> ConversationResponse:
        session = (
            self.db.query(ChatSession)
            .filter(ChatSession.public_id == public_id, ChatSession.user_id == user_id)
            .first()
        )
        if session is None:
            raise ValueError("Session not found")
        return self._conversation_response(session)

    def _conversation_response(self, session: ChatSession) -> ConversationResponse:
        rows = self.db.query(ChatMessage).filter(ChatMessage.session_id == session.id).order_by(ChatMessage.created_at.asc()).all()
        return ConversationResponse(
            sessionId=session.public_id,
            title=session.title,
            messages=[ConversationMessageResponse(role=row.role, content=row.content, createdAt=row.created_at) for row in rows],
        )

    def _report_response(self, report: RiskReport) -> ReportResponse:
        user = self.db.get(UserAccount, report.user_id)
        session = self.db.get(ChatSession, report.session_id)
        return ReportResponse(
            id=report.id,
            sessionId=session.public_id if session else "",
            username=user.username if user else "",
            displayName=user.display_name if user else "",
            content=report.content,
            intent=report.intent,
            signal=report.signal,
            signalScore=report.signal_score,
            riskLevel=report.risk_level,
            confidence=report.confidence,
            summary=report.summary,
            createdAt=report.created_at,
        )

    def _excel_response(self, row: ExcelRecord) -> ToolRecordResponse:
        return ToolRecordResponse(
            id=row.id,
            reportId=row.report_id,
            status=row.status,
            message=row.message,
            createdAt=row.created_at,
            filePath=row.file_path,
        )

    def _alert_response(self, row: AlertRecord) -> ToolRecordResponse:
        return ToolRecordResponse(
            id=row.id,
            reportId=row.report_id,
            status=row.status,
            message=row.message,
            createdAt=row.created_at,
            channel=row.channel,
            recipient=row.recipient,
        )

    def _case_response(self, row: RiskCase) -> RiskCaseResponse:
        return RiskCaseResponse(
            id=row.id,
            reportId=row.report_id,
            riskLevel=row.risk_level,
            status=row.status,
            owner=row.owner,
            summary=row.summary,
            handoffSummary=row.handoff_summary,
            acknowledgedBy=row.acknowledged_by,
            acknowledgedAt=row.acknowledged_at,
            createdAt=row.created_at,
            updatedAt=row.updated_at,
        )

    def _tool_job_response(self, row: ToolJob) -> ToolJobResponse:
        return ToolJobResponse(
            id=row.id,
            reportId=row.report_id,
            kind=row.kind,
            status=row.status,
            attempts=row.attempts,
            maxAttempts=row.max_attempts,
            dependsOnJobId=row.depends_on_job_id,
            runAfter=row.run_after,
            lastError=row.last_error,
            createdAt=row.created_at,
            updatedAt=row.updated_at,
        )

    def _dead_letter_response(self, row: DeadLetterRecord) -> DeadLetterResponse:
        return DeadLetterResponse(
            id=row.id,
            jobId=row.job_id,
            reportId=row.report_id,
            kind=row.kind,
            reason=row.reason,
            payload=row.payload,
            createdAt=row.created_at,
        )

    def _trace_response(self, row: AgentRunTrace) -> AgentRunTraceResponse:
        user = self.db.get(UserAccount, row.user_id)
        session = self.db.get(ChatSession, row.session_id)
        return AgentRunTraceResponse(
            id=row.id,
            sessionId=session.public_id if session else "",
            reportId=row.report_id,
            username=user.username if user else "",
            intent=row.intent,
            riskLevel=row.risk_level,
            originalInput=row.original_input,
            sanitizedInput=row.sanitized_input,
            memoryBrief=row.memory_brief,
            agentSteps=_loads(row.agent_steps_json, []),
            retrievedKnowledge=_loads(row.retrieved_knowledge_json, []),
            responseMessages=_loads(row.response_messages_json, []),
            assessment=_loads(row.assessment_json, {}),
            createdAt=row.created_at,
        )

    def _audit_response(self, row: ToolAuditRecord) -> ToolAuditResponse:
        return ToolAuditResponse(
            id=row.id,
            jobId=row.job_id,
            reportId=row.report_id,
            toolName=row.tool_name,
            policy=row.policy,
            allowed=row.allowed,
            status=row.status,
            reason=row.reason,
            payload=_loads(row.payload, {}),
            createdAt=row.created_at,
            updatedAt=row.updated_at,
        )


def _loads(raw: str, default):
    import json

    try:
        return json.loads(raw or "")
    except Exception:
        return default
