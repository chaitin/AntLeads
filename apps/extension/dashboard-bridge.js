/* uPlay Leads dashboard bridge content script.
 * Lets the uPlay Leads web app ask the extension to refresh one specific lead from LinkedIn.
 */
(() => {
  const SOURCE_DASHBOARD = 'uplay-leads-dashboard';
  const SOURCE_EXTENSION = 'uplay-leads-extension';

  function respond(message) {
    window.postMessage(message, window.location.origin);
  }

  window.addEventListener('message', (event) => {
    if (event.source !== window) return;
    const data = event.data;
    if (!data || data.source !== SOURCE_DASHBOARD) return;
    if (data.type === 'PING_EXTENSION') {
      respond({
        source: SOURCE_EXTENSION,
        type: 'EXTENSION_READY',
        requestId: data.requestId || null,
        version: chrome.runtime.getManifest().version,
      });
      return;
    }
    if (data.type === 'CAPTURE_LEAD_CONTACT') {
      const requestId = data.requestId || null;
      chrome.runtime
        .sendMessage({
          type: 'CAPTURE_PROFILE_CONTACT_FOR_LEAD',
          leadId: data.leadId || null,
          leadName: data.leadName || null,
          profileUrl: data.profileUrl || null,
        })
        .then((response) => {
          respond({
            source: SOURCE_EXTENSION,
            type: 'CAPTURE_LEAD_CONTACT_RESULT',
            requestId,
            ok: Boolean(response && response.ok),
            result: response?.result || null,
            error: response?.error || null,
          });
        })
        .catch((error) => {
          respond({
            source: SOURCE_EXTENSION,
            type: 'CAPTURE_LEAD_CONTACT_RESULT',
            requestId,
            ok: false,
            result: null,
            error: String(error?.message || error),
          });
        });
      return;
    }
    if (data.type === 'CAPTURE_COMPANY_PROFILE') {
      const requestId = data.requestId || null;
      chrome.runtime
        .sendMessage({
          type: 'CAPTURE_COMPANY_PROFILE_FOR_COMPANY',
          companyId: data.companyId || null,
          companyName: data.companyName || null,
          linkedinUrl: data.linkedinUrl || null,
        })
        .then((response) => {
          respond({
            source: SOURCE_EXTENSION,
            type: 'CAPTURE_COMPANY_PROFILE_RESULT',
            requestId,
            ok: Boolean(response && response.ok),
            result: response?.result || null,
            error: response?.error || null,
          });
        })
        .catch((error) => {
          respond({
            source: SOURCE_EXTENSION,
            type: 'CAPTURE_COMPANY_PROFILE_RESULT',
            requestId,
            ok: false,
            result: null,
            error: String(error?.message || error),
          });
        });
    }
  });

  respond({
    source: SOURCE_EXTENSION,
    type: 'EXTENSION_READY',
    version: chrome.runtime.getManifest().version,
  });
})();
