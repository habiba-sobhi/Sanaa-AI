/**
 * Sana'a AI — Chatbot Client Application
 * Connects the Figma UI to FastAPI backend (/api/v1/chat)
 */

(function () {
  'use strict';

  // --- Configuration & State ---
  const API_CHAT_URL = '/api/v1/chat';
  const API_RESET_URL = '/api/v1/chat/reset';
  const API_INGEST_URL = '/api/v1/knowledge/ingest';
  const API_DOCS_URL = '/api/v1/knowledge/documents';
  const API_SEARCH_URL = '/api/v1/knowledge/search';
  const API_BOOKING_URL = '/api/v1/booking/request';
  const STORAGE_KEY_SESSION = 'sanaa_session_id';

  // Role-Aware Dual Sessions (Customer vs Worker)
  let currentUserRole = 'customer';
  const roleSessions = {
    customer: 'sanaa-cust-' + Math.random().toString(36).substring(2, 10) + '-' + Date.now(),
    worker: 'sanaa-work-' + Math.random().toString(36).substring(2, 10) + '-' + Date.now(),
  };
  const roleHistories = {
    customer: '',
    worker: '',
  };

  let currentSessionId = roleSessions.customer;
  let isWaitingForResponse = false;
  let currentImageDataUrl = null;
  let currentImageMimeType = null;
  let isTtsEnabled = true;  // Default ON — users can toggle off from the header button
  let speechRecognitionInstance = null;
  let isRecordingVoice = false;
  let activeUtterance = null;
  let lastDiagnosedEscalation = null;

  // --- DOM Elements ---
  const chatMessagesEl = document.getElementById('chatMessages');
  const chatInputEl = document.getElementById('chatInput');
  const sendBtnEl = document.getElementById('sendBtn');
  const newChatBtnEl = document.getElementById('newChatBtn');

  // Role Switcher Buttons
  const roleCustomerBtnEl = document.getElementById('roleCustomerBtn');
  const roleWorkerBtnEl = document.getElementById('roleWorkerBtn');

  // Sidebar Elements
  const sidebarPillEl = document.getElementById('sidebarPill');
  const sidebarTitleEl = document.getElementById('sidebarTitle');
  const sidebarDescEl = document.getElementById('sidebarDesc');
  const sidebarFooterNoteEl = document.getElementById('sidebarFooterNote');
  const sidebarActionsListEl = document.getElementById('sidebarActionsList');

  // --- Initialize ---
  function init() {
    setupRoleSwitcher();
    setupEventListeners();
    setupVoiceRecording();
    setupImageUpload();
    setupTTSControls();
    setupBookingModal();
    renderWelcomeMessage();
    setupKnowledgeModal();
  }

  // --- Role Switcher Management ---
  function setupRoleSwitcher() {
    if (roleCustomerBtnEl) {
      roleCustomerBtnEl.addEventListener('click', () => switchUserRole('customer'));
    }
    if (roleWorkerBtnEl) {
      roleWorkerBtnEl.addEventListener('click', () => switchUserRole('worker'));
    }
  }

  function switchUserRole(newRole) {
    if (newRole === currentUserRole || isWaitingForResponse) return;

    // 1. Save current role chat view to prevent history leakage
    roleHistories[currentUserRole] = chatMessagesEl.innerHTML;

    // 2. Switch active role and session
    currentUserRole = newRole;
    currentSessionId = roleSessions[newRole];

    // 3. Update button active states
    if (roleCustomerBtnEl && roleWorkerBtnEl) {
      if (newRole === 'customer') {
        roleCustomerBtnEl.classList.add('active');
        roleWorkerBtnEl.classList.remove('active');
        document.body.classList.remove('worker-mode');
        chatInputEl.placeholder = 'اسأل صَنعة عن عطل جهازك أو مشكلة صيانة...';
      } else {
        roleWorkerBtnEl.classList.add('active');
        roleCustomerBtnEl.classList.remove('active');
        document.body.classList.add('worker-mode');
        chatInputEl.placeholder = 'اكتب كود العطل، الموديل، أو اطلب مساعدة في تقرير الصيانة...';
      }
    }

    // 4. Restore target role chat view or render welcome message
    chatMessagesEl.innerHTML = '';
    if (roleHistories[newRole] && roleHistories[newRole].trim()) {
      chatMessagesEl.innerHTML = roleHistories[newRole];
    } else {
      renderWelcomeMessage();
    }

    resetSidebarToDefault();
    scrollToBottom();
  }

  // --- Session Management ---
  function getOrCreateSessionId() {
    let sid = localStorage.getItem(STORAGE_KEY_SESSION);
    if (!sid) {
      sid = 'sanaa-sess-' + Math.random().toString(36).substring(2, 10) + '-' + Date.now();
      localStorage.setItem(STORAGE_KEY_SESSION, sid);
    }
    return sid;
  }

  function resetSession() {
    if (isWaitingForResponse) return;

    fetch(API_RESET_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: currentSessionId }),
    })
      .catch((err) => console.warn('Reset endpoint warning:', err))
      .finally(() => {
        // Generate new session ID for the active role and clear UI
        roleSessions[currentUserRole] = 'sanaa-' + currentUserRole.substring(0, 4) + '-' + Math.random().toString(36).substring(2, 10) + '-' + Date.now();
        currentSessionId = roleSessions[currentUserRole];
        roleHistories[currentUserRole] = '';
        chatMessagesEl.innerHTML = '';
        resetSidebarToDefault();
        renderWelcomeMessage();
      });
  }

  // --- Event Listeners ---
  function setupEventListeners() {
    // Send Button click
    sendBtnEl.addEventListener('click', handleSendMessage);

    // Enter to send (Shift+Enter for newline)
    chatInputEl.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        handleSendMessage();
      }
    });

    // Auto-expand textarea height
    chatInputEl.addEventListener('input', function () {
      this.style.height = 'auto';
      this.style.height = Math.min(this.scrollHeight, 120) + 'px';

      // Auto-adjust direction if user starts with English letters
      const firstChar = this.value.trim().charAt(0);
      if (firstChar && /[a-zA-Z]/.test(firstChar)) {
        this.style.direction = 'ltr';
        this.style.textAlign = 'left';
      } else {
        this.style.direction = 'rtl';
        this.style.textAlign = 'right';
      }
    });

    // New Chat Button
    if (newChatBtnEl) {
      newChatBtnEl.addEventListener('click', resetSession);
    }
  }

  // --- Send Message Flow ---
  async function handleSendMessage() {
    const rawText = chatInputEl.value.trim();
    if (!rawText || isWaitingForResponse) return;

    const attachedImage = currentImageDataUrl;
    const attachedMime = currentImageMimeType;

    // 1. Render User Message in Chat
    renderUserMessage(rawText, attachedImage);

    // 2. Clear input & preview
    chatInputEl.value = '';
    chatInputEl.style.height = 'auto';
    chatInputEl.focus();
    clearImagePreview();

    // 3. Show typing indicator
    isWaitingForResponse = true;
    sendBtnEl.disabled = true;
    const typingIndicatorEl = renderTypingIndicator();
    scrollToBottom();

    // 4. Send API Request
    try {
      const payload = {
        session_id: currentSessionId,
        message: rawText,
        language: 'auto',
        user_role: currentUserRole,
      };
      if (attachedImage) {
        payload.image_data = attachedImage;
        payload.image_mime_type = attachedMime || 'image/jpeg';
      }

      const response = await fetch(API_CHAT_URL, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Accept': 'application/json',
        },
        body: JSON.stringify(payload),
      });

      if (!response.ok) {
        const errorData = await response.json().catch(() => ({}));
        throw new Error(errorData.detail || `Server returned error status ${response.status}`);
      }

      const data = await response.json();

      // Remove typing indicator
      typingIndicatorEl.remove();

      // 5. Render Assistant Reply
      renderAssistantMessage(data);

      // 6. Update Sidebar with Escalation & Booking context
      updateSidebarFromResponse(data);

    } catch (error) {
      console.error('Chat API Error:', error);
      typingIndicatorEl.remove();
      renderErrorMessage(
        'عذراً، حدث خطأ أثناء الاتصال بالخادم. يرجى التأكد من تشغيل السيرفر والمحاولة مرة أخرى.'
      );
    } finally {
      isWaitingForResponse = false;
      sendBtnEl.disabled = false;
      scrollToBottom();
    }
  }

  // --- Message Renderers ---

  function renderUserMessage(text, attachedImage = null) {
    const now = new Date();
    const timeStr = now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

    const row = document.createElement('div');
    row.className = 'message-row user';

    const isEnglish = isTextEnglish(text);
    const dirAttr = isEnglish ? 'dir="ltr" style="text-align: left;"' : '';

    const imageHtml = attachedImage
      ? `<div style="margin-bottom: 8px;"><img src="${escapeHtml(attachedImage)}" alt="مرفق المستخدم" style="max-width: 220px; max-height: 160px; border-radius: 8px; object-fit: cover; border: 1px solid rgba(255,255,255,0.2);" /></div>`
      : '';

    row.innerHTML = `
      <div class="user-bubble" ${dirAttr}>
        ${imageHtml}
        <div>${escapeHtml(text)}</div>
        <span class="msg-time">${timeStr}</span>
      </div>
    `;

    chatMessagesEl.appendChild(row);
    scrollToBottom();
  }

  function renderAssistantMessage(data) {
    const row = document.createElement('div');
    row.className = 'message-row assistant';

    const isEnglish = isTextEnglish(data.reply);
    const dirAttr = isEnglish ? 'dir="ltr" style="text-align: left;"' : '';

    const formattedReplyHtml = formatMarkdown(data.reply);

    // Build sub-cards
    let extraCardsHtml = '';

    // 1. Critical Life-Threat Emergency Banner
    if (data.escalation_details && data.escalation_details.life_threatening_emergency) {
      const contacts = data.escalation_details.emergency_contacts || {};
      let hotlinesHtml = '';

      if (contacts.gas) {
        hotlinesHtml += `<a href="tel:${contacts.gas}" class="hotline-btn">📞 طوارئ الغاز (${contacts.gas})</a>`;
      }
      if (contacts.electricity) {
        hotlinesHtml += `<a href="tel:${contacts.electricity}" class="hotline-btn">⚡ طوارئ الكهرباء (${contacts.electricity})</a>`;
      }
      if (contacts.fire) {
        hotlinesHtml += `<a href="tel:${contacts.fire}" class="hotline-btn">🚒 المطافئ (${contacts.fire})</a>`;
      }
      if (contacts.ambulance) {
        hotlinesHtml += `<a href="tel:${contacts.ambulance}" class="hotline-btn">🚑 الإسعاف (${contacts.ambulance})</a>`;
      }

      extraCardsHtml += `
        <div class="emergency-threat-banner">
          <div class="emergency-threat-title">
            ⚠️ تنبيه أمان عاجل — خطر حرج على السلامة
          </div>
          <div>${data.safety_warning || 'يرجى إخلاء المنطقة فوراً والاتصال بخدمات الطوارئ المختصة.'}</div>
          <div class="emergency-hotline-pills">
            ${hotlinesHtml}
          </div>
        </div>
      `;
    }
    // 2. Safety Warning Banner (Medium / High)
    else if (data.safety_warning) {
      extraCardsHtml += `
        <div class="safety-warning-banner">
          <span>⚠️</span>
          <div>${escapeHtml(data.safety_warning)}</div>
        </div>
      `;
    }

    // 3. Suggested Actions / Steps (Figma style action card)
    if (data.suggested_actions && data.suggested_actions.length > 0) {
      const actionsList = data.suggested_actions
        .map((act) => `<li>• ${escapeHtml(act)}</li>`)
        .join('');

      extraCardsHtml += `
        <div class="chat-action-card">
          <span class="chat-action-pill">خطوات موصى بها</span>
          <ul style="list-style: none; padding: 0; margin-top: 6px; font-size: 13px; line-height: 1.6;">
            ${actionsList}
          </ul>
        </div>
      `;
    }

    // 4. Technician Booking Pathways (Standard vs Emergency Maintenance)
    if (data.escalation_details && !data.escalation_details.life_threatening_emergency) {
      const pathway = data.escalation_details.booking_pathway;
      const specialist = data.escalation_details.recommended_specialist || 'فني صيانة معتمد';

      if (pathway === 'EMERGENCY_MAINTENANCE') {
        extraCardsHtml += `
          <div class="booking-pathway-card">
            <span class="booking-pathway-badge emergency">🚨 صيانة طارئة مستعجلة</span>
            <div style="font-size: 13px; font-weight: 600; color: #fff;">
              ${escapeHtml(specialist)}
            </div>
            <div style="font-size: 12px; color: #cbd5e1; margin-top: 4px;">
              ${escapeHtml(data.escalation_details.booking_urgency_reason || 'يتطلب تدخلاً سريعاً في نفس اليوم.')}
            </div>
            <button type="button" class="booking-btn emergency" onclick="window.sanaaOpenBookingModal('EMERGENCY_MAINTENANCE')">
              طلب فني طوارئ صَنعة الآن (وصول فوري)
            </button>
          </div>
        `;
      } else if (pathway === 'STANDARD') {
        extraCardsHtml += `
          <div class="booking-pathway-card">
            <span class="booking-pathway-badge standard">📅 حجز موعد صيانة</span>
            <div style="font-size: 13px; font-weight: 600; color: #fff;">
              ${escapeHtml(specialist)}
            </div>
            <div style="font-size: 12px; color: #cbd5e1; margin-top: 4px;">
              ${escapeHtml(data.escalation_details.booking_urgency_reason || 'يمكن جدولة الزيارة في الموعد الأنسب لك.')}
            </div>
            <button type="button" class="booking-btn standard" onclick="window.sanaaOpenBookingModal('STANDARD')">
              جدولة موعد زيارة الفني
            </button>
          </div>
        `;
      }
    }

    // 4.5. Visual Analysis Card (when image was analyzed)
    if (data.visual_analysis) {
      const va = data.visual_analysis;
      const appliance = va.appliance_detected ? `<div><strong>الجهاز:</strong> ${escapeHtml(va.appliance_detected)}</div>` : '';
      const brand = va.brand_detected ? `<div><strong>الماركة:</strong> ${escapeHtml(va.brand_detected)} ${escapeHtml(va.model_detected || '')}</div>` : '';
      const errCode = va.error_code_detected ? `<div><strong>كود العطل المرصود:</strong> <span class="doc-tag">${escapeHtml(va.error_code_detected)}</span></div>` : '';
      const obsList = (va.visible_observations && va.visible_observations.length > 0)
        ? `<div style="margin-top: 4px;"><strong>الملاحظات البصرية المؤكدة:</strong><ul style="padding-right: 18px; margin: 4px 0;">${va.visible_observations.map(o => `<li>${escapeHtml(o)}</li>`).join('')}</ul></div>`
        : '';
      const causesList = (va.possible_causes && va.possible_causes.length > 0)
        ? `<div style="margin-top: 4px;"><strong>الأسباب المحتملة:</strong><ul style="padding-right: 18px; margin: 4px 0;">${va.possible_causes.map(c => `<li>${escapeHtml(c)}</li>`).join('')}</ul></div>`
        : '';
      const adv = va.safety_advisory ? `<div style="margin-top: 4px; color: #b91c1c;">⚠️ ${escapeHtml(va.safety_advisory)}</div>` : '';

      extraCardsHtml += `
        <div class="visual-findings-card">
          <div class="visual-findings-title">
            <span>📷 نتائج الفحص البصري للصورة</span>
          </div>
          ${appliance}
          ${brand}
          ${errCode}
          ${obsList}
          ${causesList}
          ${adv}
        </div>
      `;
    }

    // 5. Source Citations from Ingested Manuals (Collapsible & secondary)
    if (data.sources && Array.isArray(data.sources) && data.sources.length > 0) {
      const sourcesList = data.sources
        .map((src) => {
          const docName = escapeHtml(src.document || 'كتالوج صيانة');
          const pageInfo = (src.page !== null && src.page !== undefined)
            ? ` (ص. ${escapeHtml(String(src.page))})`
            : '';
          const sectionInfo = src.section
            ? `<span class="source-tag">${escapeHtml(src.section)}</span>`
            : '';
          return `
            <li class="source-item">
              <span class="source-bullet">📄</span>
              <span class="source-doc-name">${docName}${pageInfo}</span>
              ${sectionInfo}
            </li>
          `;
        })
        .join('');

      extraCardsHtml += `
        <details class="sources-details">
          <summary class="sources-summary">
            <span>📚 المصادر والكتالوجات المستخدمة (${data.sources.length})</span>
            <svg class="summary-arrow" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
              <polyline points="6 9 12 15 18 9"></polyline>
            </svg>
          </summary>
          <ul class="sources-list">
            ${sourcesList}
          </ul>
        </details>
      `;
    }

    // 6. Worker Structured Repair Report (Job Report)
    if (data.repair_report) {
      const rr = data.repair_report;
      const symptomsHtml = (rr.symptoms && rr.symptoms.length > 0)
        ? `<div><strong>الأعراض المرصودة:</strong> ${rr.symptoms.map(s => escapeHtml(s)).join('، ')}</div>` : '';
      const inspectionHtml = (rr.inspection_steps && rr.inspection_steps.length > 0)
        ? `<div><strong>الفحص والقياس المنفذ:</strong> ${rr.inspection_steps.map(s => escapeHtml(s)).join('، ')}</div>` : '';
      const findingsHtml = (rr.findings && rr.findings.length > 0)
        ? `<div><strong>النتائج الفنية:</strong> ${rr.findings.map(s => escapeHtml(s)).join('، ')}</div>` : '';
      const actionsHtml = (rr.actions_taken && rr.actions_taken.length > 0)
        ? `<div><strong>الإجراءات الإصلاحية:</strong> ${rr.actions_taken.map(s => escapeHtml(s)).join('، ')}</div>` : '';
      const partsHtml = (rr.replaced_parts && rr.replaced_parts.length > 0)
        ? `<div><strong>قطع الغيار:</strong> ${rr.replaced_parts.map(s => escapeHtml(s)).join('، ')}</div>` : '';
      const outcomeHtml = rr.outcome
        ? `<div><strong>حالة البلاغ:</strong> <span class="repair-outcome-tag">${escapeHtml(rr.outcome)}</span></div>` : '';
      const notesHtml = rr.technician_notes
        ? `<div><strong>ملاحظات وتوصيات الفني:</strong> ${escapeHtml(rr.technician_notes)}</div>` : '';

      extraCardsHtml += `
        <div class="repair-report-card">
          <div class="repair-report-header">
            <span>📋 تقرير الصيانة الفني (Job Report)</span>
          </div>
          <div class="repair-report-body">
            ${symptomsHtml}
            ${inspectionHtml}
            ${findingsHtml}
            ${actionsHtml}
            ${partsHtml}
            ${outcomeHtml}
            ${notesHtml}
          </div>
        </div>
      `;
    }

    row.innerHTML = `
      <div class="assistant-bubble" ${dirAttr}>
        <div style="display: flex; justify-content: flex-end; margin-bottom: 2px;">
          <button type="button" class="message-audio-btn" title="قراءة الرد صوتياً" onclick="window.sanaaSpeakMessage(this, '${escapeHtml(data.reply.replace(/'/g, "\\'"))}')">
            🔊
          </button>
        </div>
        <div>${formattedReplyHtml}</div>
        ${extraCardsHtml}
      </div>
    `;

    chatMessagesEl.appendChild(row);
    scrollToBottom();

    // Cache latest diagnosis for one-click technician booking prefill
    lastDiagnosedEscalation = data.escalation_details || null;

    // Auto-readout if enabled
    if (isTtsEnabled) {
      speakText(data.reply);
    }
  }

  function renderErrorMessage(text) {
    const row = document.createElement('div');
    row.className = 'message-row assistant';
    row.innerHTML = `
      <div class="assistant-bubble" style="background-color: #7f1d1d; border: 1px solid #dc2626;">
        <div style="display: flex; align-items: center; gap: 8px; font-weight: 700;">
          <span>❌</span>
          <span>تنبيه خطأ في النظام</span>
        </div>
        <p style="margin-top: 6px; font-size: 13px;">${escapeHtml(text)}</p>
      </div>
    `;
    chatMessagesEl.appendChild(row);
    scrollToBottom();
  }

  function renderTypingIndicator() {
    const row = document.createElement('div');
    row.className = 'message-row assistant';
    row.id = 'typingIndicatorRow';
    row.innerHTML = `
      <div class="typing-indicator">
        <div class="typing-dot"></div>
        <div class="typing-dot"></div>
        <div class="typing-dot"></div>
      </div>
    `;
    chatMessagesEl.appendChild(row);
    return row;
  }

  function renderWelcomeMessage() {
    const row = document.createElement('div');
    row.className = 'message-row assistant';

    if (currentUserRole === 'worker') {
      row.innerHTML = `
        <div class="assistant-bubble">
          <p><strong>أهلاً بك يا هندسة في "صَنعة برو"! 🛠️</strong></p>
          <p>أنا مساعدك الفني الذكي المتقدم وزميلك في تشخيص وفحص الأعطال الميكانيكية والكهربائية، مراجعة كتالوجات الخدمة ومخططات الدوائر، وتجهيز تقرير الصيانة (Job Report).</p>
          <div class="chat-action-card" style="margin-top: 10px;">
            <span class="chat-action-pill" style="background: #d97706;">استفسارات فنية نموذجية</span>
            <div style="font-size: 13px; color: #cbd5e1; display: flex; flex-direction: column; gap: 6px; margin-top: 6px;">
              <span style="cursor: pointer; text-decoration: underline;" onclick="document.getElementById('chatInput').value='كود عطل E02 غسالة زانوسي وخطوات قياس الطلمبة بالأفوميتر'; document.getElementById('chatInput').focus();">• "كود عطل E02 غسالة زانوسي وخطوات قياس الطلمبة بالأفوميتر"</span>
              <span style="cursor: pointer; text-decoration: underline;" onclick="document.getElementById('chatInput').value='مخطط دائرة إذابة الثلج وحساس الديفروست لثلاجة توشيبا'; document.getElementById('chatInput').focus();">• "مخطط دائرة إذابة الثلج وحساس الديفروست لثلاجة توشيبا"</span>
              <span style="cursor: pointer; text-decoration: underline;" onclick="document.getElementById('chatInput').value='لخص لي أمر الشغل في تقرير صيانة بعد استبدال رولمان البلي والصليبة'; document.getElementById('chatInput').focus();">• "لخص لي أمر الشغل في تقرير صيانة بعد استبدال رولمان البلي والصليبة"</span>
            </div>
          </div>
        </div>
      `;
    } else {
      row.innerHTML = `
        <div class="assistant-bubble">
          <p><strong>أهلاً بك في "صَنعة"! 👋</strong></p>
          <p>أنا مساعدك الذكي المتخصص في صيانة الأجهزة المنزلية والأعمال الفنية (غسالات، ثلاجات، كهرباء، سباكة، ودهانات).</p>
          <p>أقدر أساعدك في تشخيص الأعطال، إعطائك خطوات فحص آمنة بنفسك، أو ترشيح فني معتمد لحجز موعده عبر المنصة.</p>
          <div class="chat-action-card" style="margin-top: 10px;">
            <span class="chat-action-pill">أمثلة تقدر تسألني عنها</span>
            <div style="font-size: 13px; color: #cbd5e1; display: flex; flex-direction: column; gap: 6px; margin-top: 6px;">
              <span style="cursor: pointer; text-decoration: underline;" onclick="document.getElementById('chatInput').value='الغسالة بتنزل مية ومش بتعصر'; document.getElementById('chatInput').focus();">• "الغسالة بتنزل مية ومش بتعصر"</span>
              <span style="cursor: pointer; text-decoration: underline;" onclick="document.getElementById('chatInput').value='الثلاجة بتعمل صوت تكتكة والفريزر مبيجمدش'; document.getElementById('chatInput').focus();">• "الثلاجة بتعمل صوت تكتكة والفريزر مبيجمدش"</span>
              <span style="cursor: pointer; text-decoration: underline;" onclick="document.getElementById('chatInput').value='إزاي أنضف فلتر الغسالة بأمان؟'; document.getElementById('chatInput').focus();">• "إزاي أنضف فلتر الغسالة بأمان؟"</span>
            </div>
          </div>
        </div>
      `;
    }

    chatMessagesEl.appendChild(row);
  }

  // --- Dynamic Sidebar Updater ---
  function updateSidebarFromResponse(data) {
    if (!data.escalation_details) return;

    const details = data.escalation_details;

    // 1. Life Threatening Hazard
    if (details.life_threatening_emergency) {
      sidebarPillEl.textContent = 'خطر طارئ عاجل';
      sidebarPillEl.style.backgroundColor = '#fecaca';
      sidebarPillEl.style.color = '#dc2626';

      sidebarTitleEl.textContent = 'أولوية الإخلاء والطوارئ';
      sidebarDescEl.textContent = 'تم تعليق حجز الصيانة التجارية مؤقتاً لحين زوال الخطر وتأمين الموقع.';
      sidebarFooterNoteEl.textContent = 'اتصل فوراً بخدمات الطوارئ الرسمية المعروضة في المحادثة من مكان آمن.';

      renderSidebarActionItems([
        'الابتعاد الفوري عن منطقة الخطر',
        'عدم ملامسة أي مفاتيح كهربائية',
        'الاتصال بطوارئ المرافق الرسمية'
      ]);
      return;
    }

    // 2. Emergency Maintenance
    if (details.booking_pathway === 'EMERGENCY_MAINTENANCE') {
      sidebarPillEl.textContent = 'صيانة طارئة مستعجلة';
      sidebarPillEl.style.backgroundColor = '#fed7aa';
      sidebarPillEl.style.color = '#c2410c';

      sidebarTitleEl.textContent = details.recommended_specialist || 'فني صيانة طوارئ';
      sidebarDescEl.textContent = details.booking_urgency_reason || 'عطل عاجل يتطلب فحص فني في أسرع وقت.';
      sidebarFooterNoteEl.textContent = 'يمكنك طلب الفني فوراً من زر الحجز السريع في الرسالة.';

      renderSidebarActionItems(data.suggested_actions || []);
      return;
    }

    // 3. Standard Booking
    if (details.booking_pathway === 'STANDARD') {
      sidebarPillEl.textContent = 'حجز فني معتمد';
      sidebarPillEl.style.backgroundColor = '#e0f2fe';
      sidebarPillEl.style.color = '#0284c7';

      sidebarTitleEl.textContent = details.recommended_specialist || 'فني صيانة معتمد';
      sidebarDescEl.textContent = details.booking_urgency_reason || 'عطل يتطلب فحصاً ميكانيكياً متخصصاً.';
      sidebarFooterNoteEl.textContent = 'حدد الوقت الأنسب لك لحجز زيارة الفني عبر صَنعة.';

      renderSidebarActionItems(data.suggested_actions || []);
      return;
    }

    // 4. DIY Guidance (Default)
    sidebarPillEl.textContent = 'جرب قبل الاستعانة بفني';
    sidebarPillEl.style.backgroundColor = 'var(--teal-light-bg)';
    sidebarPillEl.style.color = 'var(--teal-light-text)';

    sidebarTitleEl.textContent = 'جرب بنفسك خطوات بسيطة';
    sidebarDescEl.textContent = 'خطوات فحص وتنظيف وقائية آمنة يمكنك تطبيقها في دقائق.';
    sidebarFooterNoteEl.textContent = 'ممكن تجرب الحلول دي بنفسك قبل ما تطلب فني.';

    renderSidebarActionItems(data.suggested_actions || [
      'فصل فيشة الكهرباء قبل الفحص',
      'التأكد من سلامة الخراطيم والتوصيلات',
      'تنظيف الفلاتر والأجزاء الخارجية'
    ]);
  }

  function renderSidebarActionItems(items) {
    if (!sidebarActionsListEl) return;
    if (!items || items.length === 0) {
      sidebarActionsListEl.innerHTML = '';
      return;
    }

    sidebarActionsListEl.innerHTML = items
      .slice(0, 4)
      .map(
        (item) => `
        <li class="sidebar-action-item">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
            <polyline points="20 6 9 17 4 12"></polyline>
          </svg>
          <span>${escapeHtml(item)}</span>
        </li>
      `
      )
      .join('');
  }

  function resetSidebarToDefault() {
    sidebarPillEl.textContent = 'جرب قبل الاستعانة بفني';
    sidebarPillEl.style.backgroundColor = 'var(--teal-light-bg)';
    sidebarPillEl.style.color = 'var(--teal-light-text)';
    sidebarTitleEl.textContent = 'جرب بنفسك خطوات بسيطة';
    sidebarDescEl.textContent = 'لتغيير الجوان المطاطي أو تنظيف الحنفية.';
    sidebarFooterNoteEl.textContent = 'ممكن تجرب الحلول دي بنفسك قبل ما تطلب فني.';
    if (sidebarActionsListEl) sidebarActionsListEl.innerHTML = '';
  }

  // --- Utilities ---
  function scrollToBottom() {
    chatMessagesEl.scrollTop = chatMessagesEl.scrollHeight;
  }

  function isTextEnglish(text) {
    if (!text) return false;
    const arabicPattern = /[\u0600-\u06FF]/;
    const englishPattern = /[a-zA-Z]/;
    const arabicMatches = (text.match(/[\u0600-\u06FF]/g) || []).length;
    const englishMatches = (text.match(/[a-zA-Z]/g) || []).length;
    return englishMatches > arabicMatches && !arabicPattern.test(text.substring(0, 10));
  }

  function escapeHtml(str) {
    if (!str) return '';
    return str
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#039;');
  }

  function formatMarkdown(text) {
    if (!text) return '';
    let html = escapeHtml(text);

    // Bold: **text**
    html = html.replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>');

    // Numbered lists: 1. text
    html = html.replace(/(?:^|\n)(\d+)\.\s+(.*)/g, '<br/><strong>$1.</strong> $2');

    // Bullet points: * or -
    html = html.replace(/(?:^|\n)[*-]\s+(.*)/g, '<br/>• $1');

    // Paragraph line breaks
    html = html.replace(/\n\n/g, '<br/><br/>');
    html = html.replace(/\n/g, '<br/>');

    return html;
  }

  // --- Knowledge Base Modal Management (Milestone 3) ---
  function setupKnowledgeModal() {
    const modalEl = document.getElementById('knowledgeModal');
    const openBtn = document.getElementById('openKnowledgeBtn');
    const closeBtn = document.getElementById('closeKnowledgeModalBtn');
    const attachBtn = document.querySelector('button[title="إرفاق صورة أو ملف"]');
    const uploadForm = document.getElementById('uploadManualForm');
    const refreshBtn = document.getElementById('refreshDocsBtn');
    const searchForm = document.getElementById('testSearchForm');
    const tabBtns = document.querySelectorAll('.modal-tab-btn');

    if (!modalEl) return;

    // Open Modal
    function openModal() {
      modalEl.style.display = 'flex';
      loadDocumentsList();
    }

    // Close Modal
    function closeModal() {
      modalEl.style.display = 'none';
      const statusMsg = document.getElementById('uploadStatusMsg');
      if (statusMsg) statusMsg.style.display = 'none';
    }

    if (openBtn) openBtn.addEventListener('click', openModal);
    if (closeBtn) closeBtn.addEventListener('click', closeModal);
    if (attachBtn) attachBtn.addEventListener('click', openModal);

    // Backdrop click close
    modalEl.addEventListener('click', function (e) {
      if (e.target === modalEl) closeModal();
    });

    // Escape key close
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && modalEl.style.display !== 'none') {
        closeModal();
      }
    });

    // Tab switching
    tabBtns.forEach((btn) => {
      btn.addEventListener('click', function () {
        tabBtns.forEach((b) => b.classList.remove('active'));
        document.querySelectorAll('.modal-tab-pane').forEach((p) => p.classList.remove('active'));

        btn.classList.add('active');
        const targetTabId = btn.getAttribute('data-tab');
        const targetPane = document.getElementById(targetTabId);
        if (targetPane) targetPane.classList.add('active');

        if (targetTabId === 'listTab') {
          loadDocumentsList();
        }
      });
    });

    // Upload Form Submit
    if (uploadForm) {
      uploadForm.addEventListener('submit', handleUploadManual);
    }

    // Refresh Documents Button
    if (refreshBtn) {
      refreshBtn.addEventListener('click', loadDocumentsList);
    }

    // Search Tester Submit
    if (searchForm) {
      searchForm.addEventListener('submit', handleSearchTester);
    }

    // Admin Token Header Input Bindings
    const tokenInput = document.getElementById('globalAdminToken');
    const authStatusEl = document.getElementById('adminAuthStatus');
    if (tokenInput) {
      const savedToken = sessionStorage.getItem('sanaa_admin_token');
      if (savedToken) {
        tokenInput.value = savedToken;
        if (authStatusEl) authStatusEl.textContent = 'تم حفظ الرمز في الجلسة ✓';
      }
      tokenInput.addEventListener('input', () => {
        const val = tokenInput.value.trim();
        if (val) {
          sessionStorage.setItem('sanaa_admin_token', val);
          if (authStatusEl) authStatusEl.textContent = 'تم حفظ الرمز في الجلسة ✓';
        } else {
          sessionStorage.removeItem('sanaa_admin_token');
          if (authStatusEl) authStatusEl.textContent = 'مطلوب لعمليات إدارة الكتالوجات';
        }
      });
    }

    // Preload document count badge
    loadDocumentsList();
  }

  function getAdminToken() {
    const input = document.getElementById('globalAdminToken');
    if (input && input.value.trim()) {
      sessionStorage.setItem('sanaa_admin_token', input.value.trim());
      return input.value.trim();
    }
    return sessionStorage.getItem('sanaa_admin_token') || '';
  }

  function getAdminHeaders(extraHeaders = {}) {
    const token = getAdminToken();
    const headers = { ...extraHeaders };
    if (token) {
      headers['X-Admin-Token'] = token;
    }
    return headers;
  }

  async function loadDocumentsList() {
    const listContainer = document.getElementById('documentsListContainer');
    const summaryText = document.getElementById('docsSummaryText');
    const countBadge = document.getElementById('docsCountBadge');
    if (!listContainer) return;

    try {
      const response = await fetch(API_DOCS_URL, {
        headers: getAdminHeaders(),
      });
      if (response.status === 401 || response.status === 403) {
        if (countBadge) countBadge.textContent = '🔒';
        if (summaryText) summaryText.textContent = 'إدارة الكتالوجات مقيدة بمسؤولي النظام';
        listContainer.innerHTML = `
          <div style="text-align: center; padding: 28px; color: var(--text-muted); font-size: 13px;">
            🔒 ${response.status === 401 ? 'يرجى إدخال رمز الأدمن (X-Admin-Token) بالأعلى لعرض الكتالوجات المرفوعة.' : 'رمز الأدمن غير صحيح. يرجى التأكد من الرمز المدخل بالأعلى.'}
          </div>
        `;
        return;
      }
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();

      if (countBadge) countBadge.textContent = String(data.total_count || 0);
      if (summaryText) {
        summaryText.textContent = `إجمالي الكتالوجات: ${data.total_count} (${data.total_passages} مقطع مفهرس)`;
      }

      if (!data.documents || data.documents.length === 0) {
        listContainer.innerHTML = `
          <div style="text-align: center; padding: 28px; color: var(--text-muted); font-size: 13px;">
            لا توجد كتالوجات مرفوعة حالياً. يمكنك رفع ملفات PDF أو TXT عبر تبويب "رفع كتالوج جديد".
          </div>
        `;
        return;
      }

      listContainer.innerHTML = data.documents
        .map((doc) => {
          const aud = doc.audience || 'shared';
          const audLabel = aud === 'worker' ? 'فني فقط 🛠️' : (aud === 'customer' ? 'عميل 👤' : 'مشترك 🌐');
          const audienceTag = `<span class="doc-tag doc-tag-audience audience-${escapeHtml(aud)}">${audLabel}</span>`;
          const brandTag = doc.brand ? `<span class="doc-tag">${escapeHtml(doc.brand)}</span>` : '';
          const categoryTag = doc.category ? `<span class="doc-tag">${escapeHtml(doc.category)}</span>` : '';
          const modelTag = doc.model ? `<span class="doc-tag">${escapeHtml(doc.model)}</span>` : '';
          const pagesInfo = doc.page_count ? `عدد الصفحات: ${doc.page_count}` : '';
          const passagesInfo = `المقاطع: ${doc.passage_count}`;

          return `
            <div class="doc-card" id="doc-${escapeHtml(doc.doc_id)}">
              <div class="doc-info">
                <div class="doc-name">📄 ${escapeHtml(doc.filename)}</div>
                <div class="doc-meta">
                  ${audienceTag}
                  ${brandTag}
                  ${categoryTag}
                  ${modelTag}
                  <span>${pagesInfo}</span>
                  <span>•</span>
                  <span>${passagesInfo}</span>
                </div>
              </div>
              <button class="doc-delete-btn" onclick="window.sanaaDeleteDoc('${escapeHtml(doc.doc_id)}', '${escapeHtml(doc.filename)}')">
                حذف 🗑️
              </button>
            </div>
          `;
        })
        .join('');
    } catch (err) {
      console.warn('Failed to fetch documents:', err);
      if (listContainer) {
        listContainer.innerHTML = `
          <div style="color: var(--emergency-red); padding: 16px; font-size: 13px;">
            تعذر تحميل قائمة الكتالوجات. يرجى التأكد من تشغيل السيرفر.
          </div>
        `;
      }
    }
  }

  window.sanaaDeleteDoc = async function (docId, filename) {
    if (!confirm(`هل أنت متأكد من رغبتك في حذف كتالوج "${filename}" نهائياً من قاعدة المعرفة؟`)) {
      return;
    }

    let token = getAdminToken();
    if (!token) {
      token = prompt('حذف الكتالوج يتطلب صلاحيات مسؤول. يرجى إدخال رمز الأدمن (Admin Token):') || '';
      if (token.trim()) {
        sessionStorage.setItem('sanaa_admin_token', token.trim());
        const tokenInput = document.getElementById('globalAdminToken');
        if (tokenInput) tokenInput.value = token.trim();
      }
    }

    try {
      const response = await fetch(`${API_DOCS_URL}/${encodeURIComponent(docId)}`, {
        method: 'DELETE',
        headers: getAdminHeaders(),
      });
      if (!response.ok) {
        const err = await response.json().catch(() => ({}));
        let msg = err.detail || 'فشل حذف المستند';
        if (response.status === 401 || response.status === 403) {
          msg = `خطأ أمني (${response.status}): ${msg} - يرجى إدخال رمز الأدمن الصحيح بالأعلى.`;
        }
        throw new Error(msg);
      }
      loadDocumentsList();
    } catch (err) {
      alert(`خطأ أثناء الحذف: ${err.message}`);
    }
  };

  async function handleUploadManual(e) {
    e.preventDefault();
    const fileInput = document.getElementById('manualFileInput');
    const categoryInput = document.getElementById('manualCategory');
    const brandInput = document.getElementById('manualBrand');
    const modelInput = document.getElementById('manualModel');
    const applianceTypeInput = document.getElementById('manualApplianceType');
    const statusMsg = document.getElementById('uploadStatusMsg');
    const submitBtn = document.getElementById('submitUploadBtn');
    const btnText = document.getElementById('uploadBtnText');
    const spinner = document.getElementById('uploadSpinner');

    if (!fileInput || !fileInput.files || fileInput.files.length === 0) {
      showStatus(statusMsg, 'يرجى اختيار ملف الكتالوج (PDF أو TXT)', 'error');
      return;
    }

    const file = fileInput.files[0];
    const ext = '.' + file.name.split('.').pop().toLowerCase();
    if (ext !== '.pdf' && ext !== '.txt') {
      showStatus(statusMsg, 'نوع الملف غير مدعوم. الصيغ المدعومة فقط: PDF (.pdf) أو ملف نصي (.txt)', 'error');
      return;
    }

    const MAX_SIZE = 10 * 1024 * 1024;
    if (file.size > MAX_SIZE) {
      showStatus(statusMsg, 'حجم الملف يتجاوز الحد الأقصى المسموح به (10 ميجابايت)', 'error');
      return;
    }
    if (file.size === 0) {
      showStatus(statusMsg, 'الملف المختار فارغ (0 بايت)', 'error');
      return;
    }

    const formData = new FormData();
    formData.append('file', file);
    if (categoryInput && categoryInput.value) formData.append('category', categoryInput.value);
    if (brandInput && brandInput.value.trim()) formData.append('brand', brandInput.value.trim());
    if (modelInput && modelInput.value.trim()) formData.append('model', modelInput.value.trim());
    if (applianceTypeInput && applianceTypeInput.value.trim()) formData.append('appliance_type', applianceTypeInput.value.trim());
    const audienceInput = document.getElementById('manualAudience');
    if (audienceInput && audienceInput.value) {
      formData.append('audience', audienceInput.value);
    }

    // UI Loading state
    submitBtn.disabled = true;
    btnText.textContent = 'جاري الفهرسة والاستخراج...';
    spinner.style.display = 'inline-block';
    statusMsg.style.display = 'none';

    try {
      const response = await fetch(API_INGEST_URL, {
        method: 'POST',
        headers: getAdminHeaders(),
        body: formData,
      });

      const data = await response.json();
      if (!response.ok) {
        let msg = data.detail || 'حدث خطأ أثناء معالجة الكتالوج.';
        if (response.status === 401 || response.status === 403) {
          msg = `خطأ أمني (${response.status}): ${msg} - يرجى إدخال رمز الأدمن (X-Admin-Token) بالأعلى للمتابعة.`;
        }
        throw new Error(msg);
      }

      showStatus(
        statusMsg,
        `تم رفع وفهرسة الكتالوج "${escapeHtml(data.filename)}" بنجاح! تم استخراج ${data.passage_count} مقطع نصي.`,
        'success'
      );
      fileInput.value = '';
      if (brandInput) brandInput.value = '';
      if (modelInput) modelInput.value = '';
      if (applianceTypeInput) applianceTypeInput.value = '';
      loadDocumentsList();
    } catch (err) {
      console.error('Upload error:', err);
      showStatus(statusMsg, err.message, 'error');
    } finally {
      submitBtn.disabled = false;
      btnText.textContent = 'رفع وفهرسة الكتالوج';
      spinner.style.display = 'none';
    }
  }

  async function handleSearchTester(e) {
    e.preventDefault();
    const queryInput = document.getElementById('testSearchQuery');
    const brandInput = document.getElementById('testSearchBrand');
    const resultsContainer = document.getElementById('searchResultsContainer');
    const submitBtn = document.getElementById('testSearchSubmitBtn');

    if (!queryInput || !resultsContainer) return;
    const query = queryInput.value.trim();
    if (query.length < 2) return;

    submitBtn.disabled = true;
    resultsContainer.innerHTML = '<div style="color: var(--text-muted); font-size: 13px;">جاري البحث في الكتالوجات...</div>';

    try {
      const response = await fetch(API_SEARCH_URL, {
        method: 'POST',
        headers: getAdminHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({
          query: query,
          top_k: 3,
          brand: (brandInput && brandInput.value.trim()) ? brandInput.value.trim() : null,
        }),
      });

      if (!response.ok) {
        const err = await response.json().catch(() => ({}));
        let msg = err.detail || 'فشل البحث';
        if (response.status === 401 || response.status === 403) {
          msg = `خطأ أمني (${response.status}): ${msg} - اختبار البحث مقيد بمسؤولي النظام. يرجى إدخال رمز الأدمن بالأعلى.`;
        }
        throw new Error(msg);
      }

      const data = await response.json();
      if (!data.passages || data.passages.length === 0) {
        resultsContainer.innerHTML = `
          <div style="color: var(--text-muted); font-size: 13px; padding: 12px; background: #f8fafc; border-radius: 8px;">
            لم يتم العثور على مقاطع مطابقة لاستفسارك بنسبة تشابه كافية.
          </div>
        `;
        return;
      }

      resultsContainer.innerHTML = data.passages
        .map((p, idx) => {
          const scorePercent = Math.round(p.relevance_score * 100);
          const pageInfo = p.page ? ` (صفحة ${escapeHtml(String(p.page))})` : '';
          return `
            <div class="passage-card">
              <div class="passage-header">
                <span>[${idx + 1}] ${escapeHtml(p.filename)}${pageInfo}</span>
                <span class="passage-score-badge">تطابق معجمي: ${scorePercent}%</span>
              </div>
              <div class="passage-text">${escapeHtml(p.text)}</div>
            </div>
          `;
        })
        .join('');
    } catch (err) {
      resultsContainer.innerHTML = `<div style="color: var(--emergency-red); font-size: 13px;">خطأ: ${escapeHtml(err.message)}</div>`;
    } finally {
      submitBtn.disabled = false;
    }
  }

  function showStatus(el, msg, type) {
    if (!el) return;
    el.textContent = msg;
    el.className = `status-msg ${type}`;
    el.style.display = 'block';
  }

  // =========================================================================
  // Image & Vision Handling (Part 3)
  // =========================================================================

  function setupImageUpload() {
    const uploadBtn = document.getElementById('imageUploadBtn');
    const fileInput = document.getElementById('chatImageInput');
    const removeBtn = document.getElementById('removeImageBtn');

    if (uploadBtn && fileInput) {
      uploadBtn.addEventListener('click', () => fileInput.click());

      fileInput.addEventListener('change', () => {
        if (!fileInput.files || fileInput.files.length === 0) return;
        const file = fileInput.files[0];

        if (file.size > 10 * 1024 * 1024) {
          alert('حجم الصورة كبير جداً (الحد الأقصى 10 ميجابايت).');
          fileInput.value = '';
          return;
        }

        const reader = new FileReader();
        reader.onload = (e) => {
          currentImageDataUrl = e.target.result;
          currentImageMimeType = file.type || 'image/jpeg';
          renderImagePreview(file.name, currentImageDataUrl);
        };
        reader.readAsDataURL(file);
      });
    }

    if (removeBtn) {
      removeBtn.addEventListener('click', clearImagePreview);
    }
  }

  function renderImagePreview(filename, dataUrl) {
    const previewContainer = document.getElementById('imagePreviewContainer');
    const previewImg = document.getElementById('imagePreviewImg');
    const previewName = document.getElementById('imagePreviewName');

    if (previewContainer && previewImg && previewName) {
      previewImg.src = dataUrl;
      previewName.textContent = filename || 'صورة العطل المرفقة';
      previewContainer.style.display = 'flex';
      scrollToBottom();
    }
  }

  function clearImagePreview() {
    currentImageDataUrl = null;
    currentImageMimeType = null;
    const fileInput = document.getElementById('chatImageInput');
    if (fileInput) fileInput.value = '';
    const previewContainer = document.getElementById('imagePreviewContainer');
    if (previewContainer) previewContainer.style.display = 'none';
  }

  // =========================================================================
  // Voice Recording & Speech Recognition (Part 2)
  // =========================================================================

  function setupVoiceRecording() {
    const recordBtn = document.getElementById('voiceRecordBtn');
    const stopBtn = document.getElementById('cancelVoiceBtn');
    const statusEl = document.getElementById('voiceRecordingStatus');
    const statusTextEl = document.getElementById('voiceStatusText');

    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;

    if (!SpeechRecognition) {
      if (recordBtn) {
        recordBtn.title = 'خاصية الإملاء الصوتي غير مدعومة في هذا المتصفح';
        recordBtn.addEventListener('click', () => {
          alert('خاصية التعرف على الصوت غير مدعومة في هذا المتصفح حالياً. يمكنك استخدام متصفح Chrome أو كتابة رسالتك نصياً.');
        });
      }
      return;
    }

    try {
      speechRecognitionInstance = new SpeechRecognition();
      speechRecognitionInstance.continuous = false;
      speechRecognitionInstance.interimResults = true;
      speechRecognitionInstance.lang = 'ar-EG'; // Egyptian Arabic default

      speechRecognitionInstance.onstart = () => {
        isRecordingVoice = true;
        if (statusEl) statusEl.style.display = 'flex';
        if (statusTextEl) statusTextEl.textContent = 'جاري الاستماع لصوتك... تحدث الآن (مصري / عربي / إنجليزي)';
        if (recordBtn) recordBtn.style.color = '#ef4444';
      };

      speechRecognitionInstance.onresult = (event) => {
        let transcript = '';
        for (let i = event.resultIndex; i < event.results.length; ++i) {
          transcript += event.results[i][0].transcript;
        }
        if (transcript.trim()) {
          chatInputEl.value = transcript;
          chatInputEl.dispatchEvent(new Event('input'));
        }
      };

      speechRecognitionInstance.onerror = (event) => {
        console.warn('Speech recognition error:', event.error);
        if (event.error === 'not-allowed') {
          alert('يرجى السماح بصلاحية الميكروفون من إعدادات المتصفح لاستخدام الإملاء الصوتي.');
        }
        stopVoiceRecording();
      };

      speechRecognitionInstance.onend = () => {
        stopVoiceRecording();
      };

      if (recordBtn) {
        recordBtn.addEventListener('click', () => {
          if (isRecordingVoice) {
            stopVoiceRecording();
          } else {
            try {
              speechRecognitionInstance.start();
            } catch (err) {
              console.warn('Speech start error:', err);
              stopVoiceRecording();
            }
          }
        });
      }

      if (stopBtn) {
        stopBtn.addEventListener('click', stopVoiceRecording);
      }

    } catch (e) {
      console.warn('SpeechRecognition initialization error:', e);
    }
  }

  function stopVoiceRecording() {
    isRecordingVoice = false;
    const statusEl = document.getElementById('voiceRecordingStatus');
    const recordBtn = document.getElementById('voiceRecordBtn');
    if (statusEl) statusEl.style.display = 'none';
    if (recordBtn) recordBtn.style.color = '';
    if (speechRecognitionInstance) {
      try {
        speechRecognitionInstance.stop();
      } catch (_) {}
    }
  }

  // =========================================================================
  // Text-To-Speech (TTS) Voice Output (Part 2)
  // =========================================================================

  function setupTTSControls() {
    const ttsToggle = document.getElementById('ttsToggleBtn');
    const ttsLabel = document.getElementById('ttsToggleLabel');

    // Sync initial state with JS variable
    if (ttsToggle) {
      if (isTtsEnabled) {
        ttsToggle.classList.add('active');
        if (ttsLabel) ttsLabel.textContent = 'الصوت مفعّل';
      } else {
        ttsToggle.classList.remove('active');
        if (ttsLabel) ttsLabel.textContent = 'الصوت معطّل';
      }

      ttsToggle.addEventListener('click', () => {
        isTtsEnabled = !isTtsEnabled;
        if (isTtsEnabled) {
          ttsToggle.classList.add('active');
          if (ttsLabel) ttsLabel.textContent = 'الصوت مفعّل';
        } else {
          ttsToggle.classList.remove('active');
          if (ttsLabel) ttsLabel.textContent = 'الصوت معطّل';
          if ('speechSynthesis' in window) {
            window.speechSynthesis.cancel();
          }
        }
      });
    }
  }

  function speakText(text, btnEl = null) {
    if (!('speechSynthesis' in window)) return;

    window.speechSynthesis.cancel();
    if (!text || !text.trim()) return;

    // Remove markdown symbols and emojis for cleaner speech
    const cleanSpeech = text
      .replace(/[#\*`_~>\[\]\(\)]/g, ' ')
      .replace(/https?:\/\/\S+/g, '')
      .replace(/[\u{1F300}-\u{1F9FF}]/gu, '')
      .trim();

    const utterance = new SpeechSynthesisUtterance(cleanSpeech);
    utterance.lang = isTextEnglish(text) ? 'en-US' : 'ar-EG';
    utterance.rate = 1.0;
    utterance.pitch = 1.0;

    if (btnEl) btnEl.classList.add('playing');

    utterance.onend = () => {
      if (btnEl) btnEl.classList.remove('playing');
    };
    utterance.onerror = () => {
      if (btnEl) btnEl.classList.remove('playing');
    };

    window.speechSynthesis.speak(utterance);
  }

  window.sanaaSpeakMessage = function (btn, text) {
    if ('speechSynthesis' in window && window.speechSynthesis.speaking) {
      window.speechSynthesis.cancel();
      if (btn) btn.classList.remove('playing');
      return;
    }
    speakText(text, btn);
  };

  // =========================================================================
  // Technician Booking Modal & Integration (Part 8)
  // =========================================================================

  function setupBookingModal() {
    const modal = document.getElementById('bookingModal');
    const closeBtn = document.getElementById('closeBookingModalBtn');
    const form = document.getElementById('technicianBookingForm');

    if (closeBtn && modal) {
      closeBtn.addEventListener('click', () => {
        modal.style.display = 'none';
      });

      modal.addEventListener('click', (e) => {
        if (e.target === modal) modal.style.display = 'none';
      });
    }

    if (form) {
      form.addEventListener('submit', handleBookingSubmit);
    }
  }

  window.sanaaOpenBookingModal = function (pathway) {
    const modal = document.getElementById('bookingModal');
    const urgencySelect = document.getElementById('bookingUrgency');
    const categorySelect = document.getElementById('bookingCategory');
    const descTextarea = document.getElementById('bookingProblemDesc');
    const statusMsg = document.getElementById('bookingStatusMsg');

    if (!modal) return;
    if (statusMsg) statusMsg.style.display = 'none';

    if (urgencySelect) {
      urgencySelect.value = pathway === 'EMERGENCY_MAINTENANCE' ? 'EMERGENCY_MAINTENANCE' : 'STANDARD';
    }

    // Prefill category and problem summary from latest AI diagnosis
    if (lastDiagnosedEscalation) {
      if (categorySelect && lastDiagnosedEscalation.category) {
        categorySelect.value = lastDiagnosedEscalation.category;
      }
      if (descTextarea && lastDiagnosedEscalation.reported_symptoms) {
        const symptoms = lastDiagnosedEscalation.reported_symptoms.join('، ');
        const brand = lastDiagnosedEscalation.appliance_brand ? `ماركة: ${lastDiagnosedEscalation.appliance_brand}` : '';
        const model = lastDiagnosedEscalation.appliance_model ? `موديل: ${lastDiagnosedEscalation.appliance_model}` : '';
        descTextarea.value = [brand, model, symptoms ? `الأعراض: ${symptoms}` : ''].filter(Boolean).join(' | ');
      }
    }

    modal.style.display = 'flex';
  };

  async function handleBookingSubmit(e) {
    e.preventDefault();
    const nameInput = document.getElementById('bookingCustomerName');
    const phoneInput = document.getElementById('bookingPhoneNumber');
    const govSelect = document.getElementById('bookingGovernorate');
    const districtInput = document.getElementById('bookingCityDistrict');
    const addressInput = document.getElementById('bookingAddressLine');
    const categorySelect = document.getElementById('bookingCategory');
    const urgencySelect = document.getElementById('bookingUrgency');
    const descTextarea = document.getElementById('bookingProblemDesc');
    const preferredDateInput = document.getElementById('bookingPreferredDate');
    const preferredTimeSelect = document.getElementById('bookingPreferredTime');
    const statusMsg = document.getElementById('bookingStatusMsg');
    const submitBtn = document.getElementById('submitBookingBtn');
    const btnText = document.getElementById('bookingBtnText');
    const spinner = document.getElementById('bookingSpinner');

    if (!nameInput || !phoneInput || !addressInput) return;

    submitBtn.disabled = true;
    btnText.textContent = 'جاري إرسال طلب الفني...';
    if (spinner) spinner.style.display = 'inline-block';
    if (statusMsg) statusMsg.style.display = 'none';

    try {
      const payload = {
        session_id: currentSessionId,
        customer_name: nameInput.value.trim(),
        phone_number: phoneInput.value.trim(),
        governorate: govSelect ? govSelect.value : 'القاهرة',
        city_district: districtInput.value.trim(),
        address_line: addressInput.value.trim(),
        category: categorySelect ? categorySelect.value : 'GENERAL_MAINTENANCE',
        urgency: urgencySelect ? urgencySelect.value : 'STANDARD',
        appliance_brand: lastDiagnosedEscalation ? lastDiagnosedEscalation.appliance_brand : null,
        appliance_model: lastDiagnosedEscalation ? lastDiagnosedEscalation.appliance_model : null,
        problem_description: descTextarea.value.trim() || 'طلب صيانة منزلية عبر صَنعة',
        preferred_date: (preferredDateInput && preferredDateInput.value) ? preferredDateInput.value : null,
        preferred_time_slot: (preferredTimeSelect && preferredTimeSelect.value) ? preferredTimeSelect.value : null,
      };

      const response = await fetch(API_BOOKING_URL, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Accept': 'application/json',
        },
        body: JSON.stringify(payload),
      });

      const data = await response.json();

      if (!response.ok) {
        throw new Error(data.detail || 'تعذر تسجيل طلب الحجز حالياً.');
      }

      showStatus(
        statusMsg,
        `✅ ${escapeHtml(data.message)} (رقم الطلب: ${escapeHtml(data.booking_id)} - التخصص: ${escapeHtml(data.assigned_specialist_type)} - موعد الوصول التقديري: ${escapeHtml(data.estimated_arrival_window)})`,
        'success'
      );

      // Render a confirmation banner in the chat stream
      const confirmRow = document.createElement('div');
      confirmRow.className = 'message-row assistant';
      confirmRow.innerHTML = `
        <div class="assistant-bubble" style="background-color: #064e3b; border: 1px solid #059669;">
          <div style="font-weight: 700; font-size: 14px; margin-bottom: 6px;">
            🎉 تم تسجيل طلب حجز الفني المعتمد بنجاح!
          </div>
          <div style="font-size: 13px; line-height: 1.6;">
            <div><strong>كود الحجز:</strong> ${escapeHtml(data.booking_id)}</div>
            <div><strong>التخصص:</strong> ${escapeHtml(data.assigned_specialist_type)}</div>
            <div><strong>الوصول المتوقع:</strong> ${escapeHtml(data.estimated_arrival_window)}</div>
            <div><strong>العميل:</strong> ${escapeHtml(data.customer_name)} (${escapeHtml(data.phone_number)})</div>
            <div style="margin-top: 6px; color: #a7f3d0; font-size: 12px;">${escapeHtml(data.safety_advisory || '')}</div>
          </div>
        </div>
      `;
      chatMessagesEl.appendChild(confirmRow);
      scrollToBottom();

      setTimeout(() => {
        const modal = document.getElementById('bookingModal');
        if (modal) modal.style.display = 'none';
      }, 3000);

    } catch (err) {
      console.error('Booking submission error:', err);
      showStatus(statusMsg, err.message, 'error');
    } finally {
      submitBtn.disabled = false;
      btnText.textContent = 'تأكيد إرسال طلب الفني 🚀';
      if (spinner) spinner.style.display = 'none';
    }
  }

  // Run on DOM ready
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
