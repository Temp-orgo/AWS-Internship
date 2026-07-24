import { useEffect, useState, useRef } from "react";
import { Link, useParams } from "react-router-dom";

import { getErrorMessage } from "../api/client";
import { getHrJob, getHrJobApplications, triggerJobRerank, getLatestJobRerank, retryApplicationCvParse, deleteHrApplication } from "../api/hr";
import { Alert } from "../components/Alert";
import { StatusBadge } from "../components/StatusBadge";

export function HrJobApplicants() {
  const { jobId } = useParams();
  const [job, setJob] = useState(null);
  const [applications, setApplications] = useState([]);
  const [latestRun, setLatestRun] = useState(null);
  const [error, setError] = useState("");
  const [isLoading, setIsLoading] = useState(true);
  const [isReranking, setIsReranking] = useState(false);
  const [deletingId, setDeletingId] = useState(null);
  const pollingRef = useRef(null);
  const cvPollingRef = useRef(null);

  const stopPolling = () => {
    if (pollingRef.current) {
      clearInterval(pollingRef.current);
      pollingRef.current = null;
    }
    if (cvPollingRef.current) {
      clearInterval(cvPollingRef.current);
      cvPollingRef.current = null;
    }
  };

  const stopCvPolling = () => {
    if (cvPollingRef.current) {
      clearInterval(cvPollingRef.current);
      cvPollingRef.current = null;
    }
  };

  const loadLatestRun = async () => {
    try {
      const response = await getLatestJobRerank(jobId);
      if (response.data) {
        setLatestRun(response.data);
        if (response.data.status === "completed" || response.data.status === "failed") {
          stopPolling();
          setIsReranking(false);
        } else if (response.data.status === "pending" || response.data.status === "processing") {
          setIsReranking(true);
        }
      }
    } catch (err) {
      console.error("Failed to load latest rerank", err);
    }
  };

  const refreshApplications = async () => {
    try {
      const response = await getHrJobApplications(jobId);
      setApplications(response.data);
      // Stop CV polling when no apps are pending/processing
      const hasPending = response.data.some(
        a => a.ai_cv_parse_status === "pending" || a.ai_cv_parse_status === "processing"
      );
      if (!hasPending) {
        stopCvPolling();
      }
    } catch (err) {
      console.error("Failed to refresh applications", err);
    }
  };

  useEffect(() => {
    async function loadData() {
      setError("");
      try {
        const [jobResponse, applicationsResponse] = await Promise.all([
          getHrJob(jobId),
          getHrJobApplications(jobId)
        ]);
        setJob(jobResponse.data);
        setApplications(applicationsResponse.data);
        await loadLatestRun();

        // Start CV polling if any apps are pending/processing
        const hasPending = applicationsResponse.data.some(
          a => a.ai_cv_parse_status === "pending" || a.ai_cv_parse_status === "processing"
        );
        if (hasPending && !cvPollingRef.current) {
          cvPollingRef.current = setInterval(refreshApplications, 3000);
        }
      } catch (err) {
        setError(getErrorMessage(err));
      } finally {
        setIsLoading(false);
      }
    }
    loadData();
    return stopPolling;
  }, [jobId]);

  useEffect(() => {
    if (isReranking && !pollingRef.current) {
      pollingRef.current = setInterval(() => {
        loadLatestRun();
      }, 2000);
    } else if (!isReranking) {
      stopPolling();
    }
    return stopPolling;
  }, [isReranking, jobId]);

  const handleRerank = async () => {
    if (isReranking) return;
    setError("");
    setIsReranking(true);
    try {
      const response = await triggerJobRerank(jobId);
      setLatestRun(response.data);
    } catch (err) {
      setIsReranking(false);
      const msg = getErrorMessage(err);
      if (err.response?.status === 401 || err.response?.status === 403) {
        setError("You are not authorized to rerank this job.");
      } else if (msg.toLowerCase().includes("job criteria")) {
        setError("Job criteria are not ready yet.");
      } else if (msg.toLowerCase().includes("no parsed cvs")) {
        setError("No AI-ready CVs are available.");
      } else if (msg.toLowerCase().includes("connection refused") || msg.toLowerCase().includes("timeout") || msg.toLowerCase().includes("unavailable")) {
        setError("AI reranking is temporarily unavailable. Please try again.");
      } else if (err.response?.status === 500) {
        setError("The AI service connection is not configured correctly.");
      } else if (err.response?.status === 409 || msg.toLowerCase().includes("already running")) {
        // Just resume polling
      } else {
        setError("An unexpected error occurred. Please try again.");
      }
    }
  };

  const handleRetryCvParse = async (e, applicationId) => {
    e.preventDefault();
    e.stopPropagation();

    // Optimistically update the UI
    setApplications(apps => apps.map(app => 
      app.id === applicationId 
        ? { ...app, ai_cv_parse_status: "pending" } 
        : app
    ));

    // Ensure CV polling is running
    if (!cvPollingRef.current) {
      cvPollingRef.current = setInterval(refreshApplications, 3000);
    }

    try {
      await retryApplicationCvParse(applicationId);
      // Reload applications immediately once to get exact DB state
      refreshApplications();
    } catch (err) {
      console.error("Failed to retry CV parse", err);
      setError("Failed to retry CV parse: " + getErrorMessage(err));
      // Refresh to revert optimistic update
      refreshApplications();
    }
  };

  const handleDelete = async (applicationId) => {
    if (deletingId) return;
    if (!window.confirm("Remove this application from the job? This will not delete the candidate’s account.")) return;
    setDeletingId(applicationId);
    setError("");
    try {
      await deleteHrApplication(applicationId);
      await loadLatestRun();
      await refreshApplications();
    } catch (err) {
      setError("Failed to delete application: " + getErrorMessage(err));
    } finally {
      setDeletingId(null);
    }
  };

  const getAiStatusText = (status) => {
    switch(status) {
      case "not_started": return "Not analyzed";
      case "pending": return "Waiting for AI";
      case "processing": return "Analyzing CV...";
      case "completed": return "AI ready";
      case "failed": return "CV analysis failed";
      default: return "Not analyzed";
    }
  };

  // Compute display applications
  let displayApps = [...applications];
  const hasCompletedRun = latestRun?.status === "completed";
  
  if (hasCompletedRun && latestRun.application_results) {
    const resultsMap = {};
    latestRun.application_results.forEach(res => {
      resultsMap[res.job_application_id] = res;
    });

    displayApps.sort((a, b) => {
      const resA = resultsMap[a.id];
      const resB = resultsMap[b.id];
      if (resA && resB) {
        return (resA.rank_position || Number.MAX_SAFE_INTEGER) - (resB.rank_position || Number.MAX_SAFE_INTEGER);
      }
      if (resA) return -1;
      if (resB) return 1;
      // Fallback
      return new Date(b.submitted_at) - new Date(a.submitted_at);
    });
    
    // Attach rank to app
    displayApps = displayApps.map(app => {
      const res = resultsMap[app.id];
      return { ...app, rank_position: res?.rank_position, criterion_results: res?.criterion_results_json };
    });
  }

  const aiReadyCount = applications.filter(a => a.ai_cv_parse_status === "completed").length;
  const isJobAiReady = job?.ai_parse_status === "completed";
  const canRerank = applications.length > 1 && isJobAiReady && aiReadyCount >= 2;

  let buttonLabel = "AI Rerank Candidates";
  if (isReranking) buttonLabel = "AI Reranking...";
  else if (hasCompletedRun) buttonLabel = "Rerank Again";

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-zinc-950">Applicants</h1>
          <p className="mt-1 text-sm text-zinc-500">
            {job ? `${job.company.name} — ${job.title}` : "Review submitted candidates for this job."}
          </p>
        </div>
        {applications.length > 1 && (
          <div className="flex items-center gap-3">
            <span className="text-sm text-zinc-500">
              {aiReadyCount} of {applications.length} applicants are AI-ready.
            </span>
            <button
              onClick={handleRerank}
              disabled={isReranking || !canRerank}
              title={!canRerank ? (aiReadyCount < 2 ? "At least two AI-ready CVs are required." : !isJobAiReady ? "Job criteria are still being analyzed." : "") : ""}
              className="inline-flex items-center rounded-lg bg-zinc-900 px-4 py-2 text-sm font-semibold text-white hover:bg-zinc-800 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {buttonLabel}
            </button>
          </div>
        )}
      </div>

      {isReranking && (
        <Alert>AI is comparing job criteria with evidence found in candidate CVs...</Alert>
      )}

      {latestRun?.status === "failed" && (
        <Alert>AI reranking failed. Please try again.</Alert>
      )}

      {error && <Alert>{error}</Alert>}

      <div className="overflow-hidden rounded-lg border border-zinc-200 bg-white shadow-sm">
        {isLoading ? (
          <p className="p-5 text-sm text-zinc-500">Loading applicants</p>
        ) : applications.length === 0 ? (
          <p className="p-5 text-sm text-zinc-500">No applicants yet.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-zinc-200 text-sm">
              <thead className="bg-zinc-50 text-left text-xs font-semibold uppercase text-zinc-500">
                <tr>
                  {hasCompletedRun && <th className="px-4 py-3">Rank</th>}
                  <th className="px-4 py-3">Candidate</th>
                  <th className="px-4 py-3">Submitted</th>
                  <th className="px-4 py-3">Status</th>
                  <th className="px-4 py-3">CV AI Status</th>
                  {hasCompletedRun && <th className="px-4 py-3">AI Criteria Match</th>}
                  <th className="px-4 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-100">
                {displayApps.map((application) => {
                  let aiStatusLabel = "Profile unavailable";
                  if (hasCompletedRun) {
                    if (application.ai_cv_parse_status === "pending" || application.ai_cv_parse_status === "processing") aiStatusLabel = "CV analysis pending";
                    else if (application.ai_cv_parse_status === "failed") aiStatusLabel = "CV analysis failed";
                    else if (application.criterion_results) {
                      const criteria = Array.isArray(application.criterion_results) ? application.criterion_results : [];
                      const supported = criteria.filter(c => c.status === "matched").length;
                      const req = criteria.filter(c => c.status === "matched" && (c.importance || "").toLowerCase() === "required").length;
                      const pref = criteria.filter(c => c.status === "matched" && (c.importance || "").toLowerCase() === "preferred").length;
                      aiStatusLabel = (
                        <div className="text-xs text-zinc-600">
                          <div className="font-medium">{supported} of {criteria.length} criteria supported</div>
                          <div>{req} required · {pref} preferred matched</div>
                        </div>
                      );
                    }
                  }

                  return (
                    <tr key={application.id} className="hover:bg-zinc-50">
                      {hasCompletedRun && (
                        <td className="px-4 py-3 font-semibold text-zinc-900">
                          {application.rank_position ? `#${application.rank_position}` : "-"}
                        </td>
                      )}
                      <td className="px-4 py-3">
                        <p className="font-medium text-zinc-950">{application.candidate_name}</p>
                        <p className="text-zinc-500">{application.candidate_email}</p>
                      </td>
                      <td className="px-4 py-3 text-zinc-600">
                        {new Date(application.submitted_at).toLocaleString()}
                      </td>
                      <td className="px-4 py-3"><StatusBadge status={application.status} /></td>
                      <td className="px-4 py-3 text-zinc-600">
                        <div className="flex flex-col items-start gap-1">
                          <span className="text-xs font-medium bg-zinc-100 text-zinc-700 px-2 py-0.5 rounded-full">
                            {getAiStatusText(application.ai_cv_parse_status)}
                          </span>
                          {application.ai_cv_parse_status === "failed" && (
                            <button 
                              onClick={(e) => handleRetryCvParse(e, application.id)}
                              className="text-xs font-medium text-blue-600 hover:underline"
                            >
                              Retry
                            </button>
                          )}
                        </div>
                      </td>
                      {hasCompletedRun && (
                        <td className="px-4 py-3 text-zinc-600">
                          {aiStatusLabel}
                        </td>
                      )}
                      <td className="px-4 py-3 text-right">
                        <div className="flex items-center justify-end gap-2">
                          <Link
                            to={`/hr/applications/${application.id}`}
                            className="inline-flex rounded-lg border border-zinc-200 px-3 py-2 text-sm font-semibold text-zinc-700 hover:bg-zinc-100"
                          >
                            View
                          </Link>
                          <button
                            onClick={() => handleDelete(application.id)}
                            disabled={deletingId === application.id}
                            className="inline-flex rounded-lg border border-red-200 px-3 py-2 text-sm font-semibold text-red-600 hover:bg-red-50 disabled:opacity-50"
                          >
                            {deletingId === application.id ? "..." : "Remove"}
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
      <p className="text-xs text-zinc-400 text-center">
        AI ranking is based only on evidence found in submitted CVs and the job criteria. HR should review each application before making a decision.
      </p>
    </div>
  );
}
