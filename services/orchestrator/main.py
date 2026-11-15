from fastapi import FastAPI

app = FastAPI(title="FormationAI Orchestrator", version="0.1.0")

@app.get("/health/live")
def health():
    return {"status": "healthy", "service": "orchestrator", "mode": "disabled"}

# Phase 2 adds authenticated internal planning and LangGraph orchestration.
# Phase 1 deliberately offers no code execution or workflow mutation endpoints.
