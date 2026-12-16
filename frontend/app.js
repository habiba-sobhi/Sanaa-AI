/**
 * Sana'a AI — Chatbot Client Application
 * Connects the Figma UI to FastAPI backend (/api/v1/chat)
 */

(function () {
  'use strict';

  // --- Configuration & State ---
  const API_CHAT_URL = '/api/v1/chat';
  const API_CHAT_STREAM_URL = '/api/v1/chat/stream';
  const API_RESET_URL = '/api/v1/chat/reset';
  const API_INGEST_URL = '/api/v1/knowledge/ingest';
  const API_DOCS_URL = '/api/v1/knowledge/documents';
  const API_SEARCH_URL = '/api/v1/knowledge/search';
  const API_BOOKING_URL = '/api/v1/booking/request';
  const API_TTS_URL = '/api/v1/tts';
  const STORAGE_KEY_SESSION = 'sanaa_session_id';
  const STORAGE_KEY_TTS_ENABLED = 'sanaa_tts_enabled';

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
  let chatAbortController = null;
  let currentImageDataUrl = null;
  let currentImageMimeType = null;
  const savedTtsPref = localStorage.getItem(STORAGE_KEY_TTS_ENABLED);
  let isTtsEnabled = savedTtsPref !== null ? savedTtsPref === 'true' : true;
  let speechRecognitionInstance = null;
  let isRecordingVoice = false;
  let activeUtterance = null;
  let activeAudio = null;
  let activeAudioUrl = null;
  let activeAudioBtn = null;
  let ttsAbortController = null;
  let ttsPlaybackSeq = 0;
  let ttsKeepAliveTimer = null;
  let cachedBrowserVoices = [];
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
    stopAllSpeech();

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
        chatInputEl.placeholder = 'اسأل حِرفاوي عن عطل جهازك أو مشكلة صيانة...';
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
    stopAllSpeech();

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
    chatAbortController = typeof AbortController !== 'undefined' ? new AbortController() : null;
    const typingIndicatorEl = renderTypingIndicator();
    scrollToBottom();

    let streamingRow = null;
    let streamedText = '';
    let completedPayload = null;
    let streamingTtsStarted = false;
    let ttsEnqueuedOffset = 0;
    const ttsQueue = [];
    let ttsQueueClosed = false;
    let ttsLoopRunning = false;
    let ttsSessionSeq = null;

    function startStreamingTtsLoop() {
      if (ttsLoopRunning || !isTtsEnabled) return;
      ttsLoopRunning = true;
      (async () => {
        try {
          let idx = 0;
          let prefetchedPromise = null;
          while (true) {
            if (ttsSessionSeq !== ttsPlaybackSeq) return;
            while (idx >= ttsQueue.length) {
              if (ttsQueueClosed) {
                if (ttsSessionSeq === ttsPlaybackSeq) stopAllSpeech();
                return;
              }
              await new Promise((r) => setTimeout(r, 40));
              if (ttsSessionSeq !== ttsPlaybackSeq) return;
            }

            const chunkText = ttsQueue[idx];
            const chunkLang = detectSpeechLanguage(chunkText) || 'ar-EG';
            const blobPromise = prefetchedPromise || fetchTtsAudioBlob(chunkText, chunkLang, ttsSessionSeq);
            prefetchedPromise = null;

            const audioBlob = await blobPromise;
            if (ttsSessionSeq !== ttsPlaybackSeq || !audioBlob) return;

            if (idx + 1 < ttsQueue.length) {
              const nextText = ttsQueue[idx + 1];
              prefetchedPromise = fetchTtsAudioBlob(
                nextText,
                detectSpeechLanguage(nextText) || chunkLang,
                ttsSessionSeq
              ).catch((e) => ({ __ttsErr: e }));
            }

            const res = await playAudioBlobPromise(audioBlob, ttsSessionSeq);
            if (res === 'cancelled' || ttsSessionSeq !== ttsPlaybackSeq) return;

            if (prefetchedPromise) {
              prefetchedPromise = prefetchedPromise.then((val) => {
                if (val && val.__ttsErr) throw val.__ttsErr;
                return val;
              });
            }
            idx++;
          }
        } catch (err) {
          if (ttsSessionSeq === ttsPlaybackSeq) {
            console.warn('Streaming TTS stopped:', err.message || err);
            stopAllSpeech();
          }
        } finally {
          ttsLoopRunning = false;
        }
      })();
    }

    function enqueueStreamingTtsSentences(forceFlush = false, fullText = null) {
      if (!isTtsEnabled) return;
      const source = fullText !== null ? fullText : streamedText;
      if (!source || ttsEnqueuedOffset >= source.length) {
        if (forceFlush) ttsQueueClosed = true;
        return;
      }

      if (!streamingTtsStarted) {
        stopAllSpeech();
        ttsSessionSeq = ttsPlaybackSeq;
        streamingTtsStarted = true;
      }

      const pending = source.slice(ttsEnqueuedOffset);
      if (!forceFlush) {
        // Trigger the very first sentence as soon as >=20 chars reach a boundary to cut initial audio delay
        const minLen = (ttsQueue.length === 0) ? 20 : 35;
        const boundaryRe = new RegExp(`^([\\s\\S]{${minLen},}?[.؟!\\n])`);
        const match = pending.match(boundaryRe);
        if (match) {
          const rawSentence = match[1];
          const cleaned = cleanSpeechText(rawSentence);
          if (cleaned) {
            const pieces = splitSentenceChunks(cleaned, 220);
            for (const p of pieces) ttsQueue.push(p);
            startStreamingTtsLoop();
          }
          ttsEnqueuedOffset += rawSentence.length;
        }
      } else {
        const cleaned = cleanSpeechText(pending);
        if (cleaned) {
          const pieces = splitSentenceChunks(cleaned, 220);
          for (const p of pieces) ttsQueue.push(p);
          startStreamingTtsLoop();
        }
        ttsEnqueuedOffset = source.length;
        ttsQueueClosed = true;
      }
    }

    function updateStreamingBubble(deltaText) {
      if (!deltaText) return;
      streamedText += deltaText;
      if (typingIndicatorEl && typingIndicatorEl.parentNode) {
        typingIndicatorEl.remove();
      }
      if (!streamingRow) {
        streamingRow = document.createElement('div');
        streamingRow.className = 'message-row assistant';
        streamingRow.innerHTML = '<div class="assistant-bubble"><div class="streaming-reply-body"></div></div>';
        chatMessagesEl.appendChild(streamingRow);
      }
      const bubbleEl = streamingRow.querySelector('.assistant-bubble');
      const bodyEl = streamingRow.querySelector('.streaming-reply-body');
      if (bubbleEl) {
        if (isTextEnglish(streamedText)) {
          bubbleEl.setAttribute('dir', 'ltr');
          bubbleEl.style.textAlign = 'left';
        } else {
          bubbleEl.removeAttribute('dir');
          bubbleEl.style.textAlign = '';
        }
      }
      if (bodyEl) {
        bodyEl.innerHTML = formatMarkdown(streamedText);
      }
      enqueueStreamingTtsSentences(false);
      scrollToBottom();
    }

    function finalizeResponse(data) {
      if (completedPayload) return;
      completedPayload = data;
      if (typingIndicatorEl && typingIndicatorEl.parentNode) {
        typingIndicatorEl.remove();
      }
      enqueueStreamingTtsSentences(true, data.reply || streamedText);
      renderAssistantMessage(data, streamingRow, streamingTtsStarted);
      updateSidebarFromResponse(data);
    }

    function processSseFrame(frameText) {
      const trimmed = frameText.trim();
      if (!trimmed) return;
      let eventName = 'message';
      const dataLines = [];
      const lines = frameText.split('\n');
      for (let i = 0; i < lines.length; i++) {
        const line = lines[i];
        if (line.startsWith(':')) continue;
        if (line.startsWith('event:')) {
          eventName = line.slice(6).trim();
        } else if (line.startsWith('data:')) {
          dataLines.push(line.slice(5).trimStart());
        }
      }
      if (dataLines.length === 0) return;

      const parsed = JSON.parse(dataLines.join('\n'));
      if (eventName === 'delta') {
        updateStreamingBubble(parsed.text || '');
      } else if (eventName === 'done') {
        finalizeResponse(parsed);
      } else if (eventName === 'error') {
        throw new Error(parsed.message || 'Streaming chat interrupted.');
      }
    }

    // 4. Send API Request via SSE stream (with graceful blocking fallback)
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

      const fetchOpts = {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Accept': 'text/event-stream',
        },
        body: JSON.stringify(payload),
      };
      if (chatAbortController) {
        fetchOpts.signal = chatAbortController.signal;
      }

      const response = await fetch(API_CHAT_STREAM_URL, fetchOpts);

      if (response.status === 404 || response.status === 405 || response.status === 501) {
        const fallbackResp = await fetch(API_CHAT_URL, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'Accept': 'application/json',
          },
          body: JSON.stringify(payload),
          signal: chatAbortController ? chatAbortController.signal : undefined,
        });
        if (!fallbackResp.ok) {
          const errData = await fallbackResp.json().catch(() => ({}));
          throw new Error(errData.detail || `Server returned error status ${fallbackResp.status}`);
        }
        const fallbackData = await fallbackResp.json();
        finalizeResponse(fallbackData);
        return;
      }

      if (!response.ok) {
        const errorData = await response.json().catch(() => ({}));
        throw new Error(errorData.detail || `Server returned error status ${response.status}`);
      }

      const contentType = (response.headers.get('content-type') || '').toLowerCase();
      if (!response.body || contentType.includes('application/json')) {
        const data = await response.json();
        finalizeResponse(data);
        return;
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buffer = '';

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n');

        let boundaryIdx;
        while ((boundaryIdx = buffer.indexOf('\n\n')) !== -1) {
          const frame = buffer.slice(0, boundaryIdx);
          buffer = buffer.slice(boundaryIdx + 2);
          processSseFrame(frame);
        }
      }

      buffer += decoder.decode().replace(/\r\n/g, '\n');
      if (buffer.trim()) {
        processSseFrame(buffer);
      }

      if (!completedPayload) {
        throw new Error('Incomplete streaming response received.');
      }

    } catch (error) {
      if (error && error.name === 'AbortError') {
        if (typingIndicatorEl && typingIndicatorEl.parentNode) {
          typingIndicatorEl.remove();
        }
        return;
      }
      console.error('Chat API Error:', error);
      if (typingIndicatorEl && typingIndicatorEl.parentNode) {
        typingIndicatorEl.remove();
      }
      if (!completedPayload) {
        const isPartial = Boolean(streamingRow && streamedText);
        if (isPartial) {
          const notice = document.createElement('div');
          notice.style.cssText = 'margin-top:8px;font-size:12px;color:#b91c1c;';
          notice.textContent = '⚠️ انقطع الاتصال قبل اكتمال الرد. يرجى إعادة إرسال سؤالك.';
          const bubbleEl = streamingRow.querySelector('.assistant-bubble');
          if (bubbleEl) bubbleEl.appendChild(notice);
        } else {
          renderErrorMessage(
            'عذراً، حدث خطأ أثناء الاتصال بالخادم. يرجى التأكد من تشغيل السيرفر والمحاولة مرة أخرى.'
          );
        }
      }
    } finally {
      chatAbortController = null;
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

  function renderAssistantMessage(data, existingRow = null, skipAutoTts = false) {
    const row = existingRow || document.createElement('div');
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

    const speechSourceText = (data.safety_warning && !data.reply.includes(data.safety_warning))
      ? `${data.safety_warning}. ${data.reply}`
      : data.reply;
    const encodedSpeech = encodeURIComponent(speechSourceText || '');

    row.innerHTML = `
      <div class="assistant-bubble" ${dirAttr}>
        <div style="display: flex; justify-content: flex-end; margin-bottom: 2px;">
          <button type="button" class="message-audio-btn" data-speech-enc="${encodedSpeech}" title="قراءة أو إيقاف الصوت" onclick="window.sanaaSpeakMessage(this)">
            🔊
          </button>
        </div>
        <div>${formattedReplyHtml}</div>
        ${extraCardsHtml}
      </div>
    `;

    if (!existingRow) {
      chatMessagesEl.appendChild(row);
    }
    scrollToBottom();

    // Cache latest diagnosis for one-click technician booking prefill
    lastDiagnosedEscalation = data.escalation_details || null;

    // Auto-readout if enabled (respecting user voice toggle and syncing button state)
    const audioBtnEl = row.querySelector('.message-audio-btn');
    if (isTtsEnabled && speechSourceText && !skipAutoTts) {
      speakText(speechSourceText, audioBtnEl);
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
          <p><strong>أهلاً بك يا هندسة في "حِرفاوي برو"! 🛠️</strong></p>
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
          <p><strong>أهلاً بك في حِرفاوي! 👋</strong></p>
          <p>أنا مساعدك الذكي المتخصص في صيانة الأجهزة المنزلية والأعمال الفنية (غسالات، ثلاجات، كهرباء، سباكة، ودهانات).</p>
          <p>أقدر أساعدك في تشخيص الأعطال، وإعطائك خطوات فحص آمنة بنفسك، أو ترشيح فني معتمد لحجز موعده عبر المنصة.</p>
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
      sidebarFooterNoteEl.textContent = 'حدد الوقت الأنسب لك لحجز زيارة الفني عبر حِرفاوي.';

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
    const arabicMatches = (text.match(/[\u0600-\u06FF]/g) || []).length;
    const latinMatches = (text.match(/[a-zA-ZÀ-ÿ]/g) || []).length;
    return latinMatches > arabicMatches && !arabicPattern.test(text.substring(0, 10));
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

    // Defer document list loading until the user opens the Knowledge Base modal
    // to avoid unnecessary startup requests and unauthenticated 401 errors.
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
  // Text-To-Speech (TTS) Voice Output (Phase B: Free edge-tts + Web Speech Fallback)
  // =========================================================================

  function refreshBrowserVoices() {
    if (!('speechSynthesis' in window)) return [];
    const voices = window.speechSynthesis.getVoices();
    if (voices && voices.length > 0) {
      cachedBrowserVoices = voices;
    }
    return cachedBrowserVoices;
  }

  function setupTTSControls() {
    const ttsToggle = document.getElementById('ttsToggleBtn');
    const ttsLabel = document.getElementById('ttsToggleLabel');

    if ('speechSynthesis' in window) {
      refreshBrowserVoices();
      if (typeof window.speechSynthesis.onvoiceschanged !== 'undefined') {
        window.speechSynthesis.onvoiceschanged = refreshBrowserVoices;
      }
    }

    // Sync initial state with JS variable and persisted preference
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
        localStorage.setItem(STORAGE_KEY_TTS_ENABLED, String(isTtsEnabled));
        if (isTtsEnabled) {
          ttsToggle.classList.add('active');
          if (ttsLabel) ttsLabel.textContent = 'الصوت مفعّل';
        } else {
          ttsToggle.classList.remove('active');
          if (ttsLabel) ttsLabel.textContent = 'الصوت معطّل';
          stopAllSpeech();
        }
      });
    }
  }

  function cleanSpeechText(text) {
    if (!text) return '';
    return text
      // Strip fenced code blocks and markdown links
      .replace(/```[\s\S]*?```/g, ' ')
      .replace(/\[([^\]]+)\]\((?:https?:\/\/|www\.)[^)]+\)/gi, '$1')
      .replace(/(?:https?:\/\/|www\.)\S+/gi, ' ')
      // Remove Arabic tatweel prefix directly before English technical terms
      .replace(/\bالـ\s+(?=[A-Za-z])/g, '')
      // Strip JSON keys/braces if raw JSON leaked
      .replace(/"([a-zA-Z0-9_]+)"\s*:/g, ' ')
      .replace(/[{}\[\]"`#*~_>|\\]/g, ' ')
      // Strip all emoji & symbol ranges (including ⚠️, ✅, ⚡, ❌, 🛠️)
      .replace(/[\u{1F000}-\u{1FAFF}\u2600-\u27BF\uFE0F\u200D]/gu, ' ')
      // Clean bullets and numbered list markers
      .replace(/[•▪]/g, ' ')
      .replace(/—/g, ', ')
      .replace(/^\s*\d+[\.\)]\s*/gm, '')
      .replace(/\s+/g, ' ')
      .trim();
  }

  function detectLatinLanguage(text) {
    const enWords = (text.match(/\b(the|and|for|with|please|check|unplug|clean|cleaning|washing|machine|drain|pump|filter|error|turn|off|before|after|your|you|is|are|carefully|inspect|hello|thanks)\b/gi) || []).length;
    const frChars = (text.match(/[àâçéèêëîïôùûüÿœæ]/gi) || []).length;
    const frWords = (text.match(/\b(le|la|les|des|une|est|pour|avec|veuillez|vérifier|verifier|laver|eau|filtre|problème|pas|dans|sur|débrancher|debrancher|bonjour|merci|vidange|votre|vous)\b/gi) || []).length;
    const esChars = (text.match(/[ñ¿¡áíóú]/gi) || []).length;
    const esWords = (text.match(/\b(el|los|las|una|para|por|con|favor|verificar|revise|lavadora|agua|filtro|problema|está|esta|desenchufe|hola|gracias|desagüe|desague|su)\b/gi) || []).length;

    const enScore = enWords * 3;
    let frScore = frChars * 2 + frWords * 3;
    let esScore = esChars * 2 + esWords * 3;
    if (/[ñ¿¡]/i.test(text)) esScore += 5;
    if (/[çœèêàùûî]/i.test(text)) frScore += 4;

    if (frScore > esScore && frScore > enScore && frScore >= 3) return 'fr-FR';
    if (esScore > frScore && esScore > enScore && esScore >= 3) return 'es-ES';
    return 'en-US';
  }

  function detectSpeechLanguage(text) {
    if (!text) return 'ar-EG';
    const arCount = (text.match(/[\u0600-\u06FF]/g) || []).length;
    const latinCount = (text.match(/[A-Za-zÀ-ÿ]/g) || []).length;

    if (arCount > 0 && arCount >= latinCount * 0.4) {
      const egyptianNegVerb = /(?:^|\s)(?:ما|م)[\u0621-\u064A]{2,}ش(?=$|[\s،.؟!])/;
      const egyptianMarkers = /(مش |مفيش|مافيش|ازاي|إزاي|عشان|علشان|دلوقتي|بتاع|بتعمل|بتنزل|بتعصر|بتسرب|بتكهرب|بتكتك|بتزن|بتفصل|بتلف|مبتعصرش|مبتصرفش|مبتسقعش|حضرتك|يا فندم|يا هندسة|يا أسطى|كده|حاجة|مية|ميه|الفيشة|بص |شامم|ريحة |فوق أوتوماتيك|خالص|برضه|تلاجة|غسالتك|ده |دي |دول |كمان|أوي|اوي|اللي |معناه |خلي بالك|لو سمحت|ابعتلي|قوللي|شوفلي|ممكن تكون|ممكن يكون|بنفسك|كويس|الطلمبة|البريزة|الحلة|الكاوتشة|الماتور|فيها |منها |عندك|متني|فضلت|طيب|أيوة|معلش|تمام)/;
      const msaMarkers = /(يرجى|يُرجى|ينبغي|الرجاء|فضلاً|فضلا|تشير البيانات|بواسطة|عزيزي|تجنباً|حيث إن|وذلك ل|مضخة تصريف|التيار الكهربائي|سوف يتم|نحيطكم علماً)/;
      if (egyptianNegVerb.test(text) || egyptianMarkers.test(text)) return 'ar-EG';
      if (msaMarkers.test(text)) return 'ar-SA';
      return 'ar-EG';
    }
    if (latinCount > 0) {
      return detectLatinLanguage(text);
    }
    return 'ar-EG';
  }

  function splitMixedLanguageSegments(text, primaryLang) {
    if (!text) return [];
    const isPrimaryArabic = primaryLang.startsWith('ar');
    const latinDefault = isPrimaryArabic ? 'en-US' : primaryLang;

    const parts = text.split(/([A-Za-zÀ-ÿ][A-Za-zÀ-ÿ0-9\s,'\-]{4,}[A-Za-zÀ-ÿ0-9])/);
    const segments = [];

    for (const part of parts) {
      const chunk = part.trim();
      if (!chunk || !/[\u0600-\u06FFA-Za-zÀ-ÿ0-9]/.test(chunk)) continue;
      const arChars = (chunk.match(/[\u0600-\u06FF]/g) || []).length;
      const latChars = (chunk.match(/[A-Za-zÀ-ÿ]/g) || []).length;

      let segLang = primaryLang;
      if (arChars === 0 && (chunk.split(/\s+/).length >= 2 || latChars >= 6)) {
        segLang = isPrimaryArabic ? detectLatinLanguage(chunk) : latinDefault;
      } else if (!isPrimaryArabic) {
        segLang = arChars > latChars ? 'ar-EG' : latinDefault;
      }

      if (segments.length > 0 && segments[segments.length - 1].lang === segLang) {
        segments[segments.length - 1].text += ' ' + chunk;
      } else {
        segments.push({ text: chunk, lang: segLang });
      }
    }
    return segments.length > 0 ? segments : [{ text, lang: primaryLang }];
  }

  function splitSentenceChunks(text, maxLen = 175) {
    const sentences = text
      .split(/(?<=[.!؟?؛\n])\s+/)
      .map((s) => s.trim())
      .filter(Boolean);

    const chunks = [];
    for (const sentence of sentences) {
      if (sentence.length <= maxLen) {
        chunks.push(sentence);
      } else {
        const words = sentence.split(/\s+/);
        let current = '';
        for (const word of words) {
          if (current && (current.length + 1 + word.length) > maxLen) {
            chunks.push(current);
            current = word;
          } else {
            current = current ? `${current} ${word}` : word;
          }
        }
        if (current) chunks.push(current);
      }
    }
    return chunks.length > 0 ? chunks : [text];
  }

  function selectBrowserVoiceForLang(langCode) {
    const voices = refreshBrowserVoices();
    if (!voices || voices.length === 0) return null;

    const lowerLang = langCode.toLowerCase();
    const baseLang = lowerLang.split('-')[0];

    // Prefer Natural/Online/Neural voices first when browser provides them (e.g. Edge)
    const scoreVoice = (v) => {
      const vLang = (v.lang || '').toLowerCase();
      let score = 0;
      if (vLang === lowerLang) score += 100;
      else if (lowerLang === 'ar-eg' && vLang === 'ar-sa') score += 80;
      else if (vLang.startsWith(baseLang)) score += 60;
      else return -1;

      if (/natural|online|neural|google/i.test(v.name || '')) score += 20;
      if (/salma|shakir|zariyah|jenny|aria|yvette|elvira/i.test(v.name || '')) score += 10;
      return score;
    };

    let best = null;
    let bestScore = -1;
    for (const v of voices) {
      const s = scoreVoice(v);
      if (s > bestScore) {
        bestScore = s;
        best = v;
      }
    }
    return best;
  }

  function clearAudioButtonStates() {
    if (activeAudioBtn) {
      activeAudioBtn.classList.remove('playing');
      activeAudioBtn = null;
    }
    document.querySelectorAll('.message-audio-btn.playing').forEach((el) => {
      el.classList.remove('playing');
    });
  }

  function stopAllSpeech() {
    ttsPlaybackSeq += 1;

    if (ttsAbortController) {
      try { ttsAbortController.abort(); } catch (_) {}
      ttsAbortController = null;
    }
    if (ttsKeepAliveTimer) {
      clearInterval(ttsKeepAliveTimer);
      ttsKeepAliveTimer = null;
    }
    if (activeAudio) {
      try {
        activeAudio.pause();
        activeAudio.currentTime = 0;
      } catch (_) {}
      activeAudio = null;
    }
    if (activeAudioUrl) {
      try { URL.revokeObjectURL(activeAudioUrl); } catch (_) {}
      activeAudioUrl = null;
    }
    if ('speechSynthesis' in window) {
      try { window.speechSynthesis.cancel(); } catch (_) {}
    }
    activeUtterance = null;
    clearAudioButtonStates();
  }

  function playBrowserSpeechFallback(cleanText, primaryLang, btnEl, seq) {
    if (!('speechSynthesis' in window) || seq !== ttsPlaybackSeq) {
      clearAudioButtonStates();
      return;
    }

    const segments = splitMixedLanguageSegments(cleanText, primaryLang);
    const queue = [];
    for (const seg of segments) {
      const sentenceChunks = splitSentenceChunks(seg.text, 175);
      for (const chunkText of sentenceChunks) {
        queue.push({ text: chunkText, lang: seg.lang });
      }
    }

    if (queue.length === 0) {
      clearAudioButtonStates();
      return;
    }

    if (btnEl) {
      activeAudioBtn = btnEl;
      btnEl.classList.add('playing');
    }

    // Prevent Chromium ~15s speech synthesis stall on long responses
    ttsKeepAliveTimer = setInterval(() => {
      if (seq !== ttsPlaybackSeq || !('speechSynthesis' in window)) {
        clearInterval(ttsKeepAliveTimer);
        ttsKeepAliveTimer = null;
        return;
      }
      if (window.speechSynthesis.speaking && !window.speechSynthesis.paused) {
        window.speechSynthesis.pause();
        window.speechSynthesis.resume();
      }
    }, 10000);

    let idx = 0;
    const speakNext = () => {
      if (seq !== ttsPlaybackSeq) return;
      if (idx >= queue.length) {
        stopAllSpeech();
        return;
      }

      const item = queue[idx++];
      const utterance = new SpeechSynthesisUtterance(item.text);
      const matchedVoice = selectBrowserVoiceForLang(item.lang);
      if (matchedVoice) {
        utterance.voice = matchedVoice;
        utterance.lang = matchedVoice.lang || item.lang;
      } else {
        utterance.lang = item.lang;
        console.warn(`No local browser voice installed for ${item.lang}; using browser default.`);
      }
      utterance.rate = 0.98;
      utterance.pitch = 1.0;

      // Retain active reference so Chromium GC cannot drop the utterance mid-playback
      activeUtterance = utterance;

      utterance.onend = () => {
        if (seq === ttsPlaybackSeq) speakNext();
      };
      utterance.onerror = () => {
        if (seq === ttsPlaybackSeq) speakNext();
      };

      window.speechSynthesis.speak(utterance);
    };

    speakNext();
  }

  async function fetchTtsAudioBlob(chunkText, chunkLang, seq) {
    const controller = new AbortController();
    ttsAbortController = controller;
    const timeoutMs = (chunkLang && chunkLang.startsWith('ar')) ? 18000 : 6000;
    const timeoutId = setTimeout(() => {
      try { controller.abort(); } catch (_) {}
    }, timeoutMs);

    try {
      const response = await fetch(API_TTS_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          text: chunkText,
          language: chunkLang,
          voice_gender: 'female',
        }),
        signal: controller.signal,
      });
      clearTimeout(timeoutId);

      if (seq !== ttsPlaybackSeq) return null;
      if (!response.ok) {
        throw new Error(`TTS endpoint status ${response.status}`);
      }
      const blob = await response.blob();
      if (!blob || blob.size === 0) {
        throw new Error('Empty audio payload');
      }
      return blob;
    } catch (err) {
      clearTimeout(timeoutId);
      throw err;
    }
  }

  function playAudioBlobPromise(audioBlob, seq) {
    return new Promise((resolve, reject) => {
      if (seq !== ttsPlaybackSeq) {
        resolve('cancelled');
        return;
      }
      if (activeAudioUrl) {
        try { URL.revokeObjectURL(activeAudioUrl); } catch (_) {}
        activeAudioUrl = null;
      }
      activeAudioUrl = URL.createObjectURL(audioBlob);
      const audio = new Audio(activeAudioUrl);
      if (audioBlob && audioBlob.type && audioBlob.type.includes('wav')) {
        audio.playbackRate = 1.1;
      }
      activeAudio = audio;

      audio.onended = () => resolve('ended');
      audio.onerror = () => reject(new Error('Audio element playback error'));

      audio.play().catch(reject);
    });
  }

  async function speakText(text, btnEl = null) {
    stopAllSpeech();

    const cleanSpeech = cleanSpeechText(text);
    if (!cleanSpeech) return;

    const seq = ttsPlaybackSeq;
    const primaryLang = detectSpeechLanguage(cleanSpeech);
    // Use larger sentence chunks for Arabic (Abdullah) to avoid choppy pauses; keep 100 for other languages
    const maxChunkLen = (primaryLang && primaryLang.startsWith('ar')) ? 220 : 100;
    const chunks = splitSentenceChunks(cleanSpeech, maxChunkLen);

    if (btnEl) {
      activeAudioBtn = btnEl;
      btnEl.classList.add('playing');
    }

    let currentBlobPromise = fetchTtsAudioBlob(
      chunks[0],
      detectSpeechLanguage(chunks[0]) || primaryLang,
      seq
    );

    for (let i = 0; i < chunks.length; i++) {
      if (seq !== ttsPlaybackSeq) return;

      let nextBlobPromise = null;
      try {
        const audioBlob = await currentBlobPromise;
        if (seq !== ttsPlaybackSeq || !audioBlob) return;

        // Pipeline next sentence fetch while current sentence plays
        if (i + 1 < chunks.length) {
          const nextText = chunks[i + 1];
          nextBlobPromise = fetchTtsAudioBlob(
            nextText,
            detectSpeechLanguage(nextText) || primaryLang,
            seq
          ).catch((e) => ({ __ttsErr: e }));
        }

        const result = await playAudioBlobPromise(audioBlob, seq);
        if (result === 'cancelled' || seq !== ttsPlaybackSeq) return;

        if (nextBlobPromise) {
          currentBlobPromise = nextBlobPromise.then((val) => {
            if (val && val.__ttsErr) throw val.__ttsErr;
            return val;
          });
        }
      } catch (err) {
        if (seq !== ttsPlaybackSeq) return;
        console.info('Falling back to browser Web Speech API:', err.message || err);
        const remainingText = chunks.slice(i).join(' ');
        playBrowserSpeechFallback(remainingText, primaryLang, btnEl, seq);
        return;
      }
    }

    if (seq === ttsPlaybackSeq) {
      stopAllSpeech();
    }
  }

  window.sanaaSpeakMessage = function (btn, explicitText = null) {
    const isSameButtonPlaying = btn && btn.classList.contains('playing');
    if (isSameButtonPlaying) {
      stopAllSpeech();
      return;
    }

    let textToSpeak = explicitText;
    if (!textToSpeak && btn && btn.dataset && btn.dataset.speechEnc) {
      try {
        textToSpeak = decodeURIComponent(btn.dataset.speechEnc);
      } catch (_) {
        textToSpeak = '';
      }
    }
    if (!textToSpeak || !textToSpeak.trim()) {
      stopAllSpeech();
      return;
    }
    speakText(textToSpeak, btn);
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
