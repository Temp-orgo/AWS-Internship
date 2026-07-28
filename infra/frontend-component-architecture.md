# Frontend Component Architecture

Last inspected: 2026-07-28

This document maps the current React component and service boundaries for the internship application frontend.

## Route And Component Tree

```mermaid
flowchart TD
    Root["main.jsx<br/>ReactDOM, BrowserRouter, AuthProvider"] --> App["App.jsx<br/>Suspense and route table"]

    App --> PublicRoutes["Public routes"]
    PublicRoutes --> Homepage["Homepage.jsx<br/>PublicHeader, HeroJourney, HeroVisual, ProductNarrative, FinalCta"]
    PublicRoutes --> AuthPages["Login.jsx, Register.jsx, Unauthorized.jsx"]
    Homepage --> LogoMarquee["components/home/LogoMarquee.jsx"]
    AuthPages --> AuthFooter["AppFooter.jsx<br/>auth tone"]

    App --> ProtectedShell["ProtectedRoute.jsx<br/>authenticated and role-gated workspace"]
    ProtectedShell --> Layout["Layout.jsx<br/>workspace shell, role nav, Outlet"]

    Layout --> AppSidebar["AppSidebar.jsx<br/>desktop nav, search, account, settings, logout"]
    Layout --> MobileDrawer["MobileSidebarDrawer.jsx<br/>mobile nav, search, account, logout"]
    Layout --> WorkspaceFooter["AppFooter.jsx<br/>workspace footer, hidden on chat"]
    Layout --> Outlet["React Router Outlet<br/>route-panel"]

    Outlet --> CandidateArea["Candidate workspace routes"]
    CandidateArea --> CandidatePages["CandidateDashboard, CandidateProfile, CandidateJobs,<br/>CandidateJobDetail, CandidateApply,<br/>CandidateJobApplications, CandidateJobApplicationDetail"]
    CandidatePages --> CandidateUI["components/candidate/CandidateUI.jsx<br/>Page, Hero, Section, Metric, Button,<br/>Empty, Loading, Inputs, Pagination, AnimatedList"]
    CandidatePages --> StatusBadge["StatusBadge.jsx"]

    Outlet --> TrackerArea["Personal tracker routes"]
    TrackerArea --> TrackerPages["ApplicationsList, ApplicationDetail,<br/>CreateApplication, EditApplication, AICVMatching"]
    TrackerPages --> ApplicationForm["ApplicationForm.jsx"]
    TrackerPages --> StatusBadge

    Outlet --> HrArea["HR workspace routes"]
    HrArea --> HrPages["HrDashboard, HrCompany, HrJobs,<br/>HrJobEditor, HrJobDetail,<br/>HrJobApplicants, HrApplicationDetail"]
    HrPages --> JobPostingForm["JobPostingForm.jsx"]
    HrPages --> StatCard["StatCard.jsx"]
    HrPages --> StatusBadge

    Outlet --> SharedProtected["Shared protected routes"]
    SharedProtected --> SearchResults["SearchResults.jsx"]
    SharedProtected --> Settings["Settings.jsx"]
    SharedProtected --> Chat["Chat.jsx"]

    Chat --> ChatComponents["ChatAvatar, ProfileHeader, ChannelRow,<br/>ConversationPanel, ChatCenter, BubbleMessage,<br/>ParticipantsView, SharedFilesPanel, NewChatDialog"]
    StatusBadge --> CandidateFormatters["CandidateUI.jsx<br/>formatStatusLabel"]
```

## Frontend Data Flow

```mermaid
flowchart LR
    AuthProvider["AuthProvider<br/>token, user, login, register, logout"] --> AuthApi["api/auth.js"]
    ReactPages["React pages"] --> ApiClient["api/client.js<br/>Axios base URL, bearer token,<br/>401 auth-expired event"]

    AuthApi --> ApiClient
    CandidatePages["Candidate pages"] --> CandidateApi["api/candidate.js<br/>api/jobs.js<br/>api/documents.js"]
    TrackerPages["Tracker pages"] --> ApplicationsApi["api/applications.js<br/>api/documents.js"]
    HrPages["HR pages"] --> HrApi["api/hr.js<br/>api/companies.js"]
    WorkflowPages["Workflow mutation pages"] --> Idempotency["useIdempotencyKeys.js<br/>idempotencyHeaders"]
    ProcessingViews["AI and async status views"] --> ProcessingApi["api/processingJobs.js<br/>useProcessingJobStatus.js"]

    CandidateApi --> ApiClient
    ApplicationsApi --> ApiClient
    HrApi --> ApiClient
    Idempotency --> CandidateApi
    Idempotency --> HrApi
    Idempotency --> JobsApi["api/jobs.js"]
    ProcessingApi --> ApiClient

    ApiClient --> FastAPI["backend/app/main.py<br/>FastAPI application"]
    FastAPI --> BackendRouters["routers/auth.py<br/>routers/applications.py<br/>routers/documents.py<br/>routers/ai.py<br/>routers/dashboard.py<br/>routers/candidate.py<br/>routers/companies.py<br/>routers/jobs.py<br/>routers/hr.py<br/>routers/processing_jobs.py"]
    BackendRouters --> BackendServices["backend services and workers<br/>documents, storage, AI clients,<br/>processing jobs, workflow commands,<br/>idempotency, outbox"]
    BackendServices --> Postgres["PostgreSQL<br/>models and schemas"]
    BackendServices --> AIService["ai_service/app.py<br/>parse-job, parse-cv, match-applications"]
```

