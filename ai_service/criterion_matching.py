from typing import Optional, List, Any

def categorize_criterion(query: str, name: str = "") -> Optional[str]:
    q_lower = name.lower() if name else query.split(" - ")[0].lower()
    if any(x in q_lower for x in ["degree", "bachelor", "computer science", "software engineering", "education"]):
        return "education_degree"
    if any(x in q_lower for x in ["programming language", "programming", "coding language"]):
        return "programming_language"
    if any(x in q_lower for x in ["database", "database management", "dbms", "sql"]):
        return "database"
    if any(x in q_lower for x in ["version control", "source control", "git", "svn", "tfs"]):
        return "version_control"
    if any(x in q_lower for x in ["code writing", "writing code", "coding", "code implementation", "software implementation", "code optimization", "optimization", "performance improvement", "development efficiency"]):
        return "code_writing_optimization"
    if any(x in q_lower for x in ["testing", "debugging", "defect fixing", "bug fixing", "troubleshoot", "quality assurance", "software defects"]):
        return "testing_debugging"
    if any(x in q_lower for x in ["system maintenance", "software maintenance", "application maintenance", "system support", "application support", "production support", "maintain existing systems", "support existing applications"]):
        return "maintenance_support"
    if any(x in q_lower for x in ["problem-solving", "problem solving", "solve problems", "resolve issues", "troubleshooting"]):
        return "problem_solving"
    if any(x in q_lower for x in ["analytical", "analysis", "analyze", "critical thinking", "requirements analysis"]):
        return "analytical_skills"
    return None

def get_exact_match_score(category: str, query: str, e: Any) -> Optional[float]:
    q_lower = query.lower()
    name = (e.name or "").lower().strip()
    text = (e.source_text or "").lower()
    
    if category == "education_degree" and e.evidence_type == "education":
        if "computer science" in text or "software engineering" in text:
            return 1.0
            
    if category == "programming_language" and e.evidence_type == "technical_skill":
        langs = ["c#.net", "javascript", "java", "python", "c++", "ruby", "php", "typescript", "golang", "swift", "kotlin"]
        crit_langs = [l for l in langs if l in q_lower]
        if crit_langs and any(l == name for l in crit_langs):
            return 1.0
        if not crit_langs and any(l == name for l in langs):
            return 1.0
            
    if category == "database" and e.evidence_type == "technical_skill":
        dbs = ["ms sql server", "mysql", "postgresql", "mongodb", "oracle"]
        crit_dbs = [db for db in dbs if db in q_lower]
        if crit_dbs and any(db == name for db in crit_dbs):
            return 1.0
        if not crit_dbs and any(db == name for db in dbs):
            return 1.0

    if category == "version_control" and e.evidence_type == "technical_skill":
        vcs = ["git", "tfs", "svn"]
        crit_vcs = [v for v in vcs if v in q_lower]
        if crit_vcs and any(v == name for v in crit_vcs):
            return 1.0
        if not crit_vcs and any(v == name for v in vcs):
            return 1.0
            
    return None

