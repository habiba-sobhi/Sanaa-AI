"""Main FastAPI Application Entrypoint for Sana'a AI."""

from contextlib import asynccontextmanager
import logging
import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, Response

from app.api.routes import router
from app.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()


def warm_up_services() -> None:
    """Preload singleton RAG index, NLP/ML modules, session storage, and LLM client."""
    try:
        from app.core.memory import get_session_storage
        from app.core.rag import get_retriever
        from app.services.llm_service import get_llm_service
        import numpy  # noqa: F401
        from sklearn.metrics.pairwise import cosine_similarity  # noqa: F401
        from app.core import arabic_nlp  # noqa: F401

        get_session_storage(settings.MAX_HISTORY_TURNS)
        get_retriever()
        get_llm_service(settings)
    except Exception as exc:
        logger.warning(f"Startup warmup encountered non-fatal issue: {exc}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Warm up local singletons on server startup to eliminate first-request latency."""
    warm_up_services()
    yield


app = FastAPI(
    title=settings.APP_NAME,
    description="Multilingual AI Maintenance Assistant for Home Appliances & Skilled Trades (Graduation Project)",
    version="0.2.0",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)

# Enable CORS so the future Sana'a Mobile/Web Frontend can communicate seamlessly
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Allows all origins during development
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include API endpoints
app.include_router(router)

# Paths for Frontend Assets
FRONTEND_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "frontend")


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
@app.get("/chat", response_class=HTMLResponse, include_in_schema=False)
def serve_chat_ui():
    """Serves the Sana'a AI Chatbot Web Interface (Imported from Figma)."""
    index_file = os.path.join(FRONTEND_DIR, "index.html")
    if os.path.exists(index_file):
        with open(index_file, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read(), headers={"Cache-Control": "no-store"})
    return HTMLResponse("<h2>Sana'a Frontend not found</h2>", status_code=404)


@app.get("/styles.css", include_in_schema=False)
def serve_css():
    """Serves the Figma design system stylesheet."""
    css_file = os.path.join(FRONTEND_DIR, "styles.css")
    if os.path.exists(css_file):
        with open(css_file, "r", encoding="utf-8") as f:
            return Response(content=f.read(), media_type="text/css", headers={"Cache-Control": "no-store"})
    return Response(status_code=404)


@app.get("/app.js", include_in_schema=False)
def serve_js():
    """Serves the Chatbot frontend client logic."""
    js_file = os.path.join(FRONTEND_DIR, "app.js")
    if os.path.exists(js_file):
        with open(js_file, "r", encoding="utf-8") as f:
            return Response(content=f.read(), media_type="application/javascript", headers={"Cache-Control": "no-store"})
    return Response(status_code=404)
