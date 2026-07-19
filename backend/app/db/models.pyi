from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy.orm import Mapped

class _Model:
    id: Mapped[int]

    def __init__(self, **kwargs: Any) -> None: ...

class User(_Model):
    email: Mapped[str]
    full_name: Mapped[str | None]
    hashed_password: Mapped[str]
    role: Mapped[str]
    is_active: Mapped[bool]
    created_at: Mapped[datetime]
    applications: Mapped[list[InternshipApplication]]
    documents: Mapped[list[Document]]
    candidate_profile: Mapped[CandidateProfile | None]
    owned_company: Mapped[Company | None]
    created_job_postings: Mapped[list[JobPosting]]
    job_applications: Mapped[list[JobApplication]]
    status_changes: Mapped[list[ApplicationStatusHistory]]

class InternshipApplication(_Model):
    user_id: Mapped[int]
    company_name: Mapped[str]
    position_title: Mapped[str]
    job_description: Mapped[str]
    application_status: Mapped[str]
    deadline: Mapped[date | None]
    notes: Mapped[str | None]
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]
    user: Mapped[User]
    documents: Mapped[list[Document]]
    ai_results: Mapped[list[AIAnalysisResult]]
    interview_questions: Mapped[list[InterviewQuestion]]

class Document(_Model):
    user_id: Mapped[int]
    application_id: Mapped[int]
    document_type: Mapped[str]
    file_name: Mapped[str]
    file_url: Mapped[str]
    s3_key: Mapped[str]
    created_at: Mapped[datetime]
    user: Mapped[User]
    application: Mapped[InternshipApplication]
    job_application_links: Mapped[list[JobApplicationDocument]]

class CandidateProfile(_Model):
    user_id: Mapped[int]
    full_name: Mapped[str | None]
    university: Mapped[str | None]
    major: Mapped[str | None]
    graduation_year: Mapped[int | None]
    phone: Mapped[str | None]
    location: Mapped[str | None]
    linkedin_url: Mapped[str | None]
    github_url: Mapped[str | None]
    portfolio_url: Mapped[str | None]
    bio: Mapped[str | None]
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]
    user: Mapped[User]

class Company(_Model):
    owner_user_id: Mapped[int]
    name: Mapped[str]
    description: Mapped[str | None]
    website: Mapped[str | None]
    industry: Mapped[str | None]
    location: Mapped[str | None]
    logo_url: Mapped[str | None]
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]
    owner: Mapped[User]
    job_postings: Mapped[list[JobPosting]]

class JobPosting(_Model):
    company_id: Mapped[int]
    created_by_user_id: Mapped[int]
    title: Mapped[str]
    description: Mapped[str]
    requirements: Mapped[str | None]
    responsibilities: Mapped[str | None]
    location: Mapped[str | None]
    employment_type: Mapped[str]
    work_mode: Mapped[str]
    salary_min: Mapped[int | None]
    salary_max: Mapped[int | None]
    deadline: Mapped[date | None]
    status: Mapped[str]
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]
    company: Mapped[Company]
    created_by_user: Mapped[User]
    applications: Mapped[list[JobApplication]]

class JobApplication(_Model):
    job_posting_id: Mapped[int]
    candidate_user_id: Mapped[int]
    status: Mapped[str]
    cover_letter: Mapped[str | None]
    cover_letter_text: Mapped[str | None]
    candidate_note: Mapped[str | None]
    resume_document_id: Mapped[int | None]
    submitted_at: Mapped[datetime]
    updated_at: Mapped[datetime]
    job_posting: Mapped[JobPosting]
    candidate_user: Mapped[User]
    attached_documents: Mapped[list[JobApplicationDocument]]
    status_history: Mapped[list[ApplicationStatusHistory]]

class JobApplicationDocument(_Model):
    job_application_id: Mapped[int]
    document_id: Mapped[int]
    document_type: Mapped[str]
    attached_at: Mapped[datetime]
    created_at: Mapped[datetime]
    job_application: Mapped[JobApplication]
    document: Mapped[Document]

class ApplicationStatusHistory(_Model):
    job_application_id: Mapped[int]
    status: Mapped[str]
    old_status: Mapped[str | None]
    new_status: Mapped[str]
    note: Mapped[str | None]
    changed_by_user_id: Mapped[int | None]
    created_at: Mapped[datetime]
    job_application: Mapped[JobApplication]
    changed_by_user: Mapped[User | None]

class AIAnalysisResult(_Model):
    application_id: Mapped[int]
    match_score: Mapped[int]
    summary: Mapped[str]
    strengths: Mapped[list[str] | None]
    missing_skills: Mapped[list[str] | None]
    recommendations: Mapped[list[str] | None]
    created_at: Mapped[datetime]
    application: Mapped[InternshipApplication]

class InterviewQuestion(_Model):
    application_id: Mapped[int]
    question: Mapped[str]
    answer_hint: Mapped[str]
    created_at: Mapped[datetime]
    application: Mapped[InternshipApplication]
