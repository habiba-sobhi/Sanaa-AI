# Sana'a AI — Backend Integration Contract & Authentication Boundary

**Document Version:** 1.0.0  
**Target Audience:** Sana'a Main Platform Backend & Architecture Engineering Teams  
**AI Service Version:** 0.2.0  

---

## 1. Architectural Overview

The **Sana'a AI Service** is a dedicated, high-performance FastAPI microservice designed to provide dual-role conversational diagnostics, computer vision understanding, technician escalation, and RAG knowledge retrieval for the Sana'a platform.

```
                           +-------------------------------------+
                           |      Sana'a Central Platform        |
                           |   (User Auth, DB, Dispatch, Web)    |
                           +------------------+------------------+
                                              |
                                              | Trusted Server-to-Server
                                              | Proxy / Forwarding
                                              v
+-----------------------+      +-------------------------------------+
|   Frontend Client     | ---> |         Sana'a AI Service           |
| (Customer / Worker)   |      |        (FastAPI + Gemini)           |
+-----------------------+      +-------------------------------------+
    (Local Demo Mode)                     (Production Mode)
```

---

## 2. Authentication Boundary & Operational Modes

To facilitate local graduation evaluation while guaranteeing strict production isolation, the AI service implements a configurable two-tier security model controlled by `DEMO_MODE` in `app/config.py` (or `.env`).

### A. Demonstration Mode (`DEMO_MODE=True`, Default)
- **Use Case:** Local academic evaluation, developer testing, and frontend preview without requiring the unfinished platform backend.
- **Role Source:** The AI service accepts the `user_role` field directly from the JSON body (`customer` or `worker`).
- **Security Posture:** Permissive for testing. Defaults to `"customer"` if omitted.

### B. Production Mode (`DEMO_MODE=False`)
- **Use Case:** Staging and live cloud deployment behind the central platform gateway.
- **Role Source:** Client-supplied `user_role` fields in the JSON body are **strictly ignored and overwritten**. The AI service trusts identity and permissions **only** when accompanied by verified server-to-server credentials.
- **Fail-Closed Protection:** If `BACKEND_SERVICE_KEY` is not configured on the AI service, production endpoints fail closed with `HTTP 503 Service Unavailable`.
- **Untrusted Direct Calls:** Any frontend attempt to invoke `/api/v1/chat` directly without the trusted backend service key is immediately rejected with `HTTP 401 Unauthorized` or `HTTP 403 Forbidden`.

---

## 3. Trusted Production Headers Contract

When forwarding chat or diagnosis requests to the AI service in production, the Sana'a platform backend **must** attach the following HTTP headers:

| Header Name | Type | Required | Description |
|---|---|---|---|
| `X-Backend-Service-Key` | String | Yes | Shared secret token matching `BACKEND_SERVICE_KEY` configured in the AI service `.env`. |
| `X-Sanaa-User-Id` | String | Yes | Unique persistent user identifier from the platform database (e.g. `usr_9a8b7c6d`). |
| `X-Sanaa-User-Role` | String | Yes | Verified operational role: strictly `"customer"` or `"worker"`. |

### Error Responses for Production Header Validation:
- `503 Service Unavailable`: Server environment variable `BACKEND_SERVICE_KEY` is empty or unconfigured.
- `401 Unauthorized`: Header `X-Backend-Service-Key` is missing.
- `403 Forbidden`: Provided `X-Backend-Service-Key` does not match the configured secret.
- `400 Bad Request`: `X-Sanaa-User-Role` is missing or contains an invalid role (anything other than `customer` or `worker`).

---

## 4. Role-Aware Retrieval Isolation (RAG)

The knowledge base categorizes indexed documents into three audience tiers:

| Audience Tier (`DocumentAudience`) | Accessible to Customer Role | Accessible to Worker Role | Description |
|---|---|---|---|
| `shared` (Default) | ✅ Yes | ✅ Yes | User manuals, general cleaning, operating guidelines, safety notices. |
| `customer` | ✅ Yes | ❌ No | Simplified homeowner troubleshooting and appliance setup guides. |
| `worker` | ❌ **No (Strictly Blocked)** | ✅ Yes | Internal workshop manuals, wiring schematics, PCB component tests, disassembled views. |

### Backward Compatibility Guarantee:
Any pre-existing documents or pickled indexes lacking an explicit audience tag automatically default to `shared` and remain accessible to both roles without requiring re-ingestion.

---

## 5. API Schemas & Request/Response Contract

### Endpoint: `POST /api/v1/chat`

#### Request Payload:
```json
{
  "session_id": "sess_user_1024",
  "message": "الغسالة بتنزل مية من تحت ومش بتعصر",
  "language": "auto",
  "user_role": "customer",
  "image_data": null,
  "image_mime_type": null
}
```
*Note: In `DEMO_MODE=False`, `user_role` is overridden by `X-Sanaa-User-Role`.*

