import { api } from "./client";

export async function getHrDashboard() {
  return api.get("/hr/dashboard");
}

export async function getHrJobs() {
  return api.get("/hr/jobs");
}

export async function getHrJob(jobId) {
  return api.get(`/hr/jobs/${jobId}`);
}

export async function createHrJob(payload) {
  return api.post("/hr/jobs", payload);
}

export async function updateHrJob(jobId, payload) {
  return api.put(`/hr/jobs/${jobId}`, payload);
}

export async function deleteHrJob(jobId) {
  return api.delete(`/hr/jobs/${jobId}`);
}

export async function updateHrJobStatus(jobId, status) {
  return api.patch(`/hr/jobs/${jobId}/status`, { status });
}

export async function getHrJobApplications(jobId) {
  return api.get(`/hr/jobs/${jobId}/applications`);
}

export async function getHrApplication(applicationId) {
  return api.get(`/hr/applications/${applicationId}`);
}

export async function getHrApplicationDocuments(applicationId) {
  return api.get(`/hr/applications/${applicationId}/documents`).then((res) => res.data);
}

export async function deleteHrApplication(applicationId) {
  return api.delete(`/hr/applications/${applicationId}`);
}

export async function requestJobRerank(jobId) {
  return api.post(`/hr/jobs/${jobId}/rerank`).then((res) => res.data);
}

export async function updateHrApplicationStatus(applicationId, payload) {
  return api.patch(`/hr/applications/${applicationId}/status`, payload);
}

export async function getHrDocumentDownloadUrl(documentId) {
  return api.get(`/hr/documents/${documentId}/download-url`);
}

/**
 * @typedef {"not_started" | "pending" | "processing" | "completed" | "failed"} AIParseStatus
 * @typedef {"not_started" | "pending" | "processing" | "completed" | "failed"} CVParseStatus
 * @typedef {"pending" | "processing" | "completed" | "failed"} RerankRunStatus
 * @typedef {"matched" | "not_matched"} CriterionMatchStatus
 * @typedef {"unevaluated" | "ranked" | "unavailable"} RankingState
 *
 * @typedef {Object} CriterionMatchResult
 * @property {number} criterion_index
 * @property {string} criterion_name
 * @property {string|null} [criterion_source_text]
 * @property {string} importance
 * @property {CriterionMatchStatus} status
 * @property {string} explanation
 * @property {string|null} [evidence_text]
 * @property {string|null} [evidence_name]
 * @property {number|null} [internal_evidence_score]
 *
 * @typedef {Object} ApplicationRerankResult
 * @property {number} id
 * @property {number} job_application_id
 * @property {CriterionMatchResult[]} criterion_results_json
 * @property {number|null} global_relevance_score
 * @property {string} created_at
 *
 * @typedef {Object} JobRerankRun
 * @property {number} id
 * @property {number} job_posting_id
 * @property {number|null} created_by_user_id
 * @property {RerankRunStatus} status
 * @property {string|null} model_name
 * @property {string|null} error_message
 * @property {string} created_at
 * @property {string|null} completed_at
 * @property {ApplicationRerankResult[]} application_results
 */

/**
 * Triggers a new AI rerank run for the given job.
 * @param {number|string} jobId
 * @returns {Promise<{data: JobRerankRun}>}
 */
export async function triggerJobRerank(jobId) {
  return api.post(`/hr/jobs/${jobId}/rerank`);
}

/**
 * Gets all rerank runs for a given job.
 * @param {number|string} jobId
 * @returns {Promise<{data: JobRerankRun[]}>}
 */
export async function getJobRerankRuns(jobId) {
  return api.get(`/hr/jobs/${jobId}/reranks`);
}

/**
 * Gets the latest rerank run for a job, if any.
 * @param {number|string} jobId
 * @returns {Promise<{data: JobRerankRun|null}>}
 */
export async function getLatestJobRerank(jobId) {
  const response = await getJobRerankRuns(jobId);
  const runs = response.data || [];
  if (runs.length === 0) return { data: null };
  return { data: runs[0] }; // Assuming the backend returns them sorted desc, or we could sort here.
}

/**
 * Retries manual CV parse for a specific application.
 * @param {number|string} applicationId 
 */
export async function retryApplicationCvParse(applicationId) {
  return api.post(`/hr/applications/${applicationId}/parse-cv`);
}