def prioritize_evidence(category: str, query: str, evidence_items: list) -> list:
    q_lower = query.lower()
    preferred = []
    
    if category == "education_degree":
        preferred = [e for e in evidence_items if e.evidence_type == "education"]
    elif category == "programming_language":
        langs = ["c#.net", "javascript", "java", "python", "c++", "ruby", "php", "typescript", "golang", "swift", "kotlin"]
        crit_langs = [l for l in langs if l in q_lower]
        for e in evidence_items:
            if e.evidence_type == "technical_skill":
                name = (e.name or "").lower().strip()
                if any(l == name or l in name for l in langs):
                    preferred.append(e)
    elif category == "database":
        dbs = ["ms sql server", "mysql", "postgresql", "sql server", "mongodb", "oracle", "sql", "dbms"]
        for e in evidence_items:
            if e.evidence_type == "technical_skill":
                name = (e.name or "").lower().strip()
                if any(db == name or db in name for db in dbs):
                    preferred.append(e)
    elif category == "version_control":
        vcs = ["git", "tfs", "svn"]
        for e in evidence_items:
            if e.evidence_type == "technical_skill":
                name = (e.name or "").lower().strip()
                if name in vcs:
                    preferred.append(e)
    elif category == "code_writing_optimization":
        for e in evidence_items:
            if e.evidence_type in ["work_experience", "project_experience"]:
                text = f"{e.name or ''} {e.source_text or ''}".lower()
                if any(x in text for x in ["develop", "implement", "build", "code", "module", "framework", "functionality", "backend service"]):
                    preferred.append(e)
        if preferred:
            def cwo_score(e):
                text = f"{e.name or ''} {e.source_text or ''}".lower()
                return sum(1 for x in ["optimize", "improve", "reduce", "save", "efficiency", "performance", "development time", "deployment time"] if x in text)
            max_score = max(cwo_score(e) for e in preferred)
            if max_score > 0:
                preferred = [e for e in preferred if cwo_score(e) == max_score]
    elif category == "testing_debugging":
        for e in evidence_items:
            if e.evidence_type in ["work_experience", "project_experience"]:
                text = f"{e.name or ''} {e.source_text or ''}".lower()
                if any(x in text for x in ["test", "testing", "debug", "debugging", "bug", "bugs", "defect", "defects", "fix", "validation", "quality"]):
                    preferred.append(e)
    elif category == "maintenance_support":
        for e in evidence_items:
            if e.evidence_type in ["work_experience", "project_experience"]:
                text = f"{e.name or ''} {e.source_text or ''}".lower()
                if any(x in text for x in ["maintain", "maintenance", "support", "fix", "defect", "bug", "troubleshoot", "existing application", "additional functionality", "technical guide"]):
                    preferred.append(e)
        if preferred:
            def ms_score(e):
                text = f"{e.name or ''} {e.source_text or ''}".lower()
                return sum(1 for x in ["fix", "defect", "application", "additional functionality", "technical guide"] if x in text)
            max_score = max(ms_score(e) for e in preferred)
            if max_score > 0:
                preferred = [e for e in preferred if ms_score(e) == max_score]
    elif category == "problem_solving":
        for e in evidence_items:
            if e.evidence_type in ["work_experience", "project_experience"]:
                text = f"{e.name or ''} {e.source_text or ''}".lower()
                if any(x in text for x in ["fix", "solve", "resolve", "improve", "reduce", "save", "validation", "defect", "issue", "framework", "workflow"]):
                    preferred.append(e)
        if preferred:
            def ps_score(e):
                text = f"{e.name or ''} {e.source_text or ''}".lower()
                return sum(1 for x in ["validation framework", "development time", "workflow", "deployment time", "application defect"] if x in text)
            max_score = max(ps_score(e) for e in preferred)
            if max_score > 0:
                preferred = [e for e in preferred if ps_score(e) == max_score]
    elif category == "analytical_skills":
        for e in evidence_items:
            if e.evidence_type in ["work_experience", "project_experience"]:
                text = f"{e.name or ''} {e.source_text or ''}".lower()
                if any(x in text for x in ["analysis", "object-oriented analysis", "design", "database design", "database schema", "requirements", "clarify requirements", "architecture", "stakeholder requirements"]):
                    preferred.append(e)
        if preferred:
            def as_score(e):
                text = f"{e.name or ''} {e.source_text or ''}".lower()
                return sum(1 for x in ["object-oriented analysis", "database design", "database schema", "requirements analysis", "clarify requirement", "architecture"] if x in text)
            max_score = max(as_score(e) for e in preferred)
            if max_score > 0:
                preferred = [e for e in preferred if as_score(e) == max_score]
                    
    return preferred if preferred else evidence_items


def apply_partial_floor(category: Optional[str], best_score: float, evidence_doc: str, partial_threshold: float) -> float:
    if not category:
        return best_score
        
    ev_lower = evidence_doc.lower()
    
    if category == "problem_solving":
        ps_actions = ["fix", "solve", "resolve", "validation", "defect", "issue", "improve", "reduce"]
        ps_outcomes = ["framework", "workflow", "development time", "deployment time", "saved", "decreased", "reduced", "percentage"]
        if any(x in ev_lower for x in ps_actions) and any(x in ev_lower for x in ps_outcomes):
            if not (ev_lower.startswith("[technical_skill] teamwork") or ev_lower.startswith("[technical_skill] communication")):
                return max(best_score, partial_threshold)
                
    elif category == "analytical_skills":
        as_artifacts = ["analysis", "object-oriented analysis", "database design", "database schema", "requirements analysis", "clarify requirements", "architecture", "stakeholder requirements"]
        if any(x in ev_lower for x in as_artifacts):
            if not (ev_lower.startswith("[technical_skill] teamwork") or ev_lower.startswith("[technical_skill] communication") or ev_lower.startswith("[technical_skill] c#.net")):
                return max(best_score, partial_threshold)
                
    elif category == "code_writing_optimization":
        cwo_actions = ["develop", "implement", "build", "code", "module", "framework", "functionality", "backend service"]
        cwo_outcomes = ["optimize", "improve", "reduce", "save", "efficiency", "performance", "development time", "deployment time", "percentage"]
        if any(x in ev_lower for x in cwo_actions) and any(x in ev_lower for x in cwo_outcomes):
            if not ev_lower.startswith("[technical_skill] c#.net"):
                return max(best_score, partial_threshold)
                
    elif category == "maintenance_support":
        ms_contexts = ["application", "system", "software", "production"]
        ms_actions = ["maintain", "maintenance", "support", "fix", "defect", "bug", "troubleshoot", "repair"]
        if any(x in ev_lower for x in ms_contexts) and any(x in ev_lower for x in ms_actions):
            if not (ev_lower.startswith("[other] technical documentation") or ev_lower.startswith("[technical_skill] github")):
                return max(best_score, partial_threshold)

    return best_score