## Chat Boundary

```mermaid
flowchart LR
    ChatPage["Chat.jsx"] --> ChatApi["api/chat.js<br/>chatApi Axios client<br/>createChatSocket"]

    ChatApi --> ChatHttp["chat-service HTTP routes"]
    ChatApi --> SocketIO["Socket.IO connection<br/>userId, chatUserId, appUserId, email"]

    ChatHttp --> UserRoutes["routes/userRoutes.js<br/>/api/auth/check-auth"]
    ChatHttp --> MessageRoutes["routes/messageRoutes.js<br/>/api/messages/users<br/>/api/messages/:id<br/>/api/messages/send/:id"]
    ChatHttp --> GroupRoutes["routes/groupRoutes.js<br/>/api/groups<br/>/api/groups/create<br/>/api/groups/:groupId/messages<br/>/api/groups/:groupId/send"]

    SocketIO --> ServerEvents["chat-service/server.js<br/>getOnlineUsers<br/>conversation:join<br/>message:send<br/>message:new"]
    MessageRoutes --> DirectEvents["messageController.js<br/>newMessage, messageEdited, messageDeleted"]
    GroupRoutes --> GroupEvents["groupController.js<br/>newGroupMessage, groupMessageEdited,<br/>groupMessageDeleted, addedToGroup, removedFromGroup"]

    ServerEvents --> Redis["Redis Socket.IO adapter"]
    UserRoutes --> DynamoDB["DynamoDB chat repositories"]
    MessageRoutes --> DynamoDB
    GroupRoutes --> DynamoDB
```

## Source Map

| Area | Current source files |
| --- | --- |
| Frontend entry | `frontend/src/main.jsx`, `frontend/src/App.jsx` |
| Auth state and guards | `frontend/src/context/AuthContext.jsx`, `frontend/src/routes/ProtectedRoute.jsx`, `frontend/src/routes/RoleHomeRedirect.jsx` |
| Workspace shell | `frontend/src/components/Layout.jsx`, `frontend/src/components/AppSidebar.jsx`, `frontend/src/components/MobileSidebarDrawer.jsx`, `frontend/src/components/AppFooter.jsx` |
| Shared UI | `frontend/src/components/Alert.jsx`, `frontend/src/components/StatusBadge.jsx`, `frontend/src/components/StatCard.jsx` |
| Candidate UI primitives | `frontend/src/components/candidate/CandidateUI.jsx` |
| Forms | `frontend/src/components/ApplicationForm.jsx`, `frontend/src/components/JobPostingForm.jsx` |
| Public page | `frontend/src/pages/Homepage.jsx`, `frontend/src/pages/Homepage.css`, `frontend/src/components/home/LogoMarquee.jsx` |
| Candidate pages | `frontend/src/pages/CandidateDashboard.jsx`, `frontend/src/pages/CandidateProfile.jsx`, `frontend/src/pages/CandidateJobs.jsx`, `frontend/src/pages/CandidateJobDetail.jsx`, `frontend/src/pages/CandidateApply.jsx`, `frontend/src/pages/CandidateJobApplications.jsx`, `frontend/src/pages/CandidateJobApplicationDetail.jsx` |
| Personal tracker pages | `frontend/src/pages/ApplicationsList.jsx`, `frontend/src/pages/ApplicationDetail.jsx`, `frontend/src/pages/CreateApplication.jsx`, `frontend/src/pages/EditApplication.jsx`, `frontend/src/pages/AICVMatching.jsx` |
| HR pages | `frontend/src/pages/HrDashboard.jsx`, `frontend/src/pages/HrCompany.jsx`, `frontend/src/pages/HrJobs.jsx`, `frontend/src/pages/HrJobEditor.jsx`, `frontend/src/pages/HrJobDetail.jsx`, `frontend/src/pages/HrJobApplicants.jsx`, `frontend/src/pages/HrApplicationDetail.jsx` |
| Shared protected pages | `frontend/src/pages/SearchResults.jsx`, `frontend/src/pages/Settings.jsx`, `frontend/src/pages/Chat.jsx` |
| Backend API client | `frontend/src/api/client.js` plus `auth.js`, `applications.js`, `candidate.js`, `companies.js`, `dashboard.js`, `documents.js`, `hr.js`, `jobs.js`, `processingJobs.js` |
| Chat client | `frontend/src/api/chat.js` |
| FastAPI backend routes | `backend/app/main.py`, `backend/app/routers/` |
| Chat service | `chat-service/server.js`, `chat-service/routes/`, `chat-service/controller/`, `chat-service/repositories/chatRepository.js` |
