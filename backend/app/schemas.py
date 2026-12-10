"""Pydantic schemas for LLM structured output and API contracts."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class HistoricalEventOut(BaseModel):
    title: str
    category: str = "general"
    date: str | None = None
    description: str = ""
    evidence_ids: list[str] = Field(default_factory=list)


class Claim(BaseModel):
    claim_id: str
    text: str
    claim_type: Literal["FACT", "CALCULATION", "INFERENCE", "CHECK"]
    evidence_ids: list[str] = Field(default_factory=list)
    confidence: float | None = None
    entity: str | None = None
    period: str | None = None
    metric: str | None = None
    value: float | None = None
    unit: str | None = None
    supporting_quote: str | None = None


class ResearchResponse(BaseModel):
    research_question: str
    executive_summary: str
    key_findings: list[str] = Field(default_factory=list)
    historical_events: list[HistoricalEventOut] = Field(default_factory=list)
    financial_analysis: str = ""
    management_analysis: str = ""
    risks: list[str] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)
    claims: list[Claim] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    conclusion: str = ""


class EvidenceSource(BaseModel):
    evidence_id: str  # S1, S2 ...
    document_id: int | None = None
    document_title: str | None = None
    page_number: int | None = None
    section_heading: str | None = None
    fiscal_year: int | None = None
    text: str
    kind: str = "document_page"  # document_page | metric_digest | event_digest | statement


class ContextBundle(BaseModel):
    sources: list[EvidenceSource]
    estimated_tokens: int
    context_budget: int
    document_count: int
    reporting_periods: list[int]
    excluded_documents: list[str] = Field(default_factory=list)


class InvestigationRequest(BaseModel):
    question: str = Field(min_length=5, max_length=4000)
    title: str | None = None
    context_budget: int | None = None
    company_ids: list[int] | None = None


class UploadResponse(BaseModel):
    document_id: int
    status: str