#### Response Payload (Customer Mode Example):
```json
{
  "session_id": "sess_user_1024",
  "reply": "أهلاً بحضرتك يا فندم. سلامة حضرتك أولاً؛ يرجى فصل القابس الكهربائي وقفل محبس المياه فوراً قبل أي فحص...",
  "language": "ar",
  "suggested_actions": [
    "فصل كابل الكهرباء من المقبس تماماً",
    "فحص خرطوم التغذية وخرطوم الصرف الخارجي للتأكد من عدم وجود قطع"
  ],
  "safety_warning": "يرجى عدم لمس أسفل الغسالة أو المياه المتجمعة أثناء توصيل الكهرباء.",
  "escalate_to_technician": true,
  "hazard_level": "MEDIUM",
  "escalation_details": {
    "required": true,
    "escalation_reason": "تسريب مياه مستمر قد يؤدي لتلف ميكانيكي أو ماس كهربائي",
    "hazard_level": "MEDIUM",
    "category": "WASHING_MACHINE",
    "reported_symptoms": ["تسريب مياه", "عدم العصر"],
    "recommended_specialist": "فني صيانة غسالات معتمد",
    "booking_pathway": "STANDARD",
    "life_threatening_emergency": false
  },
  "sources": [
    {
      "document": "washing_machine_user_guide.pdf",
      "page": 14,
      "section": "WASHING_MACHINE"
    }
  ],
  "visual_analysis": null,
  "user_role": "customer",
  "repair_report": null
}
```

#### Response Payload (Worker Mode Example with Repair Report):
```json
{
  "session_id": "sess_worker_2048",
  "reply": "يا هندسة بناءً على كود العطل E02 وفحصك لطلمبة الطرد، تم مراجعة مخطط الدائرة وتجهيز تقرير الصيانة المطلوب.",
  "language": "ar",
  "suggested_actions": [
    "قياس مقاومة ملف طلمبة الطرد بالأفوميتر (يجب ألا تكون دائرة مفتوحة Open Loop)",
    "التأكد من وصول جهد 220V من ريلاي الكارتة أثناء دورة الطرد"
  ],
  "safety_warning": "أكد على فصل التغذية وتفريغ مكثفات الدائرة قبل قياس البوردة.",
  "escalate_to_technician": false,
  "hazard_level": "LOW",
  "sources": [
    {
      "document": "zanussi_service_manual_workshop.pdf",
      "page": 28,
      "section": "WASHING_MACHINE"
    }
  ],
  "user_role": "worker",
  "repair_report": {
    "symptoms": ["كود E02", "عدم تصريف مياه الغسيل"],
    "inspection_steps": ["قياس أومية ملف طلمبة الطرد بالأفوميتر", "فحص مروحة الطلمبة بحثاً عن شوائب"],
    "findings": ["احتراق ملف طلمبة التصريف وانحشار عملة معدنية بالريشة"],
    "actions_taken": ["استبدال طلمبة التصريف الأصلية وتنظيف فلتر الطرد"],
    "replaced_parts": ["طلمبة طرد مياه أصلية 35 وات"],
    "outcome": "RESOLVED",
    "technician_notes": "تم تجربة دورة عصر كاملة والتصريف يعمل بكفاءة ممتازة بدون تسريب"
  }
}
```

---

## 6. Integration Code Examples (cURL)

### Example 1: Customer Chat (Local Demo Mode)
```bash
curl -X POST "http://localhost:8000/api/v1/chat" \
  -H "Content-Type: application/json" \
  -d '{
    "session_id": "demo-sess-001",
    "message": "الغسالة بتنزل مية من تحت",
    "user_role": "customer"
  }'
```

### Example 2: Worker Chat with Technical Diagnostics (Local Demo Mode)
```bash
curl -X POST "http://localhost:8000/api/v1/chat" \
  -H "Content-Type: application/json" \
  -d '{
    "session_id": "demo-sess-002",
    "message": "عندي كود E02 على غسالة زانوسي إزاي أقيس طلمبة الطرد بالأفوميتر؟",
    "user_role": "worker"
  }'
```

### Example 3: Production Forwarding via Platform Backend
```bash
curl -X POST "http://ai-service.internal:8000/api/v1/chat" \
  -H "Content-Type: application/json" \
  -H "X-Backend-Service-Key: prod_sec_key_sanaa_ai_2026_xyz" \
  -H "X-Sanaa-User-Id: usr_live_88203" \
  -H "X-Sanaa-User-Role: worker" \
  -d '{
    "session_id": "sess_live_88203",
    "message": "عايز تقرير صيانة بعد استبدال صليبة ورولمان بلي غسالة إل جي"
  }'
```
