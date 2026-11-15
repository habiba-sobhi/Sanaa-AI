# Sana’a AI — Home Maintenance Assistant (Backend Service)

Sana’a AI is a modular, RAG-grounded maintenance chatbot service built with **FastAPI** and **Google Gemini Flash**. It provides safe, bilingual (Egyptian Arabic, Modern Standard Arabic, and English) preliminary troubleshooting and technician escalation for home appliances and skilled trades.

---

## 🚀 Quick Start

### 1. Requirements
- Python 3.11, 3.12, or 3.13 installed.
- Free Google Gemini API Key from [Google AI Studio](https://aistudio.google.com/).

### 2. Environment Setup

```powershell
# Create virtual environment (if not already created)
py -m venv venv

# Activate virtual environment
.\venv\Scripts\Activate.ps1

# Upgrade pip and install dependencies
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 3. Configure Environment & Security Keys

Copy `.env.example` to `.env`:

```powershell
cp .env.example .env
```

Edit `.env` and configure your keys:

```ini
# Gemini API Key (Required for AI responses)
GEMINI_API_KEY="your-actual-api-key-here"

# Admin Secret Token (Required for Knowledge-Base Management)
# Generate a strong 64-character hex secret:
# python -c "import secrets; print(secrets.token_hex(32))"
ADMIN_TOKEN="your-secure-random-admin-token"
```

> **Security Note:** Never commit `.env` or hardcode `ADMIN_TOKEN` or `GEMINI_API_KEY` into frontend files or Git repositories. Both variables are strictly read from the environment at server runtime. If `ADMIN_TOKEN` is unset or empty, all knowledge base mutation endpoints are automatically disabled (HTTP 503).

### 4. Run the Development Server

```powershell
uvicorn app.main:app --reload --port 8000
```

Open your browser at:
- **Interactive API Documentation (Swagger UI):** [http://localhost:8000/docs](http://localhost:8000/docs)
- **Alternative Docs (ReDoc):** [http://localhost:8000/redoc](http://localhost:8000/redoc)
- **Health Check:** [http://localhost:8000/health](http://localhost:8000/health)

---

## 🧪 Running Automated Tests

```powershell
pytest
```

---

## 📡 API Endpoints (for Sana'a Mobile & Web Frontend)

### Public Endpoints (No Authentication Required)

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/health` | Check service health and LLM provider status |
| `POST` | `/api/v1/chat` | Send a troubleshooting query (text or multimodal base64 image), run safety, RAG, and receive structured guidance |
| `GET` | `/api/v1/chat/history/{session_id}` | Retrieve history turns for an active session |
| `POST` | `/api/v1/chat/reset` | Clear conversation history for a session |
| `POST` | `/api/v1/booking/request` | Submit a technician visit booking request with Egyptian phone validation |
| `GET` | `/api/v1/booking/{booking_id}` | Retrieve booking status and details by booking ID |
| `GET` | `/api/v1/booking/session/{session_id}` | List bookings associated with a specific chat session |

### Admin-Protected Knowledge-Base Endpoints (`X-Admin-Token` Header Required)

All knowledge management operations require the `X-Admin-Token` request header matching the server's configured `ADMIN_TOKEN`.

| Method | Endpoint | Description | Auth Requirement |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/knowledge/ingest` | Upload & chunk technical manual (PDF/TXT, max 10MB) | `X-Admin-Token` header |
| `GET` | `/api/v1/knowledge/documents` | List indexed maintenance manuals & metadata | `X-Admin-Token` header |
| `POST` | `/api/v1/knowledge/search` | Raw TF-IDF lexical search & relevance testing | `X-Admin-Token` header |
| `DELETE` | `/api/v1/knowledge/documents/{doc_id}` | Remove manual and reindex vector store | `X-Admin-Token` header |

#### Authentication Responses:
- **`401 Unauthorized`**: Missing `X-Admin-Token` header.
- **`403 Forbidden`**: Invalid or mismatched `X-Admin-Token` value.
- **`503 Service Unavailable`**: `ADMIN_TOKEN` not configured in server environment.

#### Web Interface Admin Authentication:
In the web UI modal ("كتالوجات الصيانة"), administrators enter their token in the header key input. The token is held in the browser's `sessionStorage` for the duration of the session and is **never** hardcoded into HTML or JavaScript files. Regular chatbot users do not need or see this token.

---

## 🌟 Key Features & Architecture

### 1. Multimodal Vision Understanding
- Send appliance photos or control panel screenshots via the paperclip/camera button in the web UI or via `image_data` (base64) and `image_mime_type` in `/api/v1/chat`.
- Powered directly by Gemini multimodal reasoning (`types.Part.from_bytes`) to identify visible error codes, model placards, leaks, and wire burn hazards.
- Returns structured `visual_analysis` including component identification, visible defects, and safety precautions.

### 2. Voice Input (Dictation) & Output (Speech Synthesis)
- **Voice Dictation:** Browser-native Web Speech API (`SpeechRecognition` / `webkitSpeechRecognition`) transcribes Egyptian Arabic (`ar-EG`) and English (`en-US`) directly into the input bar for review and editing before sending.
- **Text-to-Speech:** Native `speechSynthesis` allows listening to technician advice with per-message play/pause/stop controls and an auto-read toggle. Zero external API fees or latency.

### 3. Advanced Arabic NLP & Dialect RAG
- **Arabic Normalization:** Unified handling of Alef variations (`أ`, `إ`, `آ` → `ا`), Taa Marbuta (`ة` → `ه`), and Ya (`ى` → `ي`).
- **Egyptian Maintenance Dialect Expansion:** Automatically maps vernacular terms (e.g., `طلمبة`, `سيفون`, `بلوعة`, `بتعلق`, `الفيشة`, `مش راضية`) to formal technical concepts and bilingual equivalents for high-precision manual retrieval.
- **Regex Error Code Extraction:** Boosts technical alphanumeric error codes (e.g., `E1`, `dE`, `4E`, `F01`, `H2O`) for washer and refrigerator manuals.
- **Optional Scanned PDF OCR:** Ingests text-less scanned manuals via optional `pytesseract` and Pillow fallback.

### 4. Smart Diagnosis & Technician Escalation
- Covers 7 primary home trades: Washing Machines, Refrigerators, Electrical, Plumbing, Gas, Painting, and General Handyman.
- Never hallucinates unverified appliance brands or models; asks clarifying questions when critical diagnostic data is missing.
- Enforces strict safety gates: Life-threatening hazards (gas leaks, sparks, exposed high voltage) trigger immediate emergency warnings and suppress DIY advice.

### 5. Persistent Technician Booking
- Seamless booking modal triggered from chatbot escalation cards.
- Validates Egyptian mobile numbers (`010`, `011`, `012`, `015`), prevents duplicate bookings within 30 minutes, and blocks bookings when active life threats are detected.
- Stores booking records locally in `data/bookings/bookings.json`.
